from __future__ import annotations

import math
from pathlib import Path

from src.actions.auto_fuel import AutoFuelConfig, AutoFuelController
from src.actions.pit_controller import PitController
from src.main import RaceEngineerApp
from src.telemetry.iracing_client import IRacingClient
from src.telemetry.mock_client import MockTelemetryClient
from src.telemetry.monitor import load_settings
from src.telemetry.state import CarDiagnosticsState, FuelState, PitState, RaceState, TimingState, TrackWeatherState


def _make_state(
    *,
    session_type: str = "Race",
    fuel_l: float = 10.0,
    avg: float = 3.0,
    laps_rem: int | None = 10,
    time_rem: float | None = None,
    last_lap: float | None = 90.0,
    on_pit: bool = False,
    in_stall: bool = False,
    max_cap: float = 100.0,
    pit_sv_flags: int = 0,
    pit_sv_fuel: float = 0.0,
) -> RaceState:
    return RaceState(
        connected=True,
        is_on_track=True,
        session_type=session_type,
        session_laps_remain=laps_rem,
        session_time_remain_sec=time_rem,
        timing=TimingState(current_lap=5, last_lap_time_sec=last_lap, best_lap_time_sec=last_lap),
        fuel=FuelState(level_l=fuel_l, avg_per_lap_l=avg, max_capacity_l=max_cap),
        pit=PitState(on_pit_road=on_pit, in_pit_stall=in_stall, pit_sv_flags=pit_sv_flags, pit_sv_fuel_l=pit_sv_fuel),
    )


def test_autofuel_lap_and_timed_race_and_manual_override() -> None:
    mock = MockTelemetryClient()
    pit = PitController(mock, audio_player=None, announce_confirmations=False)
    af = AutoFuelController(
        pit,
        AutoFuelConfig(enabled=True, safety_margin_laps=0.7, trigger_mode="on_pit_entry"),
        sdk_sync_grace_sec=0.0,
    )

    # Em Treino / Qualy nao deve sobrescrever tanque!
    assert af.evaluate(_make_state(session_type="Practice", on_pit=True)) is None
    assert af.evaluate(_make_state(session_type="Open Qualify", on_pit=True)) is None

    # Reset para sair de on_pit=True
    af.reset()

    # Na pista fora do pit -> nao dispara em modo on_pit_entry
    assert af.evaluate(_make_state(on_pit=False)) is None

    # Spawn direto no stall -> nao dispara
    assert af.evaluate(_make_state(on_pit=True, in_stall=True)) is None
    af.reset()
    assert af.evaluate(_make_state(on_pit=False)) is None

    # Entrou no pit road (10 voltas + 0.7 = 10.7 * 3.0 = 32.1 - 10.0 = 22.1 -> ceil 23 L)
    sent = af.evaluate(_make_state(on_pit=True))
    assert sent == 23.0
    assert pit.history[-1].action == "fuel" and pit.history[-1].value == 23

    # Alteracao manual no F4 Black Box do iRacing pausa Auto-Fuel
    assert af.evaluate(_make_state(on_pit=True, pit_sv_flags=0x10, pit_sv_fuel=10.0)) is None
    assert af.manual_override_active is True

    # Conclusao de parada no stall libera novamente
    assert af.evaluate(_make_state(on_pit=True, in_stall=True)) is None
    assert af.evaluate(_make_state(on_pit=True, in_stall=False)) is None
    assert af.manual_override_active is False

    # Corrida por tempo: 900s / 90s = 10 voltas + 0.7 -> 23 L
    af_cont = AutoFuelController(pit, AutoFuelConfig(enabled=True, safety_margin_laps=0.7, trigger_mode="continuous"), sdk_sync_grace_sec=0.0)
    sent_timed = af_cont.evaluate(_make_state(laps_rem=None, time_rem=900.0, last_lap=90.0))
    assert sent_timed == 23.0

    # Histerese: mesma volta ou mesma necessidade nao reenvia
    assert af_cont.evaluate(_make_state(laps_rem=None, time_rem=900.0, last_lap=90.0)) is None


def test_advanced_sdk_fields_and_ai_snapshot() -> None:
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
            "SessionTick": 20,
            "IsOnTrack": True,
            "PlayerCarIdx": 0,
            "CarIdxPosition": [1],
            "dcTractionControl": 4.0,
            "dcTractionControl2": 2.0,
            "dcABS": 5.0,
            "EnergyERSBatteryPct": 0.735,
            "DRS_Status": 2,
            "P2P_Count": 3,
            "P2P_Status": 1,
            "WindVel": 5.0,
            "WindDir": math.pi / 2.0,
            "Skies": 1,
            "WeekendInfo": {
                "TrackDisplayName": "Spa",
                "WeekendOptions": {"TrackRubberState": "moderately high usage"},
            },
            "DriverInfo": {"DriverCarIdx": 0, "Drivers": [{"CarIdx": 0, "UserName": "P1", "CarNumber": "1"}]},
        }
    )
    client._connected = True
    st = client.read_state()
    assert st.diagnostics.tc_level == 4.0
    assert st.diagnostics.tc2_level == 2.0
    assert st.diagnostics.abs_level == 5.0
    assert st.diagnostics.ers_battery_pct == 73.5
    assert st.diagnostics.drs_status == 2
    assert st.diagnostics.p2p_remaining == 3
    assert st.diagnostics.p2p_active is True
    assert st.weather.wind_vel_kph == 18.0
    assert st.weather.wind_dir_deg == 90.0
    assert st.weather.skies_label == "Parcialmente nublado"
    assert st.weather.track_rubber_state == "moderately high usage"

    snap = st.to_ai_snapshot()
    assert snap["diagnostics"]["ers_battery_pct"] == 73.5
    assert snap["diagnostics"]["tc_level"] == 4.0
    assert snap["weather"]["wind_vel_kph"] == 18.0
    assert snap["weather"]["track_rubber_state"] == "moderately high usage"


def test_autofuel_settings_persist(tmp_path: Path) -> None:
    cfg = load_settings(Path("config/settings.yaml"))
    cfg_path = tmp_path / "settings.yaml"
    app = RaceEngineerApp(cfg, config_path=cfg_path, mode="mock", dry_run_audio=True, enable_voice=False)
    try:
        pub = app.apply_settings_update(
            {"auto_fuel": {"enabled": True, "safety_margin_laps": 1.2, "trigger_mode": "continuous"}, "_silent": True}
        )
        assert pub["auto_fuel"]["enabled"] is True
        assert pub["auto_fuel"]["safety_margin_laps"] == 1.2
        assert pub["auto_fuel"]["trigger_mode"] == "continuous"
        reloaded = load_settings(cfg_path)
        assert reloaded["auto_fuel"]["enabled"] is True
        assert reloaded["auto_fuel"]["trigger_mode"] == "continuous"
    finally:
        app.stop()
