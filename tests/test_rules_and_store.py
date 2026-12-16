from __future__ import annotations

from pathlib import Path

from src.rules.engine import RulesEngine
from src.telemetry.mock_client import MockTelemetryClient
from src.telemetry.session_store import SessionStore


def test_rules_engine_rejoin_voice_transitions() -> None:
    client = MockTelemetryClient()
    client.connect()
    engine = RulesEngine()

    s0 = client.read_state()
    assert engine.evaluate(s0) == []

    s_hold = client.read_state()
    s_hold.speed_kph = 25.0
    s_hold.rejoin_active = True
    s_hold.rejoin_status = "hold"
    s_hold.rejoin_gap_sec = 1.4
    events_hold = engine.evaluate(s_hold)
    assert any(e.alert_id == "rejoin_hold" for e in events_hold)

    s_clear = client.read_state()
    s_clear.rejoin_active = True
    s_clear.rejoin_status = "clear"
    s_clear.rejoin_gap_sec = 7.5
    events_clear = engine.evaluate(s_clear)
    assert any(e.alert_id == "rejoin_clear" for e in events_clear)


def test_session_store_separates_online_official_and_offline(tmp_path: Path) -> None:
    store = SessionStore(base_dir=tmp_path / "sessions", mock_dir=tmp_path / "mock")

    f_off, _ = store.create_session_paths("Mazda MX-5 Cup", "Okayama", "offline", "Race")
    f_on, _ = store.create_session_paths("Mazda MX-5 Cup", "Okayama", "online_official", "Race")
    assert "offline" in f_off.parts
    assert "online_official" in f_on.parts

    store.update_profile_from_session(
        car_name="Mazda MX-5 Cup",
        track_name="Okayama",
        environment="offline",
        session_type="Race",
        session_file=f_off,
        laps=[{"lap_time_sec": 111.2, "clean": True, "abs_pct": 3.0, "fuel_used_l": 1.4}],
        corner_summary=[],
        incidents=0,
    )
    store.update_profile_from_session(
        car_name="Mazda MX-5 Cup",
        track_name="Okayama",
        environment="online_official",
        session_type="Race",
        session_file=f_on,
        laps=[{"lap_time_sec": 111.6, "clean": True, "abs_pct": 5.5, "fuel_used_l": 1.45}],
        corner_summary=[],
        incidents=2,
    )

    ctx = store.get_ai_career_context("Mazda MX-5 Cup", "Okayama", "online_official")
    assert ctx is not None
    assert ctx["pb_online_official_sec"] == 111.6
    assert ctx["pb_offline_sec"] == 111.2
    assert ctx["pressure_comparison"]["best_lap_delta_online_vs_offline_sec"] == 0.4
