from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from src.actions.command_router import CommandRouter
from src.actions.pit_controller import PitController
from src.ai.strategist import ENGINEER_SYSTEM_PROMPT
from src.telemetry.iracing_client import IRacingClient
from src.telemetry.lap_analyzer import LapCornerAnalyzer, TelemetrySample
from src.telemetry.mock_client import MockTelemetryClient
from src.telemetry.session_store import SessionStore
from src.telemetry.state import (
    DriverInputState,
    FuelState,
    IncidentState,
    PitState,
    RaceState,
    TimingState,
    TrackSurface,
)


def _make_frame(
    *,
    lap: int,
    dist: float,
    lap_time: float,
    speed_kph: float = 160.0,
    steering_rad: float = 0.0,
    brake: float = 0.0,
    throttle: float = 0.8,
    fuel_l: float = 40.0,
    session_type: str = "Offline Testing",
) -> RaceState:
    return RaceState(
        connected=True,
        is_on_track=True,
        track_name="Lime Rock Park",
        car_name="BMW M2 Racing (G87)",
        session_type=session_type,
        session_environment="offline",
        speed_kph=speed_kph,
        gear=4,
        fuel=FuelState(level_l=fuel_l),
        timing=TimingState(current_lap=lap, lap_dist_pct=dist, current_lap_time_sec=lap_time),
        incidents=IncidentState(track_surface=TrackSurface.ON_TRACK),
        pit=PitState(on_pit_road=False, in_pit_stall=False),
        inputs=DriverInputState(throttle=throttle, brake=brake, steering_rad=steering_rad),
    )


def _run_synthetic_lap(
    analyzer: LapCornerAnalyzer,
    lap_num: int,
    total_time: float = 61.0,
    fuel_start: float = 40.0,
    fuel_end: float = 39.1,
    session_type: str = "Offline Testing",
    zero_lap_time: bool = False,
) -> None:
    steps = 120
    for i in range(steps):
        dist = i / steps
        lt = 0.0 if zero_lap_time else (dist * total_time)
        # 2 curvas de frenagem (dist ~0.18 e ~0.50) + 1 curva de alta por esterco (dist ~0.78)
        speed = 195.0
        steer = 0.0
        brake = 0.0
        if 0.12 <= dist <= 0.24:
            drop = math.sin(((dist - 0.12) / 0.12) * math.pi)
            speed = 195.0 - 90.0 * drop
            steer = 0.45 * drop
            brake = 0.8 if dist < 0.17 else 0.0
        elif 0.44 <= dist <= 0.56:
            drop = math.sin(((dist - 0.44) / 0.12) * math.pi)
            speed = 185.0 - 80.0 * drop
            steer = -0.40 * drop
            brake = 0.7 if dist < 0.49 else 0.0
        elif 0.72 <= dist <= 0.84:
            # Curva de alta velocidade sem frenagem forte (ex.: West Bend / Uphill em Lime Rock)
            curve = math.sin(((dist - 0.72) / 0.12) * math.pi)
            speed = 188.0 - 6.0 * curve
            steer = 0.28 * curve
        fuel = fuel_start - (fuel_start - fuel_end) * dist
        analyzer.record_frame(
            _make_frame(
                lap=lap_num,
                dist=dist,
                lap_time=lt,
                speed_kph=speed,
                steering_rad=steer,
                brake=brake,
                fuel_l=fuel,
                session_type=session_type,
            )
        )


def test_active_reset_does_not_create_clean_short_lap_or_pollute_profile(tmp_path: Path) -> None:
    store = SessionStore(base_dir=tmp_path / "sessions", mock_dir=tmp_path / "mock")
    analyzer = LapCornerAnalyzer(output_dir=tmp_path / "sessions", session_store=store, enabled=False)

    # 2 voltas limpas reais (~61s)
    _run_synthetic_lap(analyzer, lap_num=1, total_time=61.2, fuel_start=40.0, fuel_end=39.1)
    _run_synthetic_lap(analyzer, lap_num=2, total_time=60.8, fuel_start=39.1, fuel_end=38.2)

    # Volta 3 com Active Reset no meio (roda 0..25%, reseta para 0.02, depois cruza a linha em 24s)
    for i in range(30):
        dist = i / 120.0
        analyzer.record_frame(_make_frame(lap=3, dist=dist, lap_time=dist * 60.0, speed_kph=170.0, fuel_l=38.2))
    # Teleporte de volta para 0.01 (Active Reset) e pula para 0.95 -> cruza volta 4
    for i in range(45):
        dist = 0.01 + (i / 120.0)
        analyzer.record_frame(_make_frame(lap=3, dist=dist, lap_time=10.0 + i * 0.3, speed_kph=170.0, fuel_l=38.1))
    # Fecha volta 3 iniciando volta 4
    analyzer.record_frame(_make_frame(lap=4, dist=0.01, lap_time=0.5, speed_kph=180.0, fuel_l=38.0))

    assert len(analyzer.laps) >= 2
    clean_times = [l.lap_time_sec for l in analyzer.laps if l.clean and l.lap_time_sec]
    assert all(t >= 55.0 for t in clean_times), f"Volta curta de Active Reset vazou como limpa: {clean_times}"

    # Tambem valida filtro de outlier no SessionStore.update_profile_from_session
    fake_session = tmp_path / "sessions" / "bmw" / "lime" / "offline" / "test_telemetry.json"
    fake_session.parent.mkdir(parents=True, exist_ok=True)
    fake_session.write_text("{}", encoding="utf-8")
    p_path = store.update_profile_from_session(
        car_name="BMW M2 Racing (G87)",
        track_name="Lime Rock Park",
        environment="offline",
        session_type="Offline Testing",
        session_file=fake_session,
        laps=[
            {"lap": 1, "lap_time_sec": 61.5, "clean": True, "abs_ratio": 0.02, "fuel_used_l": 0.85},
            {"lap": 2, "lap_time_sec": 61.1, "clean": True, "abs_ratio": 0.02, "fuel_used_l": 0.84},
            {"lap": 17, "lap_time_sec": 24.495, "clean": True, "abs_ratio": 0.06, "fuel_used_l": None},
        ],
        corner_summary=[],
        incidents=2,
    )
    profile = json.loads(p_path.read_text(encoding="utf-8"))
    sess_entry = next(s for s in profile["sessions"] if s["file"].endswith("test_telemetry.json"))
    assert sess_entry["best_lap_sec"] == 61.1
    assert profile["buckets"]["offline"]["best_lap_sec"] > 55.0


def test_iracing_client_updates_session_type_on_session_num_change_and_counts_lap0_wraps() -> None:
    class _FakeIR:
        is_initialized = True
        is_connected = True

        def __init__(self) -> None:
            self.vars: dict[str, Any] = {
                "SessionNum": 1,
                "DriverInfo": {
                    "DriverCarIdx": 0,
                    "Drivers": [{"CarIdx": 0, "UserName": "Erick", "CarNumber": "44", "CarScreenName": "BMW M2"}],
                },
                "WeekendInfo": {"TrackDisplayName": "Lime Rock Park", "SubSessionID": 999, "Official": 1},
                "SessionInfo": {
                    "Sessions": [
                        {"SessionType": "Practice"},
                        {"SessionType": "Lone Qualify"},
                        {"SessionType": "Race"},
                    ]
                },
            }

        def get_session_info_update_by_key(self, _key: str) -> int:
            return 42  # DriverInfo NAO mudou entre Lone Qualify e Race

        def __getitem__(self, key: str) -> Any:
            return self.vars.get(key)

    client = IRacingClient()
    fake = _FakeIR()
    client._ir = fake
    client._connected = True

    client._refresh_session_yaml_if_needed()
    assert client._session_type == "Lone Qualify"

    # Servidor transita para Race (SessionNum 1 -> 2) sem mudar DriverInfo update_id
    fake.vars["SessionNum"] = 2
    client._refresh_session_yaml_if_needed()
    assert client._session_type == "Race"

    # Mesmo com Lap travado em 0, cruzar linha de chegada (0.95 -> 0.02) conta stint_laps e consumo
    client._update_lap_and_fuel_metrics(0, 44.0, None, False, False, lap_dist_pct=0.10)
    client._update_lap_and_fuel_metrics(0, 43.2, None, False, False, lap_dist_pct=0.95)
    client._update_lap_and_fuel_metrics(0, 43.1, None, False, False, lap_dist_pct=0.02)
    assert client._stint_laps == 1
    assert client._last_lap_fuel_used is not None and 0.8 <= client._last_lap_fuel_used <= 1.0


def test_lap_analyzer_handles_zero_lap_wraps(tmp_path: Path) -> None:
    store = SessionStore(base_dir=tmp_path / "sessions", mock_dir=tmp_path / "mock")
    analyzer = LapCornerAnalyzer(output_dir=tmp_path / "sessions", session_store=store, enabled=False)

    # 2 voltas completas onde SDK manteve current_lap=0
    _run_synthetic_lap(analyzer, lap_num=0, total_time=61.0, fuel_start=44.0, fuel_end=43.15, session_type="Lone Qualify")
    analyzer.record_frame(_make_frame(lap=0, dist=0.01, lap_time=0.5, speed_kph=190.0, fuel_l=43.15, session_type="Lone Qualify"))
    assert len(analyzer.laps) == 1
    assert analyzer.laps[0].lap == 1
    assert analyzer.laps[0].clean is True
    assert analyzer.laps[0].lap_time_sec is not None and analyzer.laps[0].lap_time_sec > 55.0


def test_tire_compound_dry_wet_and_box_this_lap_actions() -> None:
    mock = MockTelemetryClient()
    state = mock.read_state()
    pit = PitController(telemetry_client=mock, audio_player=None, announce_confirmations=False)
    router = CommandRouter()

    # Bug #3: pedir pneu de pista seca seleciona composto Dry (tc=0) + 4 pneus
    res_dry = router.try_handle_local("quero colocar o pneu de pista seca no box", state, pit)
    assert res_dry.handled is True
    assert any(h.action == "tc" and h.value == 0 for h in pit.history)
    assert any(h.action == "lf" for h in pit.history)

    # Pedir pneu de chuva seleciona composto Wet (tc=1) + 4 pneus
    pit._history.clear()
    res_wet = router.try_handle_local("coloca pneu de chuva no box", state, pit)
    assert res_wet.handled is True
    assert any(h.action == "tc" and h.value == 1 for h in pit.history)

    # Validacao Gemini tambem aceita set_tire_compound
    valid = router.validate_raw_actions([{"name": "set_tire_compound", "params": {"compound": "dry"}}])
    assert len(valid) == 1 and valid[0].name == "set_tire_compound" and valid[0].params["compound"] == "dry"

    # Bug #4: "box nessa volta" dispara macro de chat #1 e informa servico programado
    pit._history.clear()
    pit._last_chat_time = 0.0
    state_planned = mock.read_state()
    res_box = router.try_handle_local("box nessa volta", state_planned, pit)
    assert res_box.handled is True
    assert any(h.command_type == "chat_macro" and h.value == 1 for h in pit.history)
    assert "Box nesta volta confirmado" in res_box.reply
    assert "Programado:" in res_box.reply


def test_high_speed_steering_corners_detected_and_prompt_honesty(tmp_path: Path) -> None:
    store = SessionStore(base_dir=tmp_path / "sessions", mock_dir=tmp_path / "mock")
    analyzer = LapCornerAnalyzer(output_dir=tmp_path / "sessions", session_store=store, enabled=False)

    # A volta sintetica tem 2 curvas de frenagem + 1 curva de alta por esterco (dist ~0.78)
    _run_synthetic_lap(analyzer, lap_num=1, total_time=61.0)
    analyzer.record_frame(_make_frame(lap=2, dist=0.01, lap_time=0.5, speed_kph=190.0))

    assert len(analyzer.corners) >= 3, f"Curva de alta por esterco nao foi detectada: {analyzer.corners}"
    assert any(0.70 <= c.apex_pct <= 0.85 for c in analyzer.corners)
    assert 'NUNCA afirme que uma curva da pista "não existe"' in ENGINEER_SYSTEM_PROMPT
