from __future__ import annotations

import argparse
from collections import deque
from datetime import datetime
import faulthandler
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any

from dotenv import load_dotenv
import yaml

from src.actions.auto_fuel import AutoFuelConfig, AutoFuelController
from src.actions.pit_controller import PitController
from src.ai.env_config import save_gemini_api_key
from src.ai.strategist import RaceStrategist
from src.audio.alerts import AlertPriority
from src.audio.player import AudioPlayer
from src.audio.tts_client import EdgeTTSClient, create_tts_client
from src.audio.voice_listener import WakeWordVoiceListener
from src.diagnostics.crash_reporter import GlobalCrashManager
from src.diagnostics.single_instance import SingleInstanceGuard
from src.input.hotkeys import HotkeyManager
from src.input.ptt import PushToTalkMonitor
from src.obs.overlay_server import OBSOverlayServer
from src.rules.engine import DEFAULT_ENABLED_RULES, RulesConfig, RulesEngine
from src.telemetry.base import TelemetryClient
from src.telemetry.track_map import TrackMapBuilder, compute_pit_exit_projection
from src.telemetry.lap_analyzer import LapCornerAnalyzer
from src.telemetry.monitor import create_client, load_settings, render_plain
from src.telemetry.session_store import SessionStore
from src.telemetry.state import RaceState
from src.version import get_resource_path, get_user_data_dir, is_frozen


class RaceEngineerApp:
    """Orquestrador principal: Telemetria + Regras + Pit + Voz Wake-Word + Estrategista IA + App Desktop."""

    def __init__(
        self,
        settings: dict[str, Any],
        config_path: Path = Path("config/settings.yaml"),
        mode: str | None = None,
        dry_run_audio: bool = False,
        enable_voice: bool | None = None,
        env_path: Path | None = None,
    ) -> None:
        self.settings = settings
        self.config_path = config_path
        if env_path is not None:
            self.env_path = env_path
        elif is_frozen():
            self.env_path = get_user_data_dir() / ".env"
        elif config_path == Path("config/settings.yaml"):
            self.env_path = Path(".env")
        else:
            self.env_path = config_path.parent / ".env"

        data_root = get_user_data_dir()
        tel_cfg = settings.get("telemetry", {})
        alert_cfg = settings.get("alerts", {})
        audio_cfg = settings.get("audio", {})
        ai_cfg = settings.get("ai", {})
        voice_cfg = settings.get("voice", {})

        self.capture_hz = float(tel_cfg.get("capture_hz", 60))
        self.rules_hz = float(tel_cfg.get("rules_hz", 2))

        self._feed_lock = threading.Lock()
        self._radio_file_lock = threading.Lock()
        self._feed: deque[dict[str, str]] = deque(maxlen=60)
        self._rc_log: deque[dict[str, str]] = deque(maxlen=30)
        self.session_store = SessionStore(
            base_dir=data_root / "data" / "sessions",
            mock_dir=data_root / "cache" / "mock_sessions",
        )
        self._fallback_radio_log = (
            data_root / "cache" / "mock_sessions" / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_radio.jsonl"
        )

        chosen_mode = mode or tel_cfg.get("mode", "auto")
        self.telemetry: TelemetryClient = create_client(chosen_mode, settings)
        self.tts = create_tts_client(settings)

        raw_cache_dir = Path(audio_cfg.get("cache_dir", "cache/audio"))
        eff_cache_dir = raw_cache_dir if raw_cache_dir.is_absolute() or not is_frozen() else (data_root / raw_cache_dir)
        self.audio = AudioPlayer(
            output_device=audio_cfg.get("output_device"),
            sample_rate=int(audio_cfg.get("sample_rate", 24000)),
            global_cooldown_sec=float(alert_cfg.get("global_cooldown_sec", 4.0)),
            cache_dir=eff_cache_dir,
            tts_client=self.tts,
            radio_filter=bool(audio_cfg.get("radio_filter", False)),
            dry_run=dry_run_audio,
            on_play_callback=self._on_radio_play,
        )

        merged_rules = dict(DEFAULT_ENABLED_RULES)
        if isinstance(alert_cfg.get("rules"), dict):
            for k, v in alert_cfg["rules"].items():
                merged_rules[k] = bool(v)

        self.rules = RulesEngine(
            config=RulesConfig(
                low_fuel_laps_warning=float(alert_cfg.get("low_fuel_laps_warning", 3.0)),
                low_fuel_laps_critical=float(alert_cfg.get("low_fuel_laps_critical", 1.5)),
                incident_warning_delta=int(alert_cfg.get("incident_warning_delta", 1)),
                enabled_rules=merged_rules,
            ),
            audio_player=self.audio,
        )

        self.pit = PitController(
            telemetry_client=self.telemetry,
            audio_player=self.audio,
        )

        af_cfg = settings.get("auto_fuel") if isinstance(settings.get("auto_fuel"), dict) else {}
        af_mode = str(af_cfg.get("trigger_mode", "on_pit_entry"))
        self.auto_fuel = AutoFuelController(
            pit_controller=self.pit,
            config=AutoFuelConfig(
                enabled=bool(af_cfg.get("enabled", False)),
                safety_margin_laps=float(af_cfg.get("safety_margin_laps", 0.7)),
                trigger_mode=af_mode if af_mode in ("on_pit_entry", "continuous") else "on_pit_entry",  # type: ignore[arg-type]
            ),
        )

        coach_cfg = settings.get("coaching", {})
        self.lap_analyzer = LapCornerAnalyzer(
            output_dir=data_root / "data" / "sessions",
            session_store=self.session_store,
            enabled=merged_rules.get("corner_coaching", True),
            min_callout_interval_sec=float(coach_cfg.get("min_callout_interval_sec", 50.0)),
            gain_threshold_sec=float(coach_cfg.get("gain_threshold_sec", -0.30)),
            loss_threshold_sec=float(coach_cfg.get("loss_threshold_sec", 0.48)),
            min_baseline_laps=int(coach_cfg.get("min_baseline_laps", 2)),
        )
        self.track_map = TrackMapBuilder(cache_dir=data_root / "cache" / "track_maps")

        self._settings_lock = threading.RLock()
        self.strategist = RaceStrategist(
            model=str(ai_cfg.get("text_model", "gemini-3.5-flash-lite")),
            audio_player=self.audio,
            pit_controller=self.pit,
            lap_analyzer=self.lap_analyzer,
            session_store=self.session_store,
            overlay_handler=self._apply_overlay_action,
            overlay_state_getter=self._get_overlays_snapshot,
            max_history_turns=int(ai_cfg.get("history_turns", 6)),
        )

        self._state_lock = threading.Lock()
        self._latest_state: RaceState = RaceState()
        self._stop_event = threading.Event()
        self._loop_thread: threading.Thread | None = None
        self._overlay_callbacks: list[Any] = []

        hk_cfg = settings.get("hotkeys", {})
        self.hotkeys: HotkeyManager | None = None
        if hk_cfg.get("enabled", False) and hk_cfg.get("bindings"):
            self.hotkeys = HotkeyManager(
                bindings=hk_cfg["bindings"],
                on_trigger=self.handle_command,
            )

        voice_enabled = voice_cfg.get("enabled", True) if enable_voice is None else enable_voice
        voice_mode = str(voice_cfg.get("mode") or "wake_word")
        ptt_binding = voice_cfg.get("ptt_binding")
        self.voice: WakeWordVoiceListener | None = WakeWordVoiceListener(
            wake_words=list(voice_cfg.get("wake_words") or ["apex", "engenheiro"]),
            on_command=self._on_voice_command,
            mic_device=voice_cfg.get("mic_device"),
            energy_threshold=float(voice_cfg.get("energy_threshold", 0.015)),
            language=str(voice_cfg.get("language", "pt-BR")),
            mode=voice_mode,
            should_listen=lambda: self.latest_state.connected,
            should_pause_wake=lambda: self.audio.is_speaking,
        )
        self.ptt = PushToTalkMonitor(
            binding=str(ptt_binding) if ptt_binding else None,
            on_press=self._on_ptt_press,
            on_release=self._on_ptt_release,
        )
        self._voice_autostart = bool(voice_enabled)

        obs_cfg = settings.get("obs") if isinstance(settings.get("obs"), dict) else {}
        self._obs_enabled = bool(obs_cfg.get("enabled", True))
        self.obs_server = OBSOverlayServer(
            get_state=lambda: self.latest_state,
            port=int(obs_cfg.get("port", 4747)),
            get_track_points=self.get_track_map_points,
        )

    def get_track_map_points(self, track_name: str) -> list[tuple[float, float]] | None:
        m = self.track_map.get_map(track_name)
        return list(m.points) if m is not None else None

    def _current_radio_log_path(self) -> Path:
        state = self.latest_state
        if state.connected and state.car_name != "Unknown" and state.track_name != "Unknown":
            _, radio_path = self.lap_analyzer.ensure_session_files(state)
            return radio_path
        return self._fallback_radio_log

    def _get_overlays_snapshot(self) -> dict[str, Any]:
        with self._settings_lock:
            raw = self.settings.get("overlays")
            if not isinstance(raw, dict):
                return {}
            return {k: (dict(v) if isinstance(v, dict) else v) for k, v in raw.items()}

    def _apply_overlay_action(self, ov_patch: dict[str, Any]) -> None:
        self.apply_settings_update({"overlays": ov_patch, "_silent": True})

    def _append_radio_audit(self, record: dict[str, Any]) -> None:
        try:
            with self._radio_file_lock:
                path = self._current_radio_log_path()
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"ts": datetime.now().isoformat(timespec="seconds"), **record}, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def _add_feed(self, kind: str, tag: str, text: str) -> None:
        entry = {
            "kind": kind,
            "tag": tag,
            "text": text,
            "time": datetime.now().strftime("%H:%M:%S"),
        }
        with self._feed_lock:
            self._feed.append(entry)
        self._append_radio_audit({"kind": kind, "tag": tag, "text": text})

    def add_race_control_event(self, text: str) -> None:
        entry = {
            "text": text.upper(),
            "time": datetime.now().strftime("%H:%M:%S"),
        }
        with self._feed_lock:
            self._rc_log.append(entry)

    def get_recent_feed(self) -> list[dict[str, str]]:
        with self._feed_lock:
            return list(self._feed)

    def get_race_control_log(self) -> list[dict[str, str]]:
        with self._feed_lock:
            return list(self._rc_log)

    def _on_radio_play(self, key: str, text: str) -> None:
        print(f"\n[RADIO] ({key}) {text}", flush=True)
        self._add_feed("radio", f"RÁDIO · {key}", text)

    def _on_voice_command(self, command: str) -> None:
        if not self.latest_state.connected:
            return
        metrics = self.voice.consume_last_turn_metrics() if self.voice is not None else None
        print(f"\n[VOZ PILOTO] {command}", flush=True)
        self._add_feed("pilot", "PILOTO (VOZ)", command)
        self.handle_command(command, turn_metrics=metrics)

    def _on_ptt_press(self) -> None:
        if not self.latest_state.connected:
            return
        if self.voice is not None and self.voice.is_running:
            self.voice.begin_ptt()

    def _on_ptt_release(self) -> None:
        if self.voice is not None:
            self.voice.end_ptt()

    @property
    def latest_state(self) -> RaceState:
        with self._state_lock:
            return self._latest_state

    def register_overlay_callback(self, cb: Any) -> None:
        self._overlay_callbacks.append(cb)

    def unregister_overlay_callback(self, cb: Any) -> None:
        try:
            self._overlay_callbacks.remove(cb)
        except ValueError:
            pass

    def get_public_settings(self) -> dict[str, Any]:
        with self._settings_lock:
            ui_raw = dict(self.settings.get("ui") or {})
            ov_snap = self._get_overlays_snapshot()
        return {
            "voice": {
                "enabled": bool(self.voice and self.voice.is_running),
                "mode": self.voice.mode if self.voice else "wake_word",
                "ptt_binding": self.ptt.binding,
                "wake_words": list(self.voice.wake_words) if self.voice else [],
                "mic_device": self.voice.mic_device if self.voice else None,
                "energy_threshold": self.voice.energy_threshold if self.voice else 0.015,
            },
            "audio": {
                "radio_filter": self.audio.radio_filter,
                "edge_rate": self.tts.rate if isinstance(self.tts, EdgeTTSClient) else "+40%",
                "output_device": self.audio.output_device,
            },
            "alerts": {
                "rules": dict(self.rules.config.enabled_rules),
            },
            "overlays": ov_snap,
            "obs": {
                "enabled": self._obs_enabled,
                "running": self.obs_server.is_running,
                "port": self.obs_server.port,
            },
            "ui": {
                "show_discord_card": bool(ui_raw.get("show_discord_card", True)),
                "minimize_to_tray": bool(ui_raw.get("minimize_to_tray", False)),
                "start_minimized_to_tray": bool(ui_raw.get("start_minimized_to_tray", False)),
            },
            "auto_fuel": {
                "enabled": self.auto_fuel.config.enabled,
                "safety_margin_laps": self.auto_fuel.config.safety_margin_laps,
                "trigger_mode": self.auto_fuel.config.trigger_mode,
                "manual_override": self.auto_fuel.manual_override_active,
            },
            "ai": {
                "configured": self.strategist.is_configured,
                "model": self.strategist.model,
                "api_key_masked": self.strategist.get_api_key_masked(),
            },
        }

    def apply_settings_update(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Aplica alteracoes vindas das Configuracoes ao vivo e salva em config/settings.yaml."""
        ov_snapshot: dict[str, Any] | None = None
        yaml_text: str | None = None
        ai_feed_msg: tuple[str, str] | None = None

        with self._settings_lock:
            rules_patch = patch.get("alerts", {}).get("rules")
            if isinstance(rules_patch, dict):
                for rule_id, enabled in rules_patch.items():
                    self.rules.set_rule_enabled(rule_id, bool(enabled))
                self.lap_analyzer.enabled = self.rules.is_rule_enabled("corner_coaching")
                self.settings.setdefault("alerts", {})["rules"] = dict(self.rules.config.enabled_rules)

            audio_patch = patch.get("audio", {})
            if "radio_filter" in audio_patch:
                self.audio.radio_filter = bool(audio_patch["radio_filter"])
                self.settings.setdefault("audio", {})["radio_filter"] = self.audio.radio_filter
            if "output_device" in audio_patch:
                self.audio.output_device = audio_patch["output_device"]
                self.settings.setdefault("audio", {})["output_device"] = self.audio.output_device
            if "edge_rate" in audio_patch and isinstance(self.tts, EdgeTTSClient):
                rate_str = str(audio_patch["edge_rate"]).strip()
                if rate_str:
                    self.tts.rate = rate_str
                    self.settings.setdefault("audio", {})["edge_rate"] = rate_str

            voice_patch = patch.get("voice", {})
            if self.voice is not None and voice_patch:
                self.voice.update_config(
                    wake_words=voice_patch.get("wake_words"),
                    energy_threshold=voice_patch.get("energy_threshold"),
                    mic_device=voice_patch.get("mic_device", ...),
                    mode=voice_patch.get("mode"),
                )
                if "ptt_binding" in voice_patch:
                    self.ptt.set_binding(voice_patch.get("ptt_binding"))
                if "enabled" in voice_patch:
                    want_on = bool(voice_patch["enabled"])
                    if want_on and not self.voice.is_running:
                        self.voice.start()
                    elif not want_on and self.voice.is_running:
                        self.voice.stop()
                self._sync_ptt_running()
                v_cfg = self.settings.setdefault("voice", {})
                v_cfg["enabled"] = self.voice.is_running
                v_cfg["mode"] = self.voice.mode
                v_cfg["ptt_binding"] = self.ptt.binding
                v_cfg["wake_words"] = list(self.voice.wake_words)
                v_cfg["mic_device"] = self.voice.mic_device
                v_cfg["energy_threshold"] = self.voice.energy_threshold

            overlays_patch = patch.get("overlays")
            if isinstance(overlays_patch, dict):
                ov_cfg = self.settings.setdefault("overlays", {})
                for key, val in overlays_patch.items():
                    if isinstance(val, dict) and isinstance(ov_cfg.get(key), dict):
                        ov_cfg[key].update(val)
                    else:
                        ov_cfg[key] = val
                ov_snapshot = {k: (dict(v) if isinstance(v, dict) else v) for k, v in ov_cfg.items()}

            obs_patch = patch.get("obs")
            if isinstance(obs_patch, dict):
                want_obs = bool(obs_patch.get("enabled", self._obs_enabled))
                new_port = int(obs_patch.get("port", self.obs_server.port))
                port_changed = new_port != self.obs_server.port
                if port_changed and self.obs_server.is_running:
                    self.obs_server.stop()
                self.obs_server.port = new_port
                self._obs_enabled = want_obs
                if want_obs and not self.obs_server.is_running:
                    self.obs_server.start()
                elif not want_obs and self.obs_server.is_running:
                    self.obs_server.stop()
                obs_cfg = self.settings.setdefault("obs", {})
                obs_cfg["enabled"] = self._obs_enabled
                obs_cfg["port"] = self.obs_server.port

            ui_patch = patch.get("ui")
            if isinstance(ui_patch, dict):
                ui_cfg = self.settings.setdefault("ui", {})
                if "show_discord_card" in ui_patch:
                    ui_cfg["show_discord_card"] = bool(ui_patch["show_discord_card"])
                if "minimize_to_tray" in ui_patch:
                    ui_cfg["minimize_to_tray"] = bool(ui_patch["minimize_to_tray"])
                if "start_minimized_to_tray" in ui_patch:
                    ui_cfg["start_minimized_to_tray"] = bool(ui_patch["start_minimized_to_tray"])

            af_patch = patch.get("auto_fuel")
            if isinstance(af_patch, dict):
                updated_af = self.auto_fuel.update_config(
                    enabled=af_patch.get("enabled"),
                    safety_margin_laps=af_patch.get("safety_margin_laps"),
                    trigger_mode=af_patch.get("trigger_mode"),
                )
                af_cfg = self.settings.setdefault("auto_fuel", {})
                af_cfg["enabled"] = updated_af.enabled
                af_cfg["safety_margin_laps"] = updated_af.safety_margin_laps
                af_cfg["trigger_mode"] = updated_af.trigger_mode

            ai_patch = patch.get("ai")
            if isinstance(ai_patch, dict) and "api_key" in ai_patch:
                clean_key = save_gemini_api_key(str(ai_patch.get("api_key") or ""), self.env_path)
                ai_active = self.strategist.set_api_key(clean_key)
                if not patch.get("_silent"):
                    if ai_active:
                        ai_feed_msg = (
                            "Chave API Gemini salva no .env — engenheiro IA ativado!",
                            "IA GEMINI ATIVADA",
                        )
                    else:
                        ai_feed_msg = (
                            "Chave API removida — operando em modo offline (comandos locais ativos).",
                            "IA EM MODO OFFLINE",
                        )

            try:
                yaml_text = yaml.safe_dump(self.settings, sort_keys=False, allow_unicode=True)
            except Exception as exc:
                print(f"[AVISO] Falha ao serializar {self.config_path}: {exc}")

        if ov_snapshot is not None and not patch.get("_skip_overlay_callbacks"):
            for cb in list(self._overlay_callbacks):
                try:
                    cb(ov_snapshot)
                except Exception:
                    pass

        if ai_feed_msg is not None:
            self._add_feed("pit", "IA GEMINI", ai_feed_msg[0])
            self.add_race_control_event(ai_feed_msg[1])

        if yaml_text is not None:
            try:
                tmp_cfg = self.config_path.with_suffix(self.config_path.suffix + ".tmp")
                tmp_cfg.write_text(yaml_text, encoding="utf-8")
                os.replace(tmp_cfg, self.config_path)
            except Exception as exc:
                print(f"[AVISO] Falha ao salvar {self.config_path}: {exc}")

        if not patch.get("_silent"):
            self._add_feed("pit", "CONFIG", "Configurações atualizadas e salvas.")
            self.add_race_control_event("CONFIGURAÇÕES ATUALIZADAS")
        return self.get_public_settings()

    def _sync_ptt_running(self) -> None:
        need_ptt = bool(
            self.voice is not None
            and self.voice.is_running
            and self.voice.mode in ("ptt", "both")
            and self.ptt.binding
        )
        if need_ptt and not self.ptt.is_running:
            self.ptt.start()
        elif not need_ptt and self.ptt.is_running:
            self.ptt.stop()

    def start(self, enable_hotkeys: bool = True) -> None:
        self.audio.start()
        self._stop_event.clear()
        self._loop_thread = threading.Thread(target=self._telemetry_loop, name="TelemetryLoop", daemon=True)
        self._loop_thread.start()
        if enable_hotkeys and self.hotkeys is not None:
            self.hotkeys.start()
        if self._voice_autostart and self.voice is not None:
            self.voice.start()
        self._sync_ptt_running()
        if self._obs_enabled:
            self.obs_server.start()

    def stop(self) -> None:
        self.obs_server.stop()
        self.ptt.stop()
        if self.voice is not None:
            self.voice.stop()
        if self.hotkeys is not None:
            self.hotkeys.stop()
        self._stop_event.set()
        if self._loop_thread is not None:
            self._loop_thread.join(timeout=3.0)
            self._loop_thread = None
        self.audio.stop()
        self.telemetry.disconnect()

    def _telemetry_loop(self) -> None:
        capture_interval = 1.0 / max(1.0, self.capture_hz)
        rules_interval = 1.0 / max(0.5, self.rules_hz)
        last_rules_eval = 0.0
        was_connected = False
        last_session_key: tuple[str, str, str, int] | None = None

        while not self._stop_event.is_set():
            tick_start = time.monotonic()
            state = self.telemetry.read_state()
            if state.connected:
                self.track_map.ingest_state(state)
                proj = compute_pit_exit_projection(state, self.track_map.get_pit_loss_sec(state.track_name))
                state.pit_exit_projection = proj.to_dict() if proj is not None else None
            with self._state_lock:
                self._latest_state = state

            if state.connected and not was_connected:
                was_connected = True
                self.rules.reset()
                self.auto_fuel.reset()
                self.track_map.reset()
                self.strategist.clear_history()
                self.add_race_control_event(f"SIMULADOR CONECTADO · {state.track_name.upper()}")
            elif not state.connected and was_connected:
                was_connected = False
                last_session_key = None
                self.rules.reset()
                self.auto_fuel.reset()
                self.track_map.reset()
                self.lap_analyzer.reset()
                self.strategist.clear_history()
                self.add_race_control_event("SIMULADOR ENCERRADO · AGUARDANDO PRÓXIMA SESSÃO")

            if state.connected:
                cur_key = (state.car_name, state.track_name, state.session_type, state.subsession_id)
                if last_session_key is not None and cur_key != last_session_key:
                    self.rules.reset()
                    self.auto_fuel.reset()
                    self.track_map.reset()
                    self.strategist.clear_history()
                last_session_key = cur_key

                af_liters = self.auto_fuel.evaluate(state)
                if af_liters is not None:
                    self._add_feed("pit", "AUTO-FUEL", f"Combustível automático enviado ao box: {af_liters:.0f} L.")
                    self.add_race_control_event(f"AUTO-FUEL · {af_liters:.0f} L")

                callout = self.lap_analyzer.record_frame(state, suppress_callout=self.audio.is_speaking)
                if callout is not None and self.rules.is_rule_enabled("corner_coaching"):
                    self.audio.enqueue_tts(
                        text=callout.message,
                        key=f"coach_c{callout.corner_id}_{int(callout.timestamp_sec)}",
                        priority=AlertPriority.LOW,
                        cooldown_sec=30.0,
                        category="coach",
                        max_age_sec=2.5,
                    )
                    self.add_race_control_event(f"COACH C{callout.corner_id} ({callout.delta_sec:+.1f}s)")

                if (tick_start - last_rules_eval) >= rules_interval:
                    last_rules_eval = tick_start
                    events = self.rules.evaluate(state)
                    for ev in events:
                        self.add_race_control_event(ev.reason)

            elapsed = time.monotonic() - tick_start
            sleep_for = capture_interval - elapsed
            if sleep_for > 0:
                time.sleep(sleep_for)

    def handle_command(self, line: str, turn_metrics: dict[str, Any] | None = None) -> bool:
        """Processa comandos /pit, /chat, /status ou perguntas/comandos livres ao Engenheiro."""
        cmd = line.strip()
        if not cmd:
            return True

        low = cmd.lower()
        if low in ("/quit", "/exit", "sair"):
            return False

        if low in ("/help", "ajuda"):
            print(
                "\nComandos disponiveis:\n"
                "  <qualquer frase/comando> -> Ex: 'coloca 30 litros e troca os 4 pneus' ou 'como esta o combustivel?'\n"
                "  /status                  -> Exibe snapshot atual da telemetria\n"
                "  /pit fuel auto|<litros>  -> Ajusta combustivel no box\n"
                "  /pit tires all|left|right|none|lf rf -> Troca de pneus\n"
                "  /pit ws | /pit fr | /pit clear       -> Para-brisa, Fast Repair ou limpar tudo\n"
                "  /chat <1-15>             -> Enviar macro de chat do iRacing\n"
                "  /quit                    -> Encerrar o aplicativo\n"
            )
            return True

        state = self.latest_state

        if low == "/status":
            print("\n" + render_plain(state) + "\n")
            return True

        if not state.connected:
            msg = "Simulador desconectado. Entre em uma sessão no iRacing para usar o Apex AI."
            print(f"[STANDBY] {msg}")
            self._add_feed("pit", "STANDBY", msg)
            return True

        if low.startswith("/pit"):
            self._handle_pit_command(cmd, state)
            return True

        if low.startswith("/chat"):
            parts = cmd.split()
            if len(parts) == 2 and parts[1].isdigit():
                macro = int(parts[1])
                if 1 <= macro <= 15:
                    rec = self.pit.send_chat_macro(macro)
                    msg = f"Macro de chat {macro} {'enviada' if rec else 'ignorada (cooldown)'}."
                    print(f"[CHAT] {msg}")
                    self._add_feed("pit", "CHAT", msg)
                    self.add_race_control_event(f"CHAT MACRO #{macro} ENVIADA")
                    return True
            print("Uso: /chat <1-15>")
            return True

        metrics = dict(turn_metrics) if turn_metrics else {}
        input_mode = str(metrics.get("input_mode") or "text")
        speech_end_ts = float(metrics.get("speech_end_ts") or time.monotonic())
        vad_wait_ms = int(metrics.get("vad_wait_ms") or 0)
        stt_ms = int(metrics["stt_ms"]) if metrics.get("stt_ms") is not None else None

        audio_running = self.audio._worker is not None and self.audio._worker.is_alive()
        audit_written = threading.Event()
        resp_holder: list[Any] = []

        def _write_audit(tts_ms: int | None) -> None:
            if audit_written.is_set() or not resp_holder:
                return
            audit_written.set()
            r = resp_holder[0]
            e2e_ms = int(round((time.monotonic() - speech_end_ts) * 1000))
            self._append_radio_audit(
                {
                    "kind": "qa_audit",
                    "question": cmd,
                    "reply": r.text,
                    "source": r.source,
                    "input_mode": input_mode,
                    "latency_ms": r.latency_ms,
                    "vad_wait_ms": vad_wait_ms,
                    "stt_ms": stt_ms,
                    "ai_ms": r.latency_ms,
                    "tts_ms": tts_ms,
                    "total_e2e_ms": e2e_ms,
                    "executed_actions": r.executed_actions,
                    "lap": state.timing.current_lap,
                    "pos": state.player_position,
                    "fuel_l": round(state.fuel.level_l, 2),
                }
            )
            if tts_ms is not None:
                stt_s = f" | STT {stt_ms} ms" if stt_ms is not None else ""
                print(
                    f"[LATENCIA | {input_mode} | VAD {vad_wait_ms} ms{stt_s} | IA {r.latency_ms} ms | TTS {tts_ms} ms | E2E {e2e_ms} ms]",
                    flush=True,
                )

        ready_ready = threading.Event()
        deferred_tts_ms: list[int] = []

        def _on_audio_ready(tts_ms: int) -> None:
            if resp_holder:
                _write_audit(tts_ms)
            else:
                deferred_tts_ms.append(tts_ms)
                ready_ready.set()

        resp = self.strategist.ask(cmd, state, speak=True, on_audio_ready=_on_audio_ready if audio_running else None)
        resp_holder.append(resp)
        print(f"[ENGENHEIRO | {resp.source} | {resp.latency_ms} ms | {resp.context_bytes} B]: {resp.text}")
        if not audio_running:
            _write_audit(None)
        elif ready_ready.is_set() and deferred_tts_ms:
            _write_audit(deferred_tts_ms[0])
        if resp.executed_actions:
            summary = ", ".join(resp.executed_actions)
            s_low = summary.lower()
            if "ainda sem média" not in s_low and any(
                k in s_low
                for k in ("litro", "abastecimento", "serviços de box limpos")
            ):
                self.auto_fuel.notify_manual_override()
            self._add_feed("pit", f"PIT ({resp.source.upper()})", summary)
            self.add_race_control_event(f"PIT: {summary}")
        return True

    def _handle_pit_command(self, cmd: str, state: RaceState) -> None:
        parts = cmd.lower().split()
        if len(parts) < 2:
            print("Uso: /pit <fuel|tires|ws|fr|clear> ...")
            return

        sub = parts[1]
        msg = ""
        if sub == "clear":
            self.pit.clear_all()
            self.auto_fuel.notify_manual_override()
            msg = "Todos os serviços de box limpos."
        elif sub == "ws":
            self.pit.tearoff_windshield()
            msg = "Limpeza de para-brisa ativada."
        elif sub == "fr":
            self.pit.fast_repair()
            msg = "Fast Repair ativado."
        elif sub == "fuel":
            if len(parts) < 3 or parts[2] == "auto":
                liters = self.pit.set_fuel_to_finish(state)
                if liters is not None:
                    self.auto_fuel.notify_manual_override()
                msg = (
                    f"Combustível ajustado automaticamente para {liters:.1f} L."
                    if liters is not None
                    else "Ainda sem média por volta para cálculo automático."
                )
            else:
                try:
                    liters_val = float(parts[2])
                except ValueError:
                    print("Uso: /pit fuel <litros|auto>")
                    return
                self.pit.set_fuel(liters_val)
                self.auto_fuel.notify_manual_override()
                msg = f"Combustível ajustado para {liters_val:.1f} L."
        elif sub == "tires":
            args = parts[2:]
            if not args or args == ["all"]:
                self.pit.change_all_tires()
                msg = "Troca dos 4 pneus ativada."
            elif args == ["left"]:
                self.pit.change_left_tires()
                msg = "Troca dos pneus esquerdos (LF/LR) ativada."
            elif args == ["right"]:
                self.pit.change_right_tires()
                msg = "Troca dos pneus direitos (RF/RR) ativada."
            elif args == ["none"]:
                self.pit.change_tires(lf=False, rf=False, lr=False, rr=False)
                msg = "Troca de pneus desmarcada."
            else:
                wheels = set(args)
                self.pit.change_tires(
                    lf="lf" in wheels,
                    rf="rf" in wheels,
                    lr="lr" in wheels,
                    rr="rr" in wheels,
                )
                sel = ", ".join(sorted(wheels & {"lf", "rf", "lr", "rr"})) or "nenhum"
                msg = f"Troca de pneus configurada: {sel}."
        else:
            print("Subcomando desconhecido. Use: /pit <fuel|tires|ws|fr|clear>")
            return

        print(f"[PIT] {msg}")
        self._add_feed("pit", "PIT", msg)
        self.add_race_control_event(msg)


def _show_fatal_crash_dialog(report) -> None:
    try:
        from PySide6.QtWidgets import QApplication
        from src.ui.desktop.assets import load_app_fonts
        from src.ui.desktop.dialogs import CrashReportDialog

        qt_app = QApplication.instance() or QApplication([])
        load_app_fonts()
        dlg = CrashReportDialog(report)
        dlg.exec()
    except Exception:
        pass


def _resolve_runtime_paths(requested_config: Path | None) -> tuple[Path, Path]:
    if not is_frozen():
        cfg_path = requested_config or Path("config/settings.yaml")
        env_path = Path(".env") if cfg_path == Path("config/settings.yaml") else (cfg_path.parent / ".env")
        return cfg_path, env_path

    user_dir = get_user_data_dir()
    cfg_path = requested_config or (user_dir / "config" / "settings.yaml")
    if not cfg_path.exists():
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        bundled_cfg = get_resource_path("config", "settings.yaml")
        if bundled_cfg.is_file():
            cfg_path.write_bytes(bundled_cfg.read_bytes())
    env_path = user_dir / ".env"
    return cfg_path, env_path


def _ensure_std_streams() -> None:
    """Em executavel --windowed (PyInstaller), sys.stdout/stderr sao None; redireciona para log gravavel."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        log_dir = get_user_data_dir() / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        fh = (log_dir / "apex_ai_runtime.log").open("a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = fh
        if sys.stderr is None:
            sys.stderr = fh
    except Exception:
        devnull = open(os.devnull, "w", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = devnull
        if sys.stderr is None:
            sys.stderr = devnull


_FAULTHANDLER_FH = None


def _enable_native_faulthandler() -> None:
    """Registra stack traces nativos (ex: access violation) em logs/apex_ai_native_crash.log."""
    global _FAULTHANDLER_FH
    try:
        log_dir = get_user_data_dir() / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        _FAULTHANDLER_FH = (log_dir / "apex_ai_native_crash.log").open("a", encoding="utf-8", buffering=1)
        faulthandler.enable(file=_FAULTHANDLER_FH, all_threads=True)
    except Exception:
        pass


def main() -> None:
    _ensure_std_streams()
    _enable_native_faulthandler()
    parser = argparse.ArgumentParser(description="Engenheiro de Corrida Hibrido para iRacing (App Desktop Nativo)")
    parser.add_argument("--mode", choices=("auto", "iracing", "mock"), default=None, help="Fonte de telemetria")
    parser.add_argument("--config", type=Path, default=None, help="Arquivo settings.yaml")
    parser.add_argument("--dry-run-audio", action="store_true", help="Executa sem reproduzir audio no dispositivo")
    parser.add_argument("--no-ui", action="store_true", help="Executa apenas no terminal (sem janela desktop)")
    parser.add_argument("--no-voice", action="store_true", help="Nao inicia a escuta continua do microfone")
    parser.add_argument("--ask", type=str, default=None, help="Executa uma pergunta/comando unico e encerra")
    args = parser.parse_args()

    cfg_path, env_path = _resolve_runtime_paths(args.config)
    load_dotenv(env_path)
    if not is_frozen():
        load_dotenv()

    one_shot = bool(args.ask)
    effective_mode = args.mode or ("iracing" if is_frozen() else "auto")
    crash_manager = GlobalCrashManager(
        mode=effective_mode,
        log_dir=get_user_data_dir() / "logs" / "crashes",
    )
    crash_manager.install()
    single_instance: SingleInstanceGuard | None = None
    app: RaceEngineerApp | None = None

    try:
        if not one_shot:
            single_instance = SingleInstanceGuard(lock_file=get_user_data_dir() / "apex_ai.instance.json")
            replaced_pids = single_instance.acquire_and_replace_previous(mode=effective_mode)
            if replaced_pids:
                print(f"[INSTANCIA] Instancia anterior do Apex AI encerrada (PIDs: {replaced_pids}).", flush=True)

        settings = load_settings(cfg_path)
        app = RaceEngineerApp(
            settings=settings,
            config_path=cfg_path,
            env_path=env_path,
            mode=args.mode or ("iracing" if is_frozen() else None),
            dry_run_audio=args.dry_run_audio,
            enable_voice=False if (one_shot or args.no_voice) else None,
        )

        if not one_shot and not args.no_ui:
            try:
                from src.ui.desktop.window import run_desktop_app
            except ModuleNotFoundError as exc:
                print(
                    f"[ERRO] Dependencia nao encontrada ({exc}).\n"
                    "Use o Python do ambiente virtual: .\\.venv\\Scripts\\python.exe -m src.main --mode auto\n"
                    "Ou abra clicando duas vezes em abrir_engenheiro.bat"
                )
                return

            print("Abrindo Painel Secundario do Engenheiro (App Desktop Nativo)...", flush=True)
            run_desktop_app(
                app,
                on_ready=lambda: app.start(enable_hotkeys=True),
                crash_manager=crash_manager,
                single_instance=single_instance,
            )
            return

        app.start(enable_hotkeys=not one_shot)
        time.sleep(0.25)

        if args.ask:
            app.handle_command(args.ask)
            app.audio.wait_until_idle(timeout=20.0)
            return

        voice_info = (
            f"ON (wake: {', '.join(app.voice.wake_words)})"
            if (app.voice and app.voice.is_running)
            else "OFF"
        )
        print(
            "=== Engenheiro de Corrida Hibrido (Terminal) ===\n"
            f"Telemetria: {app.latest_state.source.upper()} | Voz: {type(app.tts).__name__} ({app.tts.voice_name}) | "
            f"Radio FX: {'ON' if app.audio.radio_filter else 'OFF'} | Microfone: {voice_info}\n"
        )
        while True:
            try:
                line = input("Piloto > ")
            except EOFError:
                break
            if not app.handle_command(line):
                break
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        report = crash_manager.handle_exception(type(exc), exc, exc.__traceback__, context="main")
        if report is not None and not args.no_ui and not one_shot:
            _show_fatal_crash_dialog(report)
    finally:
        crash_manager.uninstall()
        if app is not None:
            app.stop()
        if single_instance is not None:
            single_instance.release()


if __name__ == "__main__":
    main()
