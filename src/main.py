from __future__ import annotations

import argparse
from collections import deque
from collections.abc import Callable
from datetime import datetime
import faulthandler
import gc
import json
import os
from pathlib import Path
import re
import secrets
import sys
import threading
import time
from typing import Any
import uuid

from dotenv import load_dotenv
import yaml

from src.actions.auto_fuel import AutoFuelConfig, AutoFuelController
from src.actions.command_router import CommandAction, REVERSIBLE_ACTION_DOMAINS, UI_TAB_LABELS
from src.actions.pit_controller import PitController
from src.ai.env_config import api_key_id, normalize_api_key, normalize_api_keys, save_env_api_keys
from src.ai.providers import PROVIDER_MAP, normalize_provider_priority, validate_ollama_base_url
from src.ai.strategist import RaceStrategist
from src.audio.alerts import AlertPriority
from src.audio.model_paths import (
    DEFAULT_PIPER_VOICE,
    DEFAULT_WHISPER_MODEL,
    download_piper_voice,
    is_piper_model_available,
    is_whisper_model_available,
)
from src.audio.player import AudioPlayer
from src.audio.tts_client import (
    EdgeTTSClient,
    PiperTTSClient,
    VOICE_CATALOG,
    _is_edge_runtime_available,
    create_tts_client,
    list_voice_catalog,
)
from src.audio.voice_listener import WakeWordVoiceListener
from src.diagnostics.crash_reporter import GlobalCrashManager
from src.diagnostics.single_instance import SingleInstanceGuard
from src.input.hotkeys import HotkeyManager
from src.input.ptt import PushToTalkMonitor, format_ptt_binding
from src.obs.overlay_server import OBSOverlayServer
from src.rules.engine import DEFAULT_ENABLED_RULES, RulesConfig, RulesEngine
from src.telemetry.base import TelemetryClient
from src.telemetry.track_map import TrackMapBuilder, compute_pit_exit_projection
from src.telemetry.lap_analyzer import LapCornerAnalyzer
from src.telemetry.monitor import create_client, load_settings, render_plain
from src.telemetry.session_store import SessionStore
from src.telemetry.state import RaceState
from src.version import get_resource_path, get_user_data_dir, is_frozen


SETTINGS_SCHEMA_VERSION = 2

_AIO_PRESETS: tuple[str, ...] = (
    "oled_hc",
    "f1_telemetry",
    "gt3_amber",
    "night_red",
    "paddock_green",
    "daylight_hc",
    "custom",
)
_AIO_COLOR_KEYS: tuple[str, ...] = (
    "bg",
    "surface",
    "surface_alt",
    "border",
    "text",
    "muted",
    "accent",
    "good",
    "warn",
    "bad",
    "purple",
    "player_bg",
)
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _sanitize_all_in_one_ui(raw: Any) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    preset = str(src.get("preset") or "oled_hc").strip().lower()
    if preset not in _AIO_PRESETS:
        preset = "oled_hc"
    try:
        font_scale = max(85, min(135, int(round(float(src.get("font_scale", 100))))))
    except (TypeError, ValueError):
        font_scale = 100
    density = str(src.get("density") or "normal").strip().lower()
    if density not in ("normal", "compact"):
        density = "normal"
    raw_colors = src.get("colors")
    colors: dict[str, str] = {}
    if isinstance(raw_colors, dict):
        for key in _AIO_COLOR_KEYS:
            val = raw_colors.get(key)
            if isinstance(val, str):
                clean = val.strip()
                if _HEX_COLOR_RE.match(clean):
                    colors[key] = clean.lower()
    return {
        "preset": preset,
        "font_scale": font_scale,
        "density": density,
        "colors": colors,
    }

_ALL_OVERLAY_IDS: tuple[str, ...] = (
    "standings",
    "relative",
    "spotter_rejoin",
    "inputs",
    "radar",
    "pit_lane",
    "delta_bar",
    "gap_rivals",
    "mini_fuel",
    "track_map",
    "apex_ai",
)


def _trim_process_working_set() -> None:
    """Forca coleta de lixo e pede ao Windows para devolver paginas ociosas de RAM."""
    gc.collect()
    if os.name == "nt":
        try:
            import ctypes
            import ctypes.wintypes as wt

            k32 = ctypes.windll.kernel32
            psapi = ctypes.windll.psapi
            k32.GetCurrentProcess.restype = wt.HANDLE
            psapi.EmptyWorkingSet.argtypes = [wt.HANDLE]
            psapi.EmptyWorkingSet.restype = wt.BOOL
            psapi.EmptyWorkingSet(k32.GetCurrentProcess())
        except Exception:
            pass


def migrate_settings_for_offline_voice(settings: dict[str, Any]) -> bool:
    """Migra configs antigas (v1.1.x) para voz 100% local quando os modelos estao presentes."""
    cur_ver = int(settings.get("settings_schema_version") or 1)
    if cur_ver >= SETTINGS_SCHEMA_VERSION:
        return False

    audio_cfg = settings.setdefault("audio", {})
    voice_cfg = settings.setdefault("voice", {})

    piper_voice = str(audio_cfg.get("piper_voice") or DEFAULT_PIPER_VOICE)
    audio_cfg.setdefault("piper_voice", piper_voice)
    audio_cfg.setdefault("piper_speed", 1.18)

    whisper_model = str(voice_cfg.get("whisper_model") or DEFAULT_WHISPER_MODEL)
    if is_whisper_model_available(whisper_model):
        if not str(voice_cfg.get("stt_provider") or "").strip():
            voice_cfg["stt_provider"] = "whisper"
        voice_cfg.setdefault("whisper_model", whisper_model)

    settings["settings_schema_version"] = SETTINGS_SCHEMA_VERSION
    return True


def _apply_key_patch(keys: list[str], patch: dict[str, Any]) -> list[str]:
    """Aplica o pedido da interface: api_key troca/remove a 1a chave; add_keys e remove_key_ids editam a lista."""
    result = list(keys)
    if "api_key" in patch:
        result[:1] = [normalize_api_key(str(patch.get("api_key") or ""))]
    remove_ids = patch.get("remove_key_ids")
    if isinstance(remove_ids, list):
        result = [k for k in result if api_key_id(k) not in remove_ids]
    add_keys = patch.get("add_keys")
    if isinstance(add_keys, list):
        result += [str(k or "") for k in add_keys]
    return normalize_api_keys(result)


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
        self._last_feed_ts: float = 0.0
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
            volume=float(audio_cfg.get("volume", 100)) / 100.0,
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
        self._voice_download_lock = threading.Lock()
        self._voice_download_id: str | None = None
        self._ui_nav_lock = threading.Lock()
        self._ui_nav_seq: int = 0
        self._ui_nav_tab: str = "pitwall"
        self._ui_nav_sub_view: str | None = None
        self._undo_lock = threading.Lock()
        self._undo_stack: deque[dict[str, Any]] = deque(maxlen=10)
        self.strategist = RaceStrategist(
            model=str(ai_cfg.get("text_model", "gemini-3.5-flash-lite")),
            audio_player=self.audio,
            pit_controller=self.pit,
            lap_analyzer=self.lap_analyzer,
            session_store=self.session_store,
            overlay_handler=self._apply_overlay_action,
            overlay_state_getter=self._get_overlays_snapshot,
            ui_nav_handler=self.request_ui_navigation,
            volume_handler=self._apply_volume_action,
            speech_speed_handler=self._apply_speech_speed_action,
            voice_switch_handler=self._apply_voice_switch_action,
            revert_handler=self._apply_revert_last_action,
            action_batch_recorder=self._begin_reversible_action_batch,
            max_history_turns=int(ai_cfg.get("history_turns", 6)),
            provider_priority=ai_cfg.get("provider_priority"),
            providers_config=ai_cfg.get("providers"),
            env_path=self.env_path,
        )

        self._state_lock = threading.Lock()
        self._config_file_lock = threading.Lock()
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
        stt_provider = str(voice_cfg.get("stt_provider") or "whisper")
        whisper_model = str(voice_cfg.get("whisper_model") or DEFAULT_WHISPER_MODEL)
        ptt_binding = voice_cfg.get("ptt_binding")
        self.voice: WakeWordVoiceListener | None = WakeWordVoiceListener(
            wake_words=list(voice_cfg.get("wake_words") or ["apex", "engenheiro"]),
            on_command=self._on_voice_command,
            mic_device=voice_cfg.get("mic_device"),
            energy_threshold=float(voice_cfg.get("energy_threshold", 0.015)),
            language=str(voice_cfg.get("language", "pt-BR")),
            mode=voice_mode,
            stt_provider=stt_provider,
            whisper_model=whisper_model,
            silence_timeout_sec=float(voice_cfg.get("silence_timeout_sec", 0.90)),
            groq_whisper_auto=bool(voice_cfg.get("groq_whisper_auto", True)),
            get_groq_api_key=lambda: self.strategist.get_provider_key("groq"),
            should_listen=lambda: self.latest_state.connected,
            should_pause_wake=lambda: self.audio.is_speaking,
            on_barge_in=self._on_voice_barge_in,
            get_spoken_text=lambda: self.audio.current_text,
        )
        self.ptt = PushToTalkMonitor(
            binding=str(ptt_binding) if ptt_binding else None,
            on_press=self._on_ptt_press,
            on_release=self._on_ptt_release,
        )
        self._voice_autostart = bool(voice_enabled)

        obs_cfg = settings.get("obs") if isinstance(settings.get("obs"), dict) else {}
        self._obs_enabled = bool(obs_cfg.get("enabled", False))
        self.obs_server = OBSOverlayServer(
            get_state=lambda: self.latest_state,
            port=int(obs_cfg.get("port", 4747)),
            get_track_points=self.get_track_map_points,
            get_apex_live=self.get_apex_live_snapshot,
            get_wheel_model=self.get_active_wheel_model,
        )
        perf_cfg = settings.get("performance") if isinstance(settings.get("performance"), dict) else {}
        self._economy_mode = bool(perf_cfg.get("economy_mode", False))
        try:
            self._standby_unload_sec = max(5.0, float(perf_cfg.get("auto_unload_standby_sec", 45.0)))
        except (TypeError, ValueError):
            self._standby_unload_sec = 45.0
        self._cache_trim_callbacks: list[Any] = []
        self._companion_callback: Any = None
        self._overlays_reset_seq: int = 0
        comp_cfg = settings.setdefault("companion", {})
        if isinstance(comp_cfg, dict):
            comp_cfg.setdefault("enabled", False)
            comp_cfg.setdefault("port", 4780)
            comp_cfg.setdefault("allow_controls", False)
            comp_cfg.setdefault("pin", "")

    def get_track_map_points(self, track_name: str) -> list[tuple[float, float]] | None:
        m = self.track_map.get_map(track_name)
        return list(m.points) if m is not None else None

    def get_active_wheel_model(self) -> str:
        from src.input.wheel_catalog import resolve_wheel_model

        with self._settings_lock:
            ov_inp = (self.settings.get("overlays") or {}).get("inputs") or {}
            override = ov_inp.get("wheel_model") if isinstance(ov_inp, dict) else None
        return resolve_wheel_model(override)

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

    @property
    def overlays_reset_seq(self) -> int:
        with self._settings_lock:
            return self._overlays_reset_seq

    def reset_overlay_positions(self) -> dict[str, Any]:
        """Limpa as coordenadas salvas de todos os overlays e incrementa o sinal de reset."""
        ov_patch: dict[str, Any] = {"scale": 1.0, "opacity": 0.95}
        for oid in _ALL_OVERLAY_IDS:
            ov_patch[oid] = {"x": None, "y": None}
        with self._settings_lock:
            self._overlays_reset_seq += 1
        self.apply_settings_update({"overlays": ov_patch, "_silent": True})
        return self._get_overlays_snapshot()

    @property
    def downloading_voice_id(self) -> str | None:
        with self._voice_download_lock:
            return self._voice_download_id

    def request_ui_navigation(self, tab: str, sub_view: str | None = None) -> None:
        valid_tabs = ("pitwall", "grid", "telemetry", "overlays", "discord", "help", "settings", "credits", "allinone")
        clean_tab = str(tab or "").strip().lower()
        if clean_tab not in valid_tabs:
            return
        clean_sub = str(sub_view).strip().lower() if sub_view else None
        if clean_sub not in ("standings", "relative", "map"):
            clean_sub = None
        with self._ui_nav_lock:
            self._ui_nav_seq += 1
            self._ui_nav_tab = clean_tab
            self._ui_nav_sub_view = clean_sub

    def get_ui_navigation_state(self) -> dict[str, Any]:
        with self._ui_nav_lock:
            return {
                "seq": self._ui_nav_seq,
                "tab": self._ui_nav_tab,
                "sub_view": self._ui_nav_sub_view,
            }

    def _apply_volume_action(self, mode: str, value: int) -> int:
        if mode == "set":
            if value < 0:
                if self.audio.volume_pct == 0:
                    new_pct = self.audio.toggle_mute()
                else:
                    new_pct = self.audio.volume_pct
            else:
                new_pct = self.audio.set_volume_pct(value)
        elif mode == "adjust":
            new_pct = self.audio.set_volume_pct(self.audio.volume_pct + value)
        else:
            new_pct = self.audio.volume_pct
        self.apply_settings_update({"audio": {"volume": new_pct}, "_silent": True})
        return new_pct

    def _apply_speech_speed_action(self, mode: str, value: float) -> str:
        if isinstance(self.tts, PiperTTSClient):
            base_spd = float(self.tts.speed)
            raw_new = value if mode == "set" else (base_spd + value)
            new_spd = round(max(0.75, min(1.65, raw_new)), 2)
            self.apply_settings_update({"audio": {"piper_speed": new_spd}, "_silent": True})
            return f"velocidade de fala ajustada para {new_spd:.2f}x"
        if isinstance(self.tts, EdgeTTSClient):
            cur_raw = str(self.tts.rate or "+40%").strip().replace("%", "")
            try:
                cur_pct = int(cur_raw)
            except ValueError:
                cur_pct = 40
            if mode == "set":
                new_pct = int(round((value - 1.0) * 100))
            else:
                new_pct = cur_pct + int(round(value * 100))
            new_pct = max(-25, min(65, new_pct))
            rate_str = f"{new_pct:+d}%"
            self.apply_settings_update({"audio": {"edge_rate": rate_str}, "_silent": True})
            return f"velocidade de fala ajustada para {rate_str}"
        raw_cur = float((self.settings.get("audio") or {}).get("piper_speed", 1.18))
        new_spd = round(max(0.75, min(1.65, value if mode == "set" else (raw_cur + value))), 2)
        self.apply_settings_update({"audio": {"piper_speed": new_spd}, "_silent": True})
        return f"velocidade de fala ajustada para {new_spd:.2f}x"

    def _apply_voice_switch_action(self, requested: str) -> tuple[bool, str]:
        import unicodedata

        def _norm(txt: str) -> str:
            nfkd = unicodedata.normalize("NFKD", (txt or "").lower())
            return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).strip()

        def _short(entry: dict[str, Any]) -> str:
            return str(entry.get("label") or entry.get("voice") or "").split("(")[0].strip()

        req = _norm(requested)
        catalog = list_voice_catalog()
        available = [e for e in catalog if e.get("installed")]
        avail_names = [_short(e) for e in available]
        avail_str = ", ".join(avail_names) if avail_names else "nenhuma instalada"

        target: dict[str, Any] | None = None
        if req in ("feminina", "mulher", "voz feminina", "voz de mulher"):
            fem_avail = [e for e in available if e.get("gender") == "F"]
            if fem_avail:
                target = next((e for e in fem_avail if "francisca" in _norm(_short(e))), fem_avail[0])
            else:
                target = next((e for e in catalog if e.get("gender") == "F"), None)
        elif req in ("masculina", "homem", "voz masculina", "voz de homem"):
            masc_avail = [e for e in available if e.get("gender") == "M"]
            if masc_avail:
                target = next((e for e in masc_avail if "faber" in _norm(_short(e))), masc_avail[0])
            else:
                target = next((e for e in catalog if e.get("gender") == "M"), None)
        else:
            for e in catalog:
                short_n = _norm(_short(e))
                if req and (
                    req == _norm(str(e.get("id") or ""))
                    or req == _norm(str(e.get("voice") or ""))
                    or req == short_n
                    or req in short_n
                    or short_n in req
                ):
                    target = e
                    break

        if target is None:
            return False, f"Não encontrei essa voz. As disponíveis agora são: {avail_str}."

        short_target = _short(target)
        if not target.get("installed"):
            if target.get("provider") == "piper":
                return (
                    False,
                    f"A voz {short_target} ainda não está baixada e não vou fazer download durante a corrida. "
                    f"Disponíveis agora: {avail_str}. Você pode baixar nas Configurações quando sair da pista.",
                )
            return False, f"A voz {short_target} não está disponível agora. Disponíveis: {avail_str}."

        self.select_voice(str(target["id"]), download_if_missing=False, speak_sample=False)
        return True, f"voz alterada para {short_target}"

    def select_voice(
        self,
        voice_id: str,
        download_if_missing: bool = True,
        speak_sample: bool = False,
    ) -> dict[str, Any]:
        """Seleciona voz do catalogo (Piper offline ou Edge online) baixando modelo se preciso."""
        entry = next((v for v in VOICE_CATALOG if v["id"] == voice_id), None)
        if entry is None:
            raise ValueError(f"Voz desconhecida: {voice_id}")
        prov = str(entry["provider"])
        v_name = str(entry["voice"])

        if prov == "piper" and not is_piper_model_available(v_name):
            if not download_if_missing:
                raise RuntimeError(f"Modelo Piper '{v_name}' não instalado.")
            with self._voice_download_lock:
                if self._voice_download_id is not None:
                    raise RuntimeError("Já existe um download de voz em andamento.")
                self._voice_download_id = voice_id
            try:
                download_piper_voice(v_name)
            finally:
                with self._voice_download_lock:
                    self._voice_download_id = None

        audio_patch: dict[str, Any] = {"tts_provider": prov}
        if prov == "piper":
            audio_patch["piper_voice"] = v_name
        elif prov == "edge":
            audio_patch["edge_voice"] = v_name

        updated = self.apply_settings_update({"audio": audio_patch, "_silent": True})
        if speak_sample and self.audio._worker is not None and self.audio._worker.is_alive():
            self.audio.enqueue_tts(
                f"Voz alterada para {str(entry['label']).split('(')[0].strip()}.",
                key=f"voice_sample_{v_name}",
                priority=AlertPriority.HIGH,
                cooldown_sec=0.0,
                category="ai",
            )
        return {
            "ok": True,
            "voice_id": voice_id,
            "settings": updated,
            "voices": list_voice_catalog(),
        }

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
            self._last_feed_ts = time.time()
        self._append_radio_audit({"kind": kind, "tag": tag, "text": text})

    def get_apex_live_snapshot(self) -> dict[str, Any]:
        """Retorna snapshot ao vivo da voz, transcricao e ultima acao para o overlay OBS do Apex AI."""
        with self._feed_lock:
            items = list(self._feed)
            last_ts = self._last_feed_ts

        def _pick(kind: str) -> dict[str, str] | None:
            for item in reversed(items):
                if item.get("kind") == kind:
                    return {
                        "tag": str(item.get("tag") or ""),
                        "text": str(item.get("text") or ""),
                        "time": str(item.get("time") or ""),
                    }
            return None

        voice = self.voice
        apex_ov = self._get_overlays_snapshot().get("apex_ai")
        show_cards = bool(apex_ov.get("show_context_cards", False)) if isinstance(apex_ov, dict) else False
        return {
            "voice_enabled": bool(voice and voice.is_running),
            "voice_status": str(voice.status if voice is not None else "disabled"),
            "voice_rms": round(float(voice.last_rms), 4) if voice is not None else 0.0,
            "output_rms": round(float(self.audio.output_rms), 4),
            "is_speaking": bool(self.audio.is_speaking),
            "last_pilot": _pick("pilot"),
            "last_reply": _pick("radio"),
            "last_action": _pick("pit"),
            "last_activity_ts": last_ts,
            "feed_count": len(items),
            "show_context_cards": show_cards,
        }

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
        if key and not key.startswith("ai_reply_") and not key.startswith("voice_sample_"):
            self.strategist.record_radio_callout(self.latest_state, key, text)

    def _on_voice_barge_in(self) -> None:
        interrupted = self.audio.interrupt_speech(clear_pending=True)
        if interrupted:
            print("\n[RADIO] Fala interrompida pelo piloto (barge-in).", flush=True)

    def _clear_undo_stack(self) -> None:
        with self._undo_lock:
            self._undo_stack.clear()

    def _begin_reversible_action_batch(
        self,
        actions: list[CommandAction],
        state: RaceState,
    ) -> Callable[[list[str]], None] | None:
        domains = {REVERSIBLE_ACTION_DOMAINS[a.name] for a in actions if a.name in REVERSIBLE_ACTION_DOMAINS}
        if not domains:
            return None
        captured: dict[str, Any] = {}
        if "pit" in domains:
            captured["pit"] = {
                "flags": int(state.pit.pit_sv_flags),
                "fuel_l": float(state.pit.pit_sv_fuel_l),
                "tire_compound": state.pit.pit_sv_tire_compound,
            }
        if "overlays" in domains:
            ov = self._get_overlays_snapshot()
            captured["overlays"] = {
                "locked": bool(ov.get("locked", True)),
                "enabled": {
                    oid: bool((ov.get(oid) or {}).get("enabled", False))
                    for oid in _ALL_OVERLAY_IDS
                },
            }
        if "ui_nav" in domains:
            nav = self.get_ui_navigation_state()
            captured["ui_nav"] = {
                "tab": str(nav.get("tab") or "pitwall"),
                "sub_view": nav.get("sub_view"),
            }
        if "volume" in domains:
            captured["volume"] = int(self.audio.volume_pct)
        if "speech_speed" in domains:
            with self._settings_lock:
                audio_cfg = dict(self.settings.get("audio") or {})
            piper_spd = (
                float(self.tts.speed)
                if isinstance(self.tts, PiperTTSClient)
                else float(audio_cfg.get("piper_speed", 1.18))
            )
            edge_rate = (
                str(self.tts.rate or "+40%")
                if isinstance(self.tts, EdgeTTSClient)
                else str(audio_cfg.get("edge_rate") or "+40%")
            )
            captured["speech_speed"] = {"piper_speed": piper_spd, "edge_rate": edge_rate}
        if "voice" in domains:
            captured["voice"] = str(self.get_public_settings()["audio"]["active_voice_id"])

        def _commit(executed_descs: list[str]) -> None:
            if not executed_descs:
                return
            with self._undo_lock:
                self._undo_stack.append(
                    {
                        "domains": captured,
                        "actions_summary": list(executed_descs),
                    }
                )

        return _commit

    def _apply_revert_last_action(self) -> tuple[bool, str]:
        with self._undo_lock:
            if not self._undo_stack:
                return False, "Não há ajustes recentes para reverter."
            entry = self._undo_stack.pop()

        domains: dict[str, Any] = entry.get("domains") or {}
        restored_parts: list[str] = []

        if "pit" in domains:
            p = domains["pit"]
            self.pit.restore_service_plan(
                int(p["flags"]),
                float(p["fuel_l"]),
                p.get("tire_compound"),
                announce=False,
            )
            restored_parts.append("plano de box restaurado")

        if "overlays" in domains:
            ov_prev = domains["overlays"]
            restore_patch: dict[str, Any] = {"locked": bool(ov_prev.get("locked", True))}
            for oid, en in (ov_prev.get("enabled") or {}).items():
                if oid in _ALL_OVERLAY_IDS:
                    restore_patch[oid] = {"enabled": bool(en)}
            self.apply_settings_update({"overlays": restore_patch, "_silent": True})
            restored_parts.append("overlays restaurados")

        if "ui_nav" in domains:
            nav = domains["ui_nav"]
            tab = str(nav.get("tab") or "pitwall")
            sub = nav.get("sub_view")
            self.request_ui_navigation(tab, str(sub) if sub else None)
            lbl = UI_TAB_LABELS.get(tab, tab)
            restored_parts.append(f"tela {lbl} restaurada")

        if "volume" in domains:
            prev_vol = int(domains["volume"])
            new_vol = self._apply_volume_action("set", prev_vol)
            restored_parts.append(f"volume restaurado para {new_vol}%")

        if "speech_speed" in domains:
            spd = domains["speech_speed"]
            self.apply_settings_update(
                {
                    "audio": {
                        "piper_speed": float(spd.get("piper_speed", 1.18)),
                        "edge_rate": str(spd.get("edge_rate") or "+40%"),
                    },
                    "_silent": True,
                }
            )
            restored_parts.append("velocidade de fala restaurada")

        if "voice" in domains:
            prev_voice_id = str(domains["voice"] or "")
            if prev_voice_id:
                try:
                    self.select_voice(prev_voice_id, download_if_missing=False, speak_sample=False)
                    restored_parts.append("voz anterior restaurada")
                except Exception:
                    restored_parts.append("voz anterior indisponível para restaurar")

        if not restored_parts:
            return False, "Não há ajustes recentes para reverter."
        return True, f"Revertido: {', '.join(restored_parts)}."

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

    def set_companion_callback(self, cb: Any) -> None:
        self._companion_callback = cb

    @property
    def economy_mode(self) -> bool:
        return self._economy_mode

    def register_cache_trim_callback(self, cb: Any) -> None:
        self._cache_trim_callbacks.append(cb)

    def _run_cache_trim_callbacks(self) -> None:
        for cb in list(self._cache_trim_callbacks):
            try:
                cb()
            except Exception:
                pass

    def _warmup_local_voice_async(self) -> None:
        tts = self.tts
        if isinstance(tts, PiperTTSClient) and tts.is_configured and not getattr(tts, "_warmed_up", False):
            threading.Thread(
                target=tts.warmup,
                name="PiperWarmup",
                daemon=True,
            ).start()
        voice = self.voice
        if voice is not None and voice.is_running and voice.stt_provider == "whisper":
            threading.Thread(
                target=voice.warmup_local_models,
                name="WhisperWarmup",
                daemon=True,
            ).start()

    def _unload_idle_voice_models(self) -> bool:
        freed = False
        tts = self.tts
        if hasattr(tts, "unload") and not self.audio.is_speaking:
            try:
                freed = bool(tts.unload()) or freed
            except Exception:
                pass
        voice = self.voice
        if voice is not None and hasattr(voice, "unload_local_models"):
            try:
                freed = bool(voice.unload_local_models()) or freed
            except Exception:
                pass
        self._run_cache_trim_callbacks()
        if freed:
            _trim_process_working_set()
        return freed

    def get_companion_settings(self) -> dict[str, Any]:
        with self._settings_lock:
            raw = self.settings.get("companion")
            comp = dict(raw) if isinstance(raw, dict) else {}
        try:
            port = max(1024, min(65535, int(comp.get("port", 4780))))
        except (TypeError, ValueError):
            port = 4780
        raw_pin = str(comp.get("pin") or "").strip()
        pin = raw_pin if len(raw_pin) == 4 and raw_pin.isdigit() else ""
        return {
            "enabled": bool(comp.get("enabled", False)),
            "port": port,
            "allow_controls": bool(comp.get("allow_controls", False)),
            "pin": pin,
        }

    def regenerate_companion_pin(self) -> str:
        new_pin = f"{secrets.randbelow(10000):04d}"
        self.apply_settings_update({"companion": {"pin": new_pin}, "_silent": True})
        return new_pin

    def get_public_settings(self) -> dict[str, Any]:
        with self._settings_lock:
            ui_raw = dict(self.settings.get("ui") or {})
            audio_raw = dict(self.settings.get("audio") or {})
            ov_snap = self._get_overlays_snapshot()
        comp_snap = self.get_companion_settings()
        try:
            font_scale = max(85, min(135, int(round(float(ui_raw.get("font_scale", 100))))))
        except (TypeError, ValueError):
            font_scale = 100
        cur_tts_provider = "piper" if isinstance(self.tts, PiperTTSClient) else ("edge" if isinstance(self.tts, EdgeTTSClient) else str(audio_raw.get("tts_provider") or "piper"))
        cur_piper_voice = self.tts.voice_name if isinstance(self.tts, PiperTTSClient) else str(audio_raw.get("piper_voice") or DEFAULT_PIPER_VOICE)
        cur_edge_voice = self.tts.voice_name if isinstance(self.tts, EdgeTTSClient) else str(audio_raw.get("edge_voice") or "pt-BR-AntonioNeural")
        active_voice_id = f"{cur_tts_provider}:{cur_piper_voice if cur_tts_provider == 'piper' else cur_edge_voice}"
        return {
            "voice": {
                "enabled": bool(self.voice and self.voice.is_running),
                "mode": self.voice.mode if self.voice else "wake_word",
                "stt_provider": self.voice.stt_provider if self.voice else "whisper",
                "groq_whisper_auto": bool(self.voice.groq_whisper_auto) if self.voice else True,
                "active_stt_engine": self.voice.active_stt_engine if self.voice else "whisper_local",
                "groq_key_available": bool(self.strategist.get_provider_key("groq")),
                "whisper_model": self.voice.whisper_model if self.voice else DEFAULT_WHISPER_MODEL,
                "ptt_binding": self.ptt.binding,
                "ptt_formatted": format_ptt_binding(self.ptt.binding) if self.ptt.binding else "",
                "wake_words": list(self.voice.wake_words) if self.voice else [],
                "mic_device": self.voice.mic_device if self.voice else None,
                "energy_threshold": self.voice.energy_threshold if self.voice else 0.015,
                "silence_timeout_sec": self.voice.silence_timeout_sec if self.voice else 0.90,
            },
            "audio": {
                "radio_filter": self.audio.radio_filter,
                "volume": self.audio.volume_pct,
                "tts_provider": cur_tts_provider,
                "piper_voice": cur_piper_voice,
                "edge_voice": cur_edge_voice,
                "active_voice_id": active_voice_id,
                "piper_speed": self.tts.speed if isinstance(self.tts, PiperTTSClient) else float(audio_raw.get("piper_speed", 1.18)),
                "edge_rate": self.tts.rate if isinstance(self.tts, EdgeTTSClient) else str(audio_raw.get("edge_rate") or "+40%"),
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
            "companion": comp_snap,
            "performance": {
                "economy_mode": self._economy_mode,
                "auto_unload_standby_sec": int(round(self._standby_unload_sec)),
            },
            "ui": {
                "theme": str(ui_raw.get("theme") or "dark") if str(ui_raw.get("theme") or "dark") in ("dark", "light") else "dark",
                "font_scale": font_scale,
                "v2_video_watched": bool(ui_raw.get("v2_video_watched", False)),
                "v2_tour_completed": bool(ui_raw.get("v2_tour_completed", False)),
                "show_discord_card": bool(ui_raw.get("show_discord_card", True)),
                "minimize_to_tray": bool(ui_raw.get("minimize_to_tray", False)),
                "start_minimized_to_tray": bool(ui_raw.get("start_minimized_to_tray", False)),
                "all_in_one": _sanitize_all_in_one_ui(ui_raw.get("all_in_one")),
            },
            "auto_fuel": {
                "enabled": self.auto_fuel.config.enabled,
                "safety_margin_laps": self.auto_fuel.config.safety_margin_laps,
                "trigger_mode": self.auto_fuel.config.trigger_mode,
                "manual_override": self.auto_fuel.manual_override_active,
            },
            "ai": self.strategist.get_providers_public_state(),
        }

    def apply_settings_update(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Aplica alteracoes vindas das Configuracoes ao vivo e salva em config/settings.yaml."""
        ov_snapshot: dict[str, Any] | None = None
        companion_changed = False
        should_trim_memory = False
        yaml_text: str | None = None
        ai_feed_msg: tuple[str, str, str] | None = None

        with self._settings_lock:
            rules_patch = patch.get("alerts", {}).get("rules")
            if isinstance(rules_patch, dict):
                for rule_id, enabled in rules_patch.items():
                    self.rules.set_rule_enabled(rule_id, bool(enabled))
                self.lap_analyzer.enabled = self.rules.is_rule_enabled("corner_coaching")
                self.settings.setdefault("alerts", {})["rules"] = dict(self.rules.config.enabled_rules)

            audio_patch = patch.get("audio", {})
            if "volume" in audio_patch:
                try:
                    vol_pct = self.audio.set_volume_pct(int(round(float(audio_patch["volume"]))))
                    self.settings.setdefault("audio", {})["volume"] = vol_pct
                except (TypeError, ValueError):
                    pass
            if "radio_filter" in audio_patch:
                self.audio.radio_filter = bool(audio_patch["radio_filter"])
                self.settings.setdefault("audio", {})["radio_filter"] = self.audio.radio_filter
            if "output_device" in audio_patch:
                self.audio.output_device = audio_patch["output_device"]
                self.settings.setdefault("audio", {})["output_device"] = self.audio.output_device
            if "edge_rate" in audio_patch:
                rate_str = str(audio_patch["edge_rate"]).strip()
                if rate_str:
                    self.settings.setdefault("audio", {})["edge_rate"] = rate_str
                    if isinstance(self.tts, EdgeTTSClient):
                        self.tts.rate = rate_str
            if "piper_speed" in audio_patch:
                try:
                    spd = max(0.6, min(2.0, float(audio_patch["piper_speed"])))
                except (TypeError, ValueError):
                    spd = 1.18
                self.settings.setdefault("audio", {})["piper_speed"] = spd
                if isinstance(self.tts, PiperTTSClient):
                    self.tts.speed = spd
            recreate_tts = False
            if "piper_voice" in audio_patch:
                pv = str(audio_patch["piper_voice"] or "").strip()
                if pv:
                    old_pv = str(self.settings.get("audio", {}).get("piper_voice") or "")
                    self.settings.setdefault("audio", {})["piper_voice"] = pv
                    if pv != old_pv or (isinstance(self.tts, PiperTTSClient) and self.tts.voice_name != pv):
                        recreate_tts = True
            if "edge_voice" in audio_patch:
                ev = str(audio_patch["edge_voice"] or "").strip()
                if ev:
                    old_ev = str(self.settings.get("audio", {}).get("edge_voice") or "")
                    self.settings.setdefault("audio", {})["edge_voice"] = ev
                    if ev != old_ev or (isinstance(self.tts, EdgeTTSClient) and self.tts.voice_name != ev):
                        recreate_tts = True
            if "tts_provider" in audio_patch:
                prov = str(audio_patch["tts_provider"]).strip().lower()
                if prov in ("piper", "edge", "gemini", "auto"):
                    self.settings.setdefault("audio", {})["tts_provider"] = prov
                    recreate_tts = True
            if recreate_tts:
                old_tts = self.tts
                eff_prov = str(self.settings.get("audio", {}).get("tts_provider") or "piper").strip().lower()
                new_tts = create_tts_client(self.settings, provider=eff_prov)
                if old_tts is not new_tts and hasattr(old_tts, "unload"):
                    try:
                        old_tts.unload()
                    except Exception:
                        pass
                self.tts = new_tts
                self.audio.tts_client = new_tts
                if isinstance(new_tts, PiperTTSClient) and new_tts.is_configured and self.latest_state.connected:
                    threading.Thread(
                        target=new_tts.warmup,
                        name="PiperWarmup",
                        daemon=True,
                    ).start()

            voice_patch = patch.get("voice", {})
            if self.voice is not None and voice_patch:
                self.voice.update_config(
                    wake_words=voice_patch.get("wake_words"),
                    energy_threshold=voice_patch.get("energy_threshold"),
                    mic_device=voice_patch.get("mic_device", ...),
                    mode=voice_patch.get("mode"),
                    stt_provider=voice_patch.get("stt_provider"),
                    whisper_model=voice_patch.get("whisper_model"),
                    silence_timeout_sec=voice_patch.get("silence_timeout_sec"),
                    groq_whisper_auto=voice_patch.get("groq_whisper_auto"),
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
                v_cfg["stt_provider"] = self.voice.stt_provider
                v_cfg["groq_whisper_auto"] = bool(self.voice.groq_whisper_auto)
                v_cfg["whisper_model"] = self.voice.whisper_model
                v_cfg["ptt_binding"] = self.ptt.binding
                v_cfg["wake_words"] = list(self.voice.wake_words)
                v_cfg["mic_device"] = self.voice.mic_device
                v_cfg["energy_threshold"] = self.voice.energy_threshold
                v_cfg["silence_timeout_sec"] = self.voice.silence_timeout_sec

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
                if "theme" in ui_patch:
                    t_val = str(ui_patch["theme"] or "dark").strip().lower()
                    if t_val in ("dark", "light"):
                        ui_cfg["theme"] = t_val
                if "font_scale" in ui_patch:
                    try:
                        ui_cfg["font_scale"] = max(85, min(135, int(round(float(ui_patch["font_scale"])))))
                    except (TypeError, ValueError):
                        pass
                if "v2_video_watched" in ui_patch:
                    ui_cfg["v2_video_watched"] = bool(ui_patch["v2_video_watched"])
                if "v2_tour_completed" in ui_patch:
                    ui_cfg["v2_tour_completed"] = bool(ui_patch["v2_tour_completed"])
                if "show_discord_card" in ui_patch:
                    ui_cfg["show_discord_card"] = bool(ui_patch["show_discord_card"])
                if "minimize_to_tray" in ui_patch:
                    ui_cfg["minimize_to_tray"] = bool(ui_patch["minimize_to_tray"])
                if "start_minimized_to_tray" in ui_patch:
                    ui_cfg["start_minimized_to_tray"] = bool(ui_patch["start_minimized_to_tray"])
                if "all_in_one" in ui_patch and isinstance(ui_patch["all_in_one"], dict):
                    aio_patch = ui_patch["all_in_one"]
                    cur_aio = _sanitize_all_in_one_ui(ui_cfg.get("all_in_one"))
                    merged_colors = dict(cur_aio["colors"])
                    if "colors" in aio_patch and isinstance(aio_patch["colors"], dict):
                        if len(aio_patch["colors"]) == 0:
                            merged_colors = {}
                        else:
                            for k, v in aio_patch["colors"].items():
                                if k in _AIO_COLOR_KEYS and isinstance(v, str) and _HEX_COLOR_RE.match(v.strip()):
                                    merged_colors[k] = v.strip().lower()
                    merged_aio = {
                        "preset": aio_patch.get("preset", cur_aio["preset"]),
                        "font_scale": aio_patch.get("font_scale", cur_aio["font_scale"]),
                        "density": aio_patch.get("density", cur_aio["density"]),
                        "colors": merged_colors,
                    }
                    ui_cfg["all_in_one"] = _sanitize_all_in_one_ui(merged_aio)

            comp_patch = patch.get("companion")
            if isinstance(comp_patch, dict):
                comp_cfg = self.settings.setdefault("companion", {})
                if "enabled" in comp_patch:
                    comp_cfg["enabled"] = bool(comp_patch["enabled"])
                    companion_changed = True
                if "port" in comp_patch:
                    try:
                        comp_cfg["port"] = max(1024, min(65535, int(comp_patch["port"])))
                        companion_changed = True
                    except (TypeError, ValueError):
                        pass
                if "allow_controls" in comp_patch:
                    comp_cfg["allow_controls"] = bool(comp_patch["allow_controls"])
                if "pin" in comp_patch:
                    raw_pin = str(comp_patch["pin"] or "").strip()
                    if len(raw_pin) == 4 and raw_pin.isdigit():
                        comp_cfg["pin"] = raw_pin
                    elif raw_pin == "":
                        comp_cfg["pin"] = ""
                if bool(comp_cfg.get("allow_controls", False)):
                    cur_pin = str(comp_cfg.get("pin") or "").strip()
                    if not (len(cur_pin) == 4 and cur_pin.isdigit()):
                        comp_cfg["pin"] = f"{secrets.randbelow(10000):04d}"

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

            perf_patch = patch.get("performance")
            if isinstance(perf_patch, dict):
                perf_cfg = self.settings.setdefault("performance", {})
                if "auto_unload_standby_sec" in perf_patch:
                    try:
                        self._standby_unload_sec = max(5.0, float(perf_patch["auto_unload_standby_sec"]))
                        perf_cfg["auto_unload_standby_sec"] = int(round(self._standby_unload_sec))
                    except (TypeError, ValueError):
                        pass
                if "economy_mode" in perf_patch:
                    want_eco = bool(perf_patch["economy_mode"])
                    if want_eco != self._economy_mode:
                        if want_eco:
                            cur_ov_cfg = self.settings.setdefault("overlays", {})
                            saved_overlays = [
                                oid
                                for oid in _ALL_OVERLAY_IDS
                                if isinstance(cur_ov_cfg.get(oid), dict) and bool(cur_ov_cfg[oid].get("enabled", False))
                            ]
                            cur_tts_prov = (
                                "piper"
                                if isinstance(self.tts, PiperTTSClient)
                                else ("edge" if isinstance(self.tts, EdgeTTSClient) else str(self.settings.get("audio", {}).get("tts_provider") or "piper"))
                            )
                            cur_stt_prov = self.voice.stt_provider if self.voice is not None else str(self.settings.get("voice", {}).get("stt_provider") or "whisper")
                            perf_cfg["saved_before_economy"] = {
                                "stt_provider": cur_stt_prov,
                                "tts_provider": cur_tts_prov,
                                "obs_enabled": self._obs_enabled,
                                "companion_enabled": bool(self.settings.get("companion", {}).get("enabled", False)),
                                "corner_coaching": self.rules.is_rule_enabled("corner_coaching"),
                                "enabled_overlays": saved_overlays,
                            }
                            if self.voice is not None:
                                self.voice.update_config(stt_provider="google")
                                self.voice.unload_local_models()
                                self.settings.setdefault("voice", {})["stt_provider"] = self.voice.stt_provider
                            if _is_edge_runtime_available():
                                old_tts = self.tts
                                self.settings.setdefault("audio", {})["tts_provider"] = "edge"
                                new_tts = create_tts_client(self.settings, provider="edge")
                                if old_tts is not new_tts and hasattr(old_tts, "unload"):
                                    try:
                                        old_tts.unload()
                                    except Exception:
                                        pass
                                self.tts = new_tts
                                self.audio.tts_client = new_tts
                            self._obs_enabled = False
                            if self.obs_server.is_running:
                                self.obs_server.stop()
                            self.settings.setdefault("obs", {})["enabled"] = False
                            comp_cfg = self.settings.setdefault("companion", {})
                            if comp_cfg.get("enabled", False):
                                comp_cfg["enabled"] = False
                                companion_changed = True
                            self.rules.set_rule_enabled("corner_coaching", False)
                            self.lap_analyzer.enabled = False
                            self.settings.setdefault("alerts", {})["rules"] = dict(self.rules.config.enabled_rules)
                            for oid in _ALL_OVERLAY_IDS:
                                entry = cur_ov_cfg.setdefault(oid, {})
                                if isinstance(entry, dict):
                                    entry["enabled"] = False
                            ov_snapshot = {k: (dict(v) if isinstance(v, dict) else v) for k, v in cur_ov_cfg.items()}
                            self._economy_mode = True
                            perf_cfg["economy_mode"] = True
                            should_trim_memory = True
                            if not patch.get("_silent"):
                                ai_feed_msg = (
                                    "MODO ECONOMIA",
                                    "Modo Economia (PC Fraco) ativado: RAM reduzida, voz em nuvem leve e overlays/OBS/LAN desligados.",
                                    "MODO ECONOMIA ATIVADO",
                                )
                        else:
                            saved = perf_cfg.get("saved_before_economy") if isinstance(perf_cfg.get("saved_before_economy"), dict) else {}
                            restore_stt = str(saved.get("stt_provider") or "whisper").strip().lower()
                            restore_tts = str(saved.get("tts_provider") or "piper").strip().lower()
                            restore_obs = bool(saved.get("obs_enabled", False))
                            restore_comp = bool(saved.get("companion_enabled", False))
                            restore_coach = bool(saved.get("corner_coaching", True))
                            restore_ovs = [str(o) for o in (saved.get("enabled_overlays") or []) if str(o) in _ALL_OVERLAY_IDS]

                            if self.voice is not None:
                                self.voice.update_config(stt_provider=restore_stt)
                                self.settings.setdefault("voice", {})["stt_provider"] = self.voice.stt_provider
                            old_tts = self.tts
                            if restore_tts not in ("piper", "edge", "gemini", "auto"):
                                restore_tts = "piper"
                            self.settings.setdefault("audio", {})["tts_provider"] = restore_tts
                            new_tts = create_tts_client(self.settings, provider=restore_tts)
                            if old_tts is not new_tts and hasattr(old_tts, "unload"):
                                try:
                                    old_tts.unload()
                                except Exception:
                                    pass
                            self.tts = new_tts
                            self.audio.tts_client = new_tts
                            self._obs_enabled = restore_obs
                            if restore_obs and not self.obs_server.is_running:
                                self.obs_server.start()
                            elif not restore_obs and self.obs_server.is_running:
                                self.obs_server.stop()
                            self.settings.setdefault("obs", {})["enabled"] = restore_obs
                            comp_cfg = self.settings.setdefault("companion", {})
                            if bool(comp_cfg.get("enabled", False)) != restore_comp:
                                comp_cfg["enabled"] = restore_comp
                                companion_changed = True
                            self.rules.set_rule_enabled("corner_coaching", restore_coach)
                            self.lap_analyzer.enabled = restore_coach
                            self.settings.setdefault("alerts", {})["rules"] = dict(self.rules.config.enabled_rules)
                            cur_ov_cfg = self.settings.setdefault("overlays", {})
                            for oid in restore_ovs:
                                entry = cur_ov_cfg.setdefault(oid, {})
                                if isinstance(entry, dict):
                                    entry["enabled"] = True
                            ov_snapshot = {k: (dict(v) if isinstance(v, dict) else v) for k, v in cur_ov_cfg.items()}
                            self._economy_mode = False
                            perf_cfg["economy_mode"] = False
                            perf_cfg["saved_before_economy"] = {}
                            if self.latest_state.connected:
                                self._warmup_local_voice_async()
                            if not patch.get("_silent"):
                                ai_feed_msg = (
                                    "MODO PADRÃO",
                                    "Modo Economia desativado: preferências anteriores restauradas.",
                                    "MODO PADRÃO RESTAURADO",
                                )

            ai_patch = patch.get("ai")
            if isinstance(ai_patch, dict):
                ai_cfg = self.settings.setdefault("ai", {})
                keys_changed = False
                new_priority: list[str] | None = None
                if "provider_priority" in ai_patch and isinstance(ai_patch.get("provider_priority"), list):
                    new_priority = normalize_provider_priority(ai_patch.get("provider_priority"))
                    ai_cfg["provider_priority"] = list(new_priority)

                new_prov_cfgs: dict[str, dict[str, Any]] = {}
                new_prov_keys: dict[str, str | list[str]] = {}

                def _update_keys(pid: str, key_patch: dict[str, Any]) -> None:
                    nonlocal keys_changed
                    new_keys = _apply_key_patch(self.strategist.get_provider_keys(pid), key_patch)
                    new_prov_keys[pid] = save_env_api_keys(PROVIDER_MAP[pid].env_var, new_keys, self.env_path)
                    keys_changed = True

                if "api_key" in ai_patch:
                    _update_keys("gemini", {"api_key": ai_patch.get("api_key")})

                raw_provs = ai_patch.get("providers")
                if isinstance(raw_provs, dict):
                    saved_provs = ai_cfg.setdefault("providers", {})
                    if not isinstance(saved_provs, dict):
                        saved_provs = {}
                        ai_cfg["providers"] = saved_provs
                    for pid, p_patch in raw_provs.items():
                        pid_clean = str(pid or "").strip().lower()
                        spec = PROVIDER_MAP.get(pid_clean)
                        if spec is None or not isinstance(p_patch, dict):
                            continue
                        cur_entry = saved_provs.get(pid_clean)
                        if not isinstance(cur_entry, dict):
                            cur_entry = {}
                            saved_provs[pid_clean] = cur_entry
                        cfg_update: dict[str, Any] = {}
                        if "enabled" in p_patch:
                            enabled_val = bool(p_patch["enabled"])
                            cur_entry["enabled"] = enabled_val
                            cfg_update["enabled"] = enabled_val
                        if "model" in p_patch and str(p_patch.get("model") or "").strip():
                            model_val = str(p_patch["model"]).strip()
                            cur_entry["model"] = model_val
                            cfg_update["model"] = model_val
                            if pid_clean == "gemini":
                                ai_cfg["text_model"] = model_val
                        if pid_clean == "ollama" and "base_url" in p_patch:
                            url_val = validate_ollama_base_url(p_patch.get("base_url"))
                            cur_entry["base_url"] = url_val
                            cfg_update["base_url"] = url_val
                        if cfg_update:
                            new_prov_cfgs[pid_clean] = cfg_update
                        # SEGURANCA: chaves NUNCA entram em settings.yaml; apenas .env
                        if spec.env_var and any(f in p_patch for f in ("api_key", "add_keys", "remove_key_ids")):
                            _update_keys(pid_clean, p_patch)

                if new_priority is not None or new_prov_cfgs or new_prov_keys:
                    self.strategist.configure_providers(
                        provider_priority=new_priority,
                        providers_config=new_prov_cfgs or None,
                        provider_keys=new_prov_keys or None,
                    )
                if keys_changed and not patch.get("_silent"):
                    ai_state = self.strategist.get_providers_public_state()
                    if ai_state["configured"]:
                        active_lbl = ai_state.get("active_provider_label") or "IA"
                        cnt = int(ai_state.get("configured_count") or 1)
                        ai_feed_msg = (
                            f"IA · {active_lbl.upper()}",
                            f"Chave(s) salva(s) no .env — {cnt} provedor(es) ativo(s), prioridade #1: {active_lbl}.",
                            f"IA ATIVA · {active_lbl.upper()}",
                        )
                    else:
                        ai_feed_msg = (
                            "IA OFFLINE",
                            "Chave(s) de IA removida(s) — operando em modo offline (comandos locais ativos).",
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

        if companion_changed and self._companion_callback is not None:
            try:
                self._companion_callback()
            except Exception:
                pass

        if should_trim_memory:
            self._run_cache_trim_callbacks()
            _trim_process_working_set()

        if ai_feed_msg is not None:
            self._add_feed("pit", ai_feed_msg[0], ai_feed_msg[1])
            self.add_race_control_event(ai_feed_msg[2])

        if yaml_text is not None:
            self._write_config_atomic(self.config_path, yaml_text, self._config_file_lock)

        if not patch.get("_silent"):
            self._add_feed("pit", "CONFIG", "Configurações atualizadas e salvas.")
            self.add_race_control_event("CONFIGURAÇÕES ATUALIZADAS")
        return self.get_public_settings()

    @staticmethod
    def _write_config_atomic(cfg_path: Path, yaml_text: str, lock: threading.Lock | None = None) -> None:
        ctx = lock if lock is not None else threading.Lock()
        with ctx:
            tmp_cfg = cfg_path.with_name(
                f"{cfg_path.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp"
            )
            try:
                cfg_path.parent.mkdir(parents=True, exist_ok=True)
                tmp_cfg.write_text(yaml_text, encoding="utf-8")
                last_exc: Exception | None = None
                for attempt in range(4):
                    try:
                        os.replace(tmp_cfg, cfg_path)
                        return
                    except (PermissionError, OSError) as exc:
                        last_exc = exc
                        if attempt < 3:
                            time.sleep(0.04 * (attempt + 1))
                if last_exc is not None:
                    raise last_exc
            except Exception as exc:
                print(f"[AVISO] Falha ao salvar {cfg_path}: {exc}")
                try:
                    if tmp_cfg.exists():
                        tmp_cfg.unlink()
                except Exception:
                    pass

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
        disconnected_since: float | None = None
        standby_unloaded = False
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
                disconnected_since = None
                standby_unloaded = False
                self.rules.reset()
                self.auto_fuel.reset()
                self.track_map.reset()
                self.strategist.clear_history()
                self._clear_undo_stack()
                self._warmup_local_voice_async()
                self.add_race_control_event(f"SIMULADOR CONECTADO · {state.track_name.upper()}")
            elif not state.connected and was_connected:
                was_connected = False
                disconnected_since = tick_start
                standby_unloaded = False
                last_session_key = None
                self.rules.reset()
                self.auto_fuel.reset()
                self.track_map.reset()
                self.lap_analyzer.reset()
                self.strategist.clear_history()
                self._clear_undo_stack()
                self.add_race_control_event("SIMULADOR ENCERRADO · AGUARDANDO PRÓXIMA SESSÃO")

            if state.connected:
                cur_key = (state.car_name, state.track_name, state.session_type, state.subsession_id)
                if last_session_key is not None and cur_key != last_session_key:
                    self.rules.reset()
                    self.auto_fuel.reset()
                    self.track_map.reset()
                    self.strategist.clear_history()
                    self._clear_undo_stack()
                last_session_key = cur_key

                af_liters = self.auto_fuel.evaluate(state)
                if af_liters is not None:
                    self._add_feed("pit", "AUTO-FUEL", f"Combustível automático enviado ao box: {af_liters:.0f} L.")
                    self.add_race_control_event(f"AUTO-FUEL · {af_liters:.0f} L")

                if not self._economy_mode:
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

                eff_interval = (
                    (1.0 / min(30.0, max(1.0, self.capture_hz)))
                    if self._economy_mode
                    else capture_interval
                )
            else:
                if disconnected_since is None:
                    disconnected_since = tick_start
                if (
                    not standby_unloaded
                    and (tick_start - disconnected_since) >= self._standby_unload_sec
                    and not self.audio.is_speaking
                ):
                    self._unload_idle_voice_models()
                    standby_unloaded = True
                eff_interval = 0.5

            elapsed = time.monotonic() - tick_start
            sleep_for = eff_interval - elapsed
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

        if self.audio.is_speaking:
            self.audio.interrupt_speech(clear_pending=True)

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
                    "Tanque já suficiente até o fim — abastecimento desmarcado."
                    if (liters is not None and liters <= 0.0)
                    else (
                        f"Combustível ajustado automaticamente para {liters:.1f} L."
                        if liters is not None
                        else "Ainda sem média por volta para cálculo automático."
                    )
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
        bundled_cfg = get_resource_path("config", "settings.default.yaml")
        if not bundled_cfg.is_file():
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
    parser.add_argument("--ui", choices=("auto", "v2", "legacy"), default="auto", help="Motor de interface (v2=React/WebView2, legacy=PySide6)")
    parser.add_argument("--ui-dev", type=str, default=None, help="URL do Vite dev server para desenvolvimento da UI v2")
    parser.add_argument("--no-voice", action="store_true", help="Nao inicia a escuta continua do microfone")
    parser.add_argument("--ask", type=str, default=None, help="Executa uma pergunta/comando unico e encerra")
    parser.add_argument("--overlay-host", type=str, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--parent-pid", type=int, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.overlay_host:
        from src.ui.overlay_host import run_overlay_host

        run_overlay_host(args.overlay_host, parent_pid=args.parent_pid)
        return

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
        if migrate_settings_for_offline_voice(settings):
            try:
                RaceEngineerApp._write_config_atomic(
                    cfg_path,
                    yaml.safe_dump(settings, sort_keys=False, allow_unicode=True),
                )
            except Exception as exc:
                print(f"[AVISO] Falha ao salvar migracao de {cfg_path}: {exc}")
        app = RaceEngineerApp(
            settings=settings,
            config_path=cfg_path,
            env_path=env_path,
            mode=args.mode or ("iracing" if is_frozen() else None),
            dry_run_audio=args.dry_run_audio,
            enable_voice=False if (one_shot or args.no_voice) else None,
        )

        if not one_shot and not args.no_ui:
            use_v2 = False
            if args.ui == "v2":
                use_v2 = True
            elif args.ui == "auto":
                has_dist = get_resource_path("frontend", "dist", "index.html").is_file()
                if has_dist or args.ui_dev:
                    try:
                        import webview  # noqa: F401
                        use_v2 = True
                    except ImportError:
                        use_v2 = False

            if use_v2:
                from src.ui.desktop_v2 import run_desktop_v2_app

                print("Abrindo Apex AI v2 (React + Edge WebView2)...", flush=True)
                run_desktop_v2_app(
                    app,
                    on_ready=lambda: app.start(enable_hotkeys=True),
                    dev_url=args.ui_dev,
                    crash_manager=crash_manager,
                    single_instance=single_instance,
                )
                return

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
