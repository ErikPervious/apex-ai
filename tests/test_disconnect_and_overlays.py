from __future__ import annotations

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.telemetry.iracing_client import IRacingClient
from src.telemetry.state import RaceState
from src.ui.desktop.overlays import OverlayManager


class _FakeIRSDK:
    def __init__(self) -> None:
        self.is_initialized = True
        self.is_connected = True
        self.shutdown_calls = 0
        self.data: dict[str, object] = {
            "SessionTick": 100,
            "IsOnTrack": True,
            "PlayerCarIdx": 0,
            "CarIdxPosition": [1],
            "FuelLevel": 20.0,
        }

    def startup(self) -> bool:
        self.is_initialized = True
        return self.is_connected

    def shutdown(self) -> None:
        self.shutdown_calls += 1
        self.is_initialized = False

    def freeze_var_buffer_latest(self) -> None:
        pass

    def get_session_info_update_by_key(self, _key: str) -> int:
        return 1

    def __getitem__(self, key: str):
        return self.data.get(key)


def test_iracing_client_detects_stale_session_tick_and_shuts_down() -> None:
    client = IRacingClient(reconnect_interval_sec=0.0)
    fake = _FakeIRSDK()
    client._ir = fake
    client._connected = True
    client._stale_tick_timeout_sec = 0.05

    st1 = client.read_state()
    assert st1.connected is True
    assert st1.is_on_track is True

    # Simula fechamento do executavel onde a memoria compartilhada congela no mesmo SessionTick
    time.sleep(0.08)
    st2 = client.read_state()
    assert st2.connected is False
    assert st2.is_on_track is False
    assert fake.shutdown_calls == 1


def test_iracing_client_detects_sdk_disconnect_flag() -> None:
    client = IRacingClient(reconnect_interval_sec=0.0)
    fake = _FakeIRSDK()
    client._ir = fake
    client._connected = True

    fake.is_connected = False
    st = client.read_state()
    assert st.connected is False
    assert fake.shutdown_calls >= 1


def test_overlays_auto_hide_when_disconnected_or_in_garage() -> None:
    qapp = QApplication.instance() or QApplication([])
    current = RaceState(source="iracing", connected=False, is_on_track=False)

    mgr = OverlayManager(
        get_state=lambda: current,
        initial_config={
            "locked": True,
            "standings": {"enabled": True},
            "relative": {"enabled": True},
            "spotter_rejoin": {"enabled": True},
            "inputs": {"enabled": True},
            "radar": {"enabled": True},
            "pit_lane": {"enabled": True},
            "delta_bar": {"enabled": True},
            "mini_fuel": {"enabled": True},
            "track_map": {"enabled": True},
        },
    )
    qapp.processEvents()

    # Fora do jogo (travado): todos os overlays ficam ocultos
    assert not any(w.isVisible() for w in mgr.windows.values())

    # Destravado fora do jogo: ficam visiveis para arrastar posicao
    mgr.set_locked(False)
    qapp.processEvents()
    assert all(w.isVisible() for w in mgr.windows.values())

    # Travado de volta ainda fora do jogo: oculta tudo de novo
    mgr.set_locked(True)
    qapp.processEvents()
    assert not any(w.isVisible() for w in mgr.windows.values())

    # Conectado na garagem/replay (fora do carro): standings/relative visiveis, overlays de pista ocultos
    current = RaceState(source="iracing", connected=True, is_on_track=False)
    mgr._tick_slow()
    mgr._tick_fast()
    qapp.processEvents()
    assert mgr.windows["standings"].isVisible()
    assert mgr.windows["relative"].isVisible()
    assert not mgr.windows["inputs"].isVisible()
    assert not mgr.windows["spotter_rejoin"].isVisible()
    assert not mgr.windows["radar"].isVisible()
    assert not mgr.windows["pit_lane"].isVisible()
    assert not mgr.windows["delta_bar"].isVisible()
    assert not mgr.windows["mini_fuel"].isVisible()
    assert not mgr.windows["track_map"].isVisible()

    # Entrou na pista (fora do pit road): todos visiveis EXCETO pit_lane
    current = RaceState(source="iracing", connected=True, is_on_track=True)
    mgr._tick_slow()
    mgr._tick_fast()
    qapp.processEvents()
    assert not mgr.windows["pit_lane"].isVisible()
    assert all(w.isVisible() for oid, w in mgr.windows.items() if oid != "pit_lane")

    # Entrou no pit road: pit_lane aparece automaticamente
    from src.telemetry.state import PitState
    current = RaceState(source="iracing", connected=True, is_on_track=True, pit=PitState(on_pit_road=True, pit_speed_limit_kph=60.0))
    mgr._tick_fast()
    qapp.processEvents()
    assert mgr.windows["pit_lane"].isVisible()

    # Fechou o jogo e voltou pro menu de selecao de corrida: oculta tudo de novo
    current = RaceState(source="iracing", connected=False, is_on_track=False)
    mgr._tick_slow()
    mgr._tick_fast()
    qapp.processEvents()
    assert not any(w.isVisible() for w in mgr.windows.values())

    mgr.close_all()


def test_ai_voice_ptt_and_ui_blocked_when_disconnected() -> None:
    from pathlib import Path
    from unittest.mock import MagicMock

    from src.main import RaceEngineerApp
    from src.telemetry.monitor import load_settings
    from src.ui.desktop.window import PitWallWindow

    qapp = QApplication.instance() or QApplication([])
    cfg = load_settings(Path("config/settings.yaml"))
    for k in ("standings", "relative", "spotter_rejoin", "inputs"):
        cfg["overlays"][k]["enabled"] = False

    app = RaceEngineerApp(cfg, mode="iracing", dry_run_audio=True, enable_voice=False)
    app.strategist.ask = MagicMock()
    app.pit.clear_all = MagicMock()

    with app._state_lock:
        app._latest_state = RaceState(source="iracing", connected=False, is_on_track=False)

    # Tentativas de IA, pit, voz e PTT fora de sessao nao devem gastar tokens nem disparar acoes
    app.handle_command("Qual a melhor estratégia de pit agora?")
    app.handle_command("/pit clear")
    app._on_voice_command("como esta o combustivel?")
    app._on_ptt_press()
    assert app.strategist.ask.call_count == 0
    assert app.pit.clear_all.call_count == 0
    assert app.voice is not None and not app.voice.is_ptt_active

    # No PitWallWindow, controles interativos ficam desabilitados fora do jogo e reativam ao conectar
    win = PitWallWindow(app)
    win._refresh_ui()
    qapp.processEvents()
    assert not any(t.isEnabled() for t in win._tiles.values())
    assert not any(b.isEnabled() for b in win._quick_buttons)
    assert not win._ed_cmd.isEnabled()
    assert not win._btn_send.isEnabled()

    with app._state_lock:
        app._latest_state = RaceState(source="iracing", connected=True, is_on_track=True)
    win._refresh_ui()
    qapp.processEvents()
    assert all(t.isEnabled() for t in win._tiles.values())
    assert all(b.isEnabled() for b in win._quick_buttons)
    assert win._ed_cmd.isEnabled()
    assert win._btn_send.isEnabled()

    win.close()
    app.stop()
