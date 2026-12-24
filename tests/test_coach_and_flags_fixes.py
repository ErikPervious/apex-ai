from __future__ import annotations

import math
from pathlib import Path
import time

from src.audio.alerts import AlertPriority
from src.audio.player import AudioPlayer
from src.rules.engine import RulesConfig, RulesEngine
from src.telemetry.lap_analyzer import CornerPass, LapCornerAnalyzer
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


def _make_lap_frame(lap: int, dist: float, lt: float, speed: float, steer: float = 0.0, brake: float = 0.0) -> RaceState:
    return RaceState(
        connected=True,
        is_on_track=True,
        track_name="Oschersleben",
        car_name="Formula Vee",
        session_type="Race",
        session_environment="online_official",
        speed_kph=speed,
        gear=3,
        fuel=FuelState(level_l=10.0 - dist * 0.4),
        timing=TimingState(current_lap=lap, laps_completed=max(0, lap - 1), lap_dist_pct=dist, current_lap_time_sec=lt),
        incidents=IncidentState(track_surface=TrackSurface.ON_TRACK),
        pit=PitState(on_pit_road=False, in_pit_stall=False),
        inputs=DriverInputState(throttle=0.8 if brake == 0 else 0.0, brake=brake, steering_rad=steer),
    )


def test_corner_detection_invariant_and_short_exit(tmp_path: Path) -> None:
    store = SessionStore(base_dir=tmp_path / "sessions", mock_dir=tmp_path / "mock")
    analyzer = LapCornerAnalyzer(output_dir=tmp_path / "sessions", session_store=store, enabled=True)

    # Duas curvas proximas (como C5/C6 em Oschersleben) para exercitar o clamp
    steps = 200
    for i in range(steps):
        dist = i / steps
        lt = dist * 109.0
        speed = 150.0
        steer = 0.0
        brake = 0.0
        if 0.72 <= dist <= 0.80:
            drop = math.sin(((dist - 0.72) / 0.08) * math.pi)
            speed = 150.0 - 55.0 * drop
            steer = 0.35 * drop
            brake = 0.7 if dist < 0.75 else 0.0
        elif 0.81 <= dist <= 0.88:
            drop = math.sin(((dist - 0.81) / 0.07) * math.pi)
            speed = 140.0 - 50.0 * drop
            steer = -0.35 * drop
            brake = 0.6 if dist < 0.84 else 0.0
        analyzer.record_frame(_make_lap_frame(1, dist, lt, speed, steer, brake))
    analyzer.record_frame(_make_lap_frame(2, 0.005, 0.2, 148.0))

    assert len(analyzer.corners) >= 2
    for c in analyzer.corners:
        assert c.entry_start_pct < c.apex_pct < c.exit_end_pct, f"Invariante violada: {c}"
        assert (c.exit_end_pct - c.apex_pct) <= 0.036, f"Janela de saida longa demais: {c}"


def test_live_coach_natural_phrase_and_outlier_baseline_filter(tmp_path: Path) -> None:
    store = SessionStore(base_dir=tmp_path / "sessions", mock_dir=tmp_path / "mock")
    analyzer = LapCornerAnalyzer(
        output_dir=tmp_path / "sessions",
        session_store=store,
        enabled=True,
        min_callout_interval_sec=0.0,
    )

    p_fast1 = CornerPass(1, 1, 5.0, 150.0, 10.0, 0.7, 0.0, 14.0, 90.0, 3, 15.0, 120.0, True)
    p_fast2 = CornerPass(1, 2, 5.1, 150.0, 10.0, 0.7, 0.0, 14.0, 89.0, 3, 15.0, 119.0, True)
    p_outlier = CornerPass(1, 3, 9.5, 110.0, 10.0, 0.9, 0.2, 14.0, 38.0, 2, 16.0, 90.0, True)

    analyzer._record_corner_history(1, p_fast1)
    # Ja na 2a passagem, outlier (> 1.35 * 5.0 = 6.75) nao pode entrar na baseline!
    analyzer._record_corner_history(1, p_outlier)
    assert len(analyzer._history_by_corner[1]) == 1
    analyzer._record_corner_history(1, p_fast2)
    assert len(analyzer._history_by_corner[1]) == 2

    # Passagem com ganho real -> frase sem numero confuso de curva ("Curva 1")
    p_gain = CornerPass(1, 4, 4.5, 150.0, 10.0, 0.6, 0.0, 14.0, 96.0, 3, 14.5, 127.0, True)
    callout = analyzer._evaluate_live_callout(p_gain, _make_lap_frame(4, 0.17, 18.0, 127.0))
    assert callout is not None
    assert "nessa curva" in callout.message.lower()
    assert "curva 1" not in callout.message.lower()


def test_audio_player_drops_expired_coach_items(tmp_path: Path) -> None:
    played: list[str] = []
    player = AudioPlayer(
        cache_dir=tmp_path,
        dry_run=True,
        on_play_callback=lambda key, _txt: played.append(key),
    )
    # Item com max_age_sec=0.05 enfileirado antes do worker iniciar -> expira e deve ser descartado!
    enqueued = player.enqueue_tts(
        "Dica atrasada",
        key="coach_expired",
        priority=AlertPriority.LOW,
        category="coach",
        max_age_sec=0.05,
    )
    assert enqueued is True
    time.sleep(0.12)
    player.start()
    try:
        player.enqueue_tts("Dica fresca", key="coach_fresh", priority=AlertPriority.LOW, category="coach", max_age_sec=5.0)
        assert player.wait_until_idle(timeout=3.0)
    finally:
        player.stop()

    assert "coach_expired" not in played
    assert "coach_fresh" in played


def test_rules_engine_suppresses_blue_flag_on_race_lap0_and_lap1() -> None:
    engine = RulesEngine(config=RulesConfig(enabled_rules={"blue_flag": True}))
    s_init = RaceState(connected=True, is_on_track=True, session_type="Race", speed_kph=120.0, active_flags=[])
    s_init.timing.laps_completed = 0
    assert engine.evaluate(s_init) == []

    # Volta 0/1 da corrida (laps_completed=0) -> NAO dispara blue_flag
    s_lap0 = RaceState(connected=True, is_on_track=True, session_type="Race", speed_kph=140.0, active_flags=["blue"])
    s_lap0.timing.laps_completed = 0
    assert engine.evaluate(s_lap0) == []

    # Mesmo se a bandeira azul continuar ativa sem limpar entre volta 0 e volta >= 2, dispara ao liberar o gate
    s_lap2 = RaceState(connected=True, is_on_track=True, session_type="Race", speed_kph=140.0, active_flags=["blue"])
    s_lap2.timing.laps_completed = 1
    events = engine.evaluate(s_lap2)
    assert any(e.alert_id == "blue_flag" for e in events)
