from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.actions.command_router import CommandRouter
from src.main import RaceEngineerApp
from src.obs.overlay_server import OBS_OVERLAY_SPECS, _OVERLAY_RENDERERS, serialize_obs_state
from src.rules.engine import RulesEngine
from src.telemetry.iracing_client import parse_pit_speed_limit_kph
from src.telemetry.monitor import load_settings
from src.telemetry.state import PitState, RaceState, RivalInfo, TimingState
from src.ui.desktop.bo2_widgets import Bo2RelativeWidget, Bo2StandingsWidget
from src.ui.desktop.extra_overlays import DeltaBarWidget, MiniFuelWidget, PitLaneBarWidget
from src.ui.desktop.overlays import OverlayManager


def test_parse_pit_speed_limit_kph() -> None:
    assert parse_pit_speed_limit_kph("60.00 kph") == 60.0
    assert parse_pit_speed_limit_kph("80 kph") == 80.0
    assert parse_pit_speed_limit_kph("45.00 mph") == 72.4
    assert parse_pit_speed_limit_kph(100) == 100.0
    assert parse_pit_speed_limit_kph(None) is None
    assert parse_pit_speed_limit_kph("invalid") is None


def test_pit_limiter_off_rule_fires_once_per_entry() -> None:
    eng = RulesEngine()
    base = RaceState(connected=True, is_on_track=True)
    eng.evaluate(base)

    fast_no_lim = RaceState(
        connected=True,
        is_on_track=True,
        speed_kph=74.0,
        pit=PitState(on_pit_road=True, in_pit_stall=False, pit_speed_limit_kph=60.0, pit_limiter_on=False),
    )
    ev1 = eng.evaluate(fast_no_lim)
    assert [e.alert_id for e in ev1] == ["pit_limiter_off"]

    # Segundo tick na mesma entrada -> nao spamma
    ev2 = eng.evaluate(fast_no_lim)
    assert ev2 == []

    # Ligou o limitador e desligou de novo acima do limite -> rearma
    lim_on = RaceState(
        connected=True,
        is_on_track=True,
        speed_kph=59.0,
        pit=PitState(on_pit_road=True, in_pit_stall=False, pit_speed_limit_kph=60.0, pit_limiter_on=True),
    )
    assert eng.evaluate(lim_on) == []
    ev3 = eng.evaluate(fast_no_lim)
    assert [e.alert_id for e in ev3] == ["pit_limiter_off"]


def test_new_overlays_router_obs_and_customizer() -> None:
    qapp = QApplication.instance() or QApplication([])

    for phrase, expected in (
        ("liga a barra de pit", ("pit_lane", True)),
        ("esconde o overlay de pit lane", ("pit_lane", False)),
        ("mostra a barra de delta", ("delta_bar", True)),
        ("oculta o overlay de delta", ("delta_bar", False)),
        ("ativa o mini combustivel", ("mini_fuel", True)),
        ("desliga o mini fuel", ("mini_fuel", False)),
    ):
        acts = CommandRouter.parse_local_actions(phrase)
        assert len(acts) == 1 and acts[0].name == "set_overlay"
        assert acts[0].params == {"target": expected[0], "enabled": expected[1]}

    for oid in ("pit_lane", "delta_bar", "mini_fuel"):
        assert any(spec[0] == oid for spec in OBS_OVERLAY_SPECS)
        assert oid in _OVERLAY_RENDERERS
        html = _OVERLAY_RENDERERS[oid]("http://127.0.0.1:4747", "/assets")
        assert "startLoop(" in html and "AbortController" in html

    st = RaceState(
        connected=True,
        is_on_track=True,
        timing=TimingState(delta_to_best_sec=-0.25, delta_to_optimal_sec=-0.05),
        pit=PitState(on_pit_road=True, pit_speed_limit_kph=60.0, pit_limiter_on=True),
    )
    obs_data = serialize_obs_state(st)
    assert obs_data["pit_speed_limit_kph"] == 60.0
    assert obs_data["pit_limiter_on"] is True
    assert obs_data["delta_best_sec"] == -0.25
    assert obs_data["delta_opt_sec"] == -0.05

    mgr = OverlayManager(
        get_state=lambda: st,
        initial_config={
            "locked": True,
            "scale": 1.25,
            "opacity": 0.70,
            "standings_rows": 14,
            "relative_each_side": 3,
            "pit_lane": {"enabled": True},
            "delta_bar": {"enabled": True},
            "mini_fuel": {"enabled": True},
            "radar": {"enabled": True, "opacity": 0.65},
        },
    )
    qapp.processEvents()
    assert isinstance(mgr.pit_lane_widget, PitLaneBarWidget)
    assert isinstance(mgr.delta_widget, DeltaBarWidget)
    assert isinstance(mgr.mini_fuel_widget, MiniFuelWidget)
    assert mgr.standings_widget._max_rows == 14
    assert mgr.relative_widget._cars_each_side == 3
    assert mgr.windows["pit_lane"].width() == int(round(460 * 1.25))
    assert abs(mgr.windows["delta_bar"].windowOpacity() - 0.70) < 0.05
    assert abs(mgr.radar_widget._opacity - 0.65) < 0.02
    assert mgr.windows["radar"].windowOpacity() == 1.0
    mgr.close_all()


def test_customizer_shrink_scale_and_dynamic_rows() -> None:
    qapp = QApplication.instance() or QApplication([])
    st = RaceState(connected=True, is_on_track=True)
    mgr = OverlayManager(
        get_state=lambda: st,
        initial_config={
            "locked": True,
            "scale": 0.75,
            "standings_rows": 14,
            "relative_each_side": 5,
            "standings": {"enabled": True},
            "relative": {"enabled": True},
            "inputs": {"enabled": True},
        },
    )
    qapp.processEvents()
    assert mgr.windows["standings"].width() == int(round(650 * 0.75))
    assert mgr.windows["standings"].height() == int(round((58 + 14 * 27) * 0.75))
    assert mgr.windows["relative"].height() == int(round((54 + 11 * 26) * 0.75))
    assert mgr.windows["inputs"].width() == int(round(540 * 0.75))
    mgr.close_all()


def test_iracing_pit_limiter_engine_warnings_precedence() -> None:
    from src.telemetry.iracing_client import IRacingClient

    class _FakeIR:
        is_initialized = True
        is_connected = True

        def __init__(self, data):
            self._data = data

        def freeze_var_buffer_latest(self):
            pass

        def get_session_info_update_by_key(self, _k):
            return 1

        def __getitem__(self, k):
            return self._data.get(k)

    client = IRacingClient(reconnect_interval_sec=0.0)
    client._ir = _FakeIR(
        {
            "SessionTick": 10,
            "IsOnTrack": True,
            "PlayerCarIdx": 0,
            "CarIdxPosition": [1],
            "dcPitSpeedLimiter": 0.0,
            "EngineWarnings": 0x10,
            "WeekendInfo": {"TrackDisplayName": "Interlagos", "TrackPitSpeedLimit": "60.00 kph"},
            "DriverInfo": {"DriverCarIdx": 0, "Drivers": [{"CarIdx": 0, "UserName": "P1", "CarNumber": "44"}]},
        }
    )
    client._connected = True
    st = client.read_state()
    assert st.pit.pit_speed_limit_kph == 60.0
    assert st.pit.pit_limiter_on is True


def test_multiclass_standings_grouping() -> None:
    standings = [
        RivalInfo(car_idx=1, driver_name="Proto 1", car_number="1", position=1, class_position=1, lap_dist_pct=0.5, on_pit_road=False, car_class_id=10, car_class_name="GTP", car_class_color="#f59e0b"),
        RivalInfo(car_idx=2, driver_name="Proto 2", car_number="2", position=2, class_position=2, lap_dist_pct=0.45, on_pit_road=False, car_class_id=10, car_class_name="GTP", car_class_color="#f59e0b"),
        RivalInfo(car_idx=3, driver_name="GT3 Lead", car_number="44", position=3, class_position=1, lap_dist_pct=0.3, on_pit_road=False, car_class_id=20, car_class_name="GT3", car_class_color="#38bdf8", is_player=True),
        RivalInfo(car_idx=4, driver_name="GT3 Rival", car_number="7", position=4, class_position=2, lap_dist_pct=0.28, on_pit_road=False, car_class_id=20, car_class_name="GT3", car_class_color="#38bdf8"),
    ]
    w = Bo2StandingsWidget(max_rows=10)
    items = w._build_multiclass_items(standings, 10)
    headers = [x for x in items if isinstance(x, dict) and x.get("kind") == "class_header"]
    assert [h["name"] for h in headers] == ["GTP", "GT3"]
    assert any(isinstance(x, RivalInfo) and x.is_player for x in items)

    rel_w = Bo2RelativeWidget(cars_each_side=2)
    assert rel_w._cars_each_side == 2


def test_tray_preferences_persist(tmp_path: Path) -> None:
    cfg = load_settings(Path("config/settings.yaml"))
    cfg_path = tmp_path / "settings.yaml"
    app = RaceEngineerApp(cfg, config_path=cfg_path, mode="mock", dry_run_audio=True, enable_voice=False)
    try:
        pub = app.apply_settings_update(
            {"ui": {"minimize_to_tray": True, "start_minimized_to_tray": True}, "_silent": True}
        )
        assert pub["ui"]["minimize_to_tray"] is True
        assert pub["ui"]["start_minimized_to_tray"] is True
        reloaded = load_settings(cfg_path)
        assert reloaded["ui"]["minimize_to_tray"] is True
        assert reloaded["ui"]["start_minimized_to_tray"] is True
    finally:
        app.stop()
