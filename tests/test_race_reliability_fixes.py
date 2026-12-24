from __future__ import annotations

import asyncio
import math
from pathlib import Path
from typing import Any

import edge_tts

from src.actions.command_router import CommandRouter
from src.ai.strategist import ENGINEER_SYSTEM_PROMPT
from src.audio.tts_client import EdgeTTSClient
from src.audio.voice_listener import WakeWordVoiceListener
from src.rules.engine import RulesConfig, RulesEngine
from src.telemetry.iracing_client import IRacingClient
from src.telemetry.lap_analyzer import LapCornerAnalyzer
from src.telemetry.session_store import SessionStore
from src.telemetry.state import (
    DriverInputState,
    FuelState,
    IncidentState,
    PitState,
    RaceState,
    RivalInfo,
    TimingState,
    TrackSurface,
)


def test_wake_word_phonetic_aliases_and_pause_callback() -> None:
    paused = {"flag": False}
    listener = WakeWordVoiceListener(
        wake_words=["apex", "engenheiro"],
        should_pause_wake=lambda: paused["flag"],
    )

    for phrase, expected_cmd in (
        ("apecs como ta o pneu", "como ta o pneu"),
        ("ápice ativa o overlay de grid", "ativa o overlay de grid"),
        ("alex quanto falta de combustivel", "quanto falta de combustivel"),
        ("atx qual minha posição", "qual minha posicao"),
        ("engenheira como ta o carro", "como ta o carro"),
        ("apex", ""),
    ):
        found, after = listener._extract_after_wake_word(phrase)
        assert found is True, f"Nao reconheceu wake word em: {phrase!r}"
        assert after == expected_cmd

    found_none, after_none = listener._extract_after_wake_word("oi tudo bem na pista agora")
    assert found_none is False
    assert after_none == ""
    assert listener.should_pause_wake is not None
    assert listener.should_pause_wake() is False
    paused["flag"] = True
    assert listener.should_pause_wake() is True


def test_command_router_overlay_stt_variants_and_box_intent() -> None:
    # 1) "liga o overlay de GR" (STT cortou "grid") deve ativar SOMENTE standings, nunca "all"
    acts_gr = CommandRouter.parse_local_actions("liga o overlay de GR")
    assert len(acts_gr) == 1
    assert acts_gr[0].name == "set_overlay"
    assert acts_gr[0].params == {"target": "standings", "enabled": True}

    # 2) "overland" e "ubers" (erros comuns do STT pt-BR para "overlay(s)")
    acts_overland = CommandRouter.parse_local_actions("ativar overland grid")
    assert len(acts_overland) == 1
    assert acts_overland[0].name == "set_overlay"
    assert acts_overland[0].params == {"target": "standings", "enabled": True}

    acts_ubers = CommandRouter.parse_local_actions("desliga todos os ubers")
    assert len(acts_ubers) == 1
    assert acts_ubers[0].name == "set_overlay"
    assert acts_ubers[0].params == {"target": "all", "enabled": False}

    # 3) "overlay de combustivel" agora mapeia para mini_fuel; alvo desconhecido ("overlay de xyz") NUNCA liga "all"
    acts_fuel = CommandRouter.parse_local_actions("liga o overlay de combustivel")
    assert len(acts_fuel) == 1 and acts_fuel[0].params == {"target": "mini_fuel", "enabled": True}
    assert CommandRouter.parse_local_actions("liga o overlay de xyz") == []

    # 4) Pedido coletivo/plural explicito continua funcionando
    acts_all = CommandRouter.parse_local_actions("desliga os overlays")
    assert len(acts_all) == 1
    assert acts_all[0].params == {"target": "all", "enabled": False}

    # 5) "eu quero entrar no box e fazer reparo rapido" deve acionar fast_repair E macro #1 de entrada no box
    acts_box = CommandRouter.parse_local_actions("eu quero entrar no box e fazer reparo rapido")
    names = [a.name for a in acts_box]
    assert "fast_repair" in names
    assert "send_chat_macro" in names
    chat_act = next(a for a in acts_box if a.name == "send_chat_macro")
    assert chat_act.params == {"macro_index": 1}


def test_rules_engine_no_false_alerts_in_garage_grid_or_practice() -> None:
    cfg = RulesConfig(
        enabled_rules={
            "rival_ahead_pit": True,
            "rival_behind_pit": True,
            "blue_flag": True,
            "yellow_flag": True,
            "rejoin_voice": True,
        }
    )
    engine = RulesEngine(config=cfg)

    rival_p2_track = RivalInfo(car_idx=2, driver_name="Rival P2", car_number="2", position=2, lap_dist_pct=0.5, on_pit_road=False)
    rival_p2_pit = RivalInfo(car_idx=2, driver_name="Rival P2", car_number="2", position=2, lap_dist_pct=0.5, on_pit_road=True)
    rival_p1_already_pit = RivalInfo(car_idx=1, driver_name="Rival P1", car_number="1", position=1, lap_dist_pct=0.1, on_pit_road=True)

    # Inicializacao na garagem (is_on_track=False)
    s0 = RaceState(
        connected=True,
        is_on_track=False,
        session_type="Race",
        speed_kph=0.0,
        rival_ahead=rival_p2_track,
        rivals=[rival_p1_already_pit, rival_p2_track],
    )
    assert engine.evaluate(s0) == []

    # 1) Na garagem/tela de setup: rival entra nos boxes + blue/yellow flag -> ZERO alertas
    s_garage = RaceState(
        connected=True,
        is_on_track=False,
        session_type="Race",
        speed_kph=0.0,
        active_flags=["blue", "yellow"],
        rival_ahead=rival_p2_pit,
        rivals=[rival_p1_already_pit, rival_p2_pit],
    )
    assert engine.evaluate(s_garage) == []

    # 2) Parado no grid de largada (is_on_track=True, speed=0): blue/yellow flag + rival nos boxes -> ZERO alertas
    s_grid_pre = RaceState(
        connected=True,
        is_on_track=True,
        session_type="Race",
        speed_kph=0.0,
        active_flags=[],
        rival_ahead=rival_p2_track,
        rivals=[rival_p1_already_pit, rival_p2_track],
    )
    assert engine.evaluate(s_grid_pre) == []
    s_grid = RaceState(
        connected=True,
        is_on_track=True,
        session_type="Race",
        speed_kph=0.0,
        active_flags=["blue", "yellow"],
        rival_ahead=rival_p2_pit,
        rivals=[rival_p1_already_pit, rival_p2_pit],
    )
    assert engine.evaluate(s_grid) == []

    # 3) Em Practice pilotando a 160 km/h: rival nos boxes NAO dispara rival_ahead_pit
    s_prac_pre = RaceState(
        connected=True,
        is_on_track=True,
        session_type="Practice",
        speed_kph=160.0,
        rival_ahead=rival_p2_track,
        rivals=[rival_p1_already_pit, rival_p2_track],
    )
    engine.evaluate(s_prac_pre)
    s_prac_pit = RaceState(
        connected=True,
        is_on_track=True,
        session_type="Practice",
        speed_kph=160.0,
        rival_ahead=rival_p2_pit,
        rivals=[rival_p1_already_pit, rival_p2_pit],
    )
    assert [e.alert_id for e in engine.evaluate(s_prac_pit)] == []

    # 4) Em Race pilotando a 160 km/h:
    # 4a) Se rival_ahead passa a ser um carro que JA estava nos boxes (ex: ultrapassamos P2 e P1 ja estava rebocado), NAO dispara
    s_race_base = RaceState(
        connected=True,
        is_on_track=True,
        session_type="Race",
        speed_kph=160.0,
        active_flags=[],
        rival_ahead=rival_p2_track,
        rivals=[rival_p1_already_pit, rival_p2_track],
    )
    engine.evaluate(s_race_base)
    s_race_already = RaceState(
        connected=True,
        is_on_track=True,
        session_type="Race",
        speed_kph=160.0,
        active_flags=[],
        rival_ahead=rival_p1_already_pit,
        rivals=[rival_p1_already_pit, rival_p2_track],
    )
    assert [e.alert_id for e in engine.evaluate(s_race_already)] == []

    # 4b) Quando o rival a frente efetivamente entra nos boxes durante a corrida -> dispara rival_ahead_pit!
    s_race_enters = RaceState(
        connected=True,
        is_on_track=True,
        session_type="Race",
        speed_kph=160.0,
        active_flags=["blue"],
        timing=TimingState(current_lap=3, laps_completed=2),
        rival_ahead=rival_p2_pit,
        rivals=[rival_p1_already_pit, rival_p2_pit],
    )
    fired = [e.alert_id for e in engine.evaluate(s_race_enters)]
    assert "rival_ahead_pit" in fired
    assert "blue_flag" in fired


def test_iracing_client_total_cars_counts_unplaced_drivers_in_practice() -> None:
    class _FakeIR:
        is_initialized = True
        is_connected = True

        def __init__(self) -> None:
            self.vars: dict[str, Any] = {
                "SessionNum": 0,
                "DriverInfo": {
                    "DriverCarIdx": 1,
                    "Drivers": [
                        {"CarIdx": 0, "UserName": "Pace Car", "CarNumber": "0", "CarIsPaceCar": 1, "IsSpectator": 0},
                        {"CarIdx": 1, "UserName": "Erick", "CarNumber": "44", "CarIsPaceCar": 0, "IsSpectator": 0, "IRating": 1500},
                        {"CarIdx": 2, "UserName": "Piloto B", "CarNumber": "12", "CarIsPaceCar": 0, "IsSpectator": 0, "IRating": 1600},
                        {"CarIdx": 3, "UserName": "Piloto C", "CarNumber": "23", "CarIsPaceCar": 0, "IsSpectator": 0, "IRating": 1700},
                        {"CarIdx": 4, "UserName": "Espectador", "CarNumber": "99", "CarIsPaceCar": 0, "IsSpectator": 1},
                    ],
                },
                "WeekendInfo": {"TrackDisplayName": "Oulton Park", "SubSessionID": 123, "Official": 1},
                "SessionInfo": {"Sessions": [{"SessionType": "Practice"}]},
                # Em Practice antes de voltas cronometradas, CarIdxPosition == 0 para todos!
                "CarIdxPosition": [0, 0, 0, 0, 0],
                "CarIdxClassPosition": [0, 0, 0, 0, 0],
                "CarIdxLapDistPct": [-1.0, 0.25, 0.60, -1.0, -1.0],
                "CarIdxLap": [0, 1, 1, 0, 0],
                "CarIdxLapCompleted": [0, 0, 0, 0, 0],
                "CarIdxOnPitRoad": [False, False, False, True, False],
                "CarIdxTrackSurface": [-1, 3, 3, 1, -1],
                "CarIdxLastLapTime": [-1.0] * 5,
                "CarIdxBestLapTime": [-1.0] * 5,
                "CarIdxF2Time": [0.0] * 5,
                "CarIdxTireCompound": [0] * 5,
                "CarIdxSessionFlags": [0] * 5,
                "PlayerCarIdx": 1,
                "PlayerCarPosition": 0,
                "Lap": 1,
                "LapDistPct": 0.25,
                "IsOnTrack": True,
                "FuelLevel": 20.0,
                "FuelLevelPct": 0.8,
                "Speed": 35.0,
                "PlayerTrackSurface": 3,
            }

        def get_session_info_update_by_key(self, _key: str) -> int:
            return 1

        def freeze_var_buffer_latest(self) -> None:
            return None

        def unfreeze_var_buffer_latest(self) -> None:
            return None

        def __getitem__(self, key: str) -> Any:
            return self.vars.get(key)

    client = IRacingClient()
    client._ir = _FakeIR()
    client._connected = True
    state = client.read_state()
    assert state.connected is True
    assert state.session_type == "Practice"
    # 3 pilotos inscritos (exclui Pace Car e Espectador), mesmo com CarIdxPosition == 0
    assert state.total_cars == 3


def test_lap_analyzer_finish_line_lap_time_reset_before_lap_increment(tmp_path: Path) -> None:
    store = SessionStore(base_dir=tmp_path / "sessions", mock_dir=tmp_path / "mock")
    analyzer = LapCornerAnalyzer(output_dir=tmp_path / "sessions", session_store=store, enabled=False)

    def _frame(lap: int, dist: float, lt: float, speed: float, steer: float = 0.0, brake: float = 0.0) -> RaceState:
        return RaceState(
            connected=True,
            is_on_track=True,
            track_name="Road Atlanta",
            car_name="Ray FF1600",
            session_type="Race",
            session_environment="online_official",
            speed_kph=speed,
            gear=4,
            fuel=FuelState(level_l=18.0 - dist * 0.8),
            timing=TimingState(current_lap=lap, lap_dist_pct=dist, current_lap_time_sec=lt),
            incidents=IncidentState(track_surface=TrackSurface.ON_TRACK),
            pit=PitState(on_pit_road=False, in_pit_stall=False),
            inputs=DriverInputState(throttle=0.8 if brake == 0 else 0.0, brake=brake, steering_rad=steer),
        )

    steps = 120
    total_time = 88.0
    for i in range(steps):
        dist = i / steps
        lt = dist * total_time
        speed = 185.0
        steer = 0.0
        brake = 0.0
        if 0.15 <= dist <= 0.27:
            drop = math.sin(((dist - 0.15) / 0.12) * math.pi)
            speed = 185.0 - 80.0 * drop
            steer = 0.42 * drop
            brake = 0.75 if dist < 0.20 else 0.0
        elif 0.50 <= dist <= 0.62:
            drop = math.sin(((dist - 0.50) / 0.12) * math.pi)
            speed = 190.0 - 85.0 * drop
            steer = -0.40 * drop
            brake = 0.70 if dist < 0.55 else 0.0
        analyzer.record_frame(_frame(lap=1, dist=dist, lt=lt, speed=speed, steer=steer, brake=brake))

    # Simulacao exata do bug de Road Atlanta:
    # 1 tick antes de Lap virar 2, iRacing ja zera LapCurrentLapTime para 0.02s com dist=0.996 e lap=1!
    analyzer.record_frame(_frame(lap=1, dist=0.996, lt=0.02, speed=188.0))
    # Tick seguinte: Lap vira 2 na linha de chegada
    analyzer.record_frame(_frame(lap=2, dist=0.004, lt=0.10, speed=190.0))

    assert len(analyzer.laps) == 1, "Volta valida foi descartada no cruzamento da linha de chegada!"
    assert analyzer.laps[0].clean is True
    assert analyzer.laps[0].lap_time_sec is not None and analyzer.laps[0].lap_time_sec > 80.0
    assert len(analyzer.corners) >= 2, f"Curvas nao foram mapeadas: {analyzer.corners}"

    # Agora valida que Active Reset REAL no meio da pista (dist=0.45) AINDA e detectado
    for i in range(1, 55):
        d = i / 120.0
        analyzer.record_frame(_frame(lap=2, dist=d, lt=d * 88.0, speed=175.0))
    analyzer.record_frame(_frame(lap=2, dist=0.46, lt=10.0, speed=175.0))
    assert analyzer._current_lap_had_reset is True


def test_ai_snapshot_exposes_is_on_track_and_sof_prompt_glossary() -> None:
    st_garage = RaceState(connected=True, is_on_track=False, sof=1450)
    st_track = RaceState(connected=True, is_on_track=True, sof=1450)
    assert st_garage.to_ai_snapshot()["session"]["is_on_track"] is False
    assert st_track.to_ai_snapshot()["session"]["is_on_track"] is True
    assert "Strength of Field" in ENGINEER_SYSTEM_PROMPT
    assert "soft estimado" in ENGINEER_SYSTEM_PROMPT
    assert "session.is_on_track" in ENGINEER_SYSTEM_PROMPT


def test_edge_tts_uses_force_close_connector_and_bounded_timeouts(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    class _FakeCommunicate:
        def __init__(self, text: str, **kwargs: Any) -> None:
            captured["text"] = text
            captured.update(kwargs)

        async def stream(self):
            yield {"type": "audio", "data": b"fake_mp3"}

    monkeypatch.setattr(edge_tts, "Communicate", _FakeCommunicate)
    client = EdgeTTSClient(voice_name="pt-BR-AntonioNeural", rate="+40%")
    out = asyncio.run(client._fetch_mp3("Teste de latencia"))
    assert out == b"fake_mp3"
    assert captured["connect_timeout"] <= 10
    assert captured["receive_timeout"] <= 20
    assert captured["connector"] is not None
    assert captured["connector"].force_close is True
