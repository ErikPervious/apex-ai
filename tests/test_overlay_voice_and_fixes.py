from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.actions.command_router import CommandRouter
from src.ai.strategist import RaceStrategist
from src.main import RaceEngineerApp
from src.rules.engine import RulesConfig, RulesEngine
from src.telemetry.lap_analyzer import LapCornerAnalyzer
from src.telemetry.monitor import load_settings
from src.telemetry.session_store import SessionStore
from src.telemetry.state import RaceState, RivalInfo
from src.ui.desktop.window import PitWallWindow


def test_voice_commands_control_overlays_end_to_end(tmp_path: Path) -> None:
    qapp = QApplication.instance() or QApplication([])
    cfg = load_settings(Path("config/settings.yaml"))
    cfg["overlays"]["locked"] = True
    cfg["overlays"]["standings"]["enabled"] = True
    cfg["overlays"]["relative"]["enabled"] = True
    cfg["overlays"]["inputs"]["enabled"] = False
    cfg["overlays"]["spotter_rejoin"]["enabled"] = False

    app = RaceEngineerApp(
        cfg,
        config_path=tmp_path / "settings.yaml",
        mode="mock",
        dry_run_audio=True,
        enable_voice=False,
    )
    with app._state_lock:
        app._latest_state = RaceState(source="mock", connected=True, is_on_track=True)

    win = PitWallWindow(app)
    qapp.processEvents()
    assert win.overlays.windows["standings"].isVisible()
    assert not win.overlays.windows["inputs"].isVisible()

    # Oculta o overlay de grid por voz (0 ms local, sem gastar Gemini!)
    resp1 = app.strategist.ask("oculta o overlay de grid", app.latest_state, speak=False)
    qapp.processEvents()
    assert resp1.source == "local_command"
    assert "overlay de grid ocultado" in resp1.executed_actions
    assert not win.overlays.windows["standings"].isVisible()
    assert win.overlays.windows["relative"].isVisible()

    # Ativa inputs e destrava overlays por voz
    resp2 = app.strategist.ask("ativa o overlay de pedais", app.latest_state, speak=False)
    resp3 = app.strategist.ask("destrava os overlays", app.latest_state, speak=False)
    qapp.processEvents()
    assert resp2.source == "local_command"
    assert resp3.source == "local_command"
    assert win.overlays.windows["inputs"].isVisible()
    assert not win.overlays.get_config()["locked"]

    # Esconde todos os overlays e trava novamente
    app.strategist.ask("trava os overlays", app.latest_state, speak=False)
    resp4 = app.strategist.ask("esconde todos os overlays", app.latest_state, speak=False)
    qapp.processEvents()
    assert "todos os overlays ocultados" in resp4.executed_actions
    assert not any(w.isVisible() for w in win.overlays.windows.values())

    win.close()
    app.stop()


def test_gemini_raw_overlay_actions_validation() -> None:
    router = CommandRouter()
    valid = router.validate_raw_actions(
        [
            {"name": "set_overlay", "params": {"target": "standings", "enabled": False}},
            {"name": "set_overlay", "params": {"target": "invalido_xyz", "enabled": True}},
            {"name": "set_overlays_locked", "params": {"locked": False}},
        ]
    )
    assert len(valid) == 2
    assert valid[0].name == "set_overlay" and valid[0].params == {"target": "standings", "enabled": False}
    assert valid[1].name == "set_overlays_locked" and valid[1].params == {"locked": False}


def test_lap_analyzer_separates_car_and_session_type_changes(tmp_path: Path) -> None:
    store = SessionStore(base_dir=tmp_path / "sessions", mock_dir=tmp_path / "mock")
    analyzer = LapCornerAnalyzer(output_dir=tmp_path / "sessions", session_store=store)

    st_mx5 = RaceState(
        source="iracing",
        connected=True,
        car_name="Mazda MX-5 Cup",
        track_name="Lime Rock Park",
        session_type="Practice",
        session_environment="online_official",
    )
    f1, r1 = analyzer.ensure_session_files(st_mx5)
    assert "mazda_mx_5_cup" in str(f1)

    # Troca de carro na mesma pista deve gerar novo arquivo separado na pasta da BMW!
    st_bmw = RaceState(
        source="iracing",
        connected=True,
        car_name="BMW M2 Racing (G87)",
        track_name="Lime Rock Park",
        session_type="Practice",
        session_environment="online_official",
    )
    f2, r2 = analyzer.ensure_session_files(st_bmw)
    assert "bmw_m2_racing_g87" in str(f2)
    assert f2 != f1 and r2 != r1

    # Troca de Practice -> Race tambem gera novo arquivo separado!
    st_bmw_race = RaceState(
        source="iracing",
        connected=True,
        car_name="BMW M2 Racing (G87)",
        track_name="Lime Rock Park",
        session_type="Race",
        session_environment="online_official",
    )
    f3, _ = analyzer.ensure_session_files(st_bmw_race)
    assert "_race_" in f3.name
    assert f3 != f2


def test_rejoin_voice_filters_high_speed_kerb_and_checkered_flag() -> None:
    eng = RulesEngine(config=RulesConfig(enabled_rules={"rejoin_voice": True}))
    base = RaceState(source="iracing", connected=True, is_on_track=True, speed_kph=140.0)
    eng.evaluate(base)

    # Off-track rapido a 140 km/h (< 0.7s) NAO deve disparar voz imediatamente
    fast_off = RaceState(
        source="iracing",
        connected=True,
        is_on_track=True,
        speed_kph=140.0,
        rejoin_active=True,
        rejoin_status="hold",
        rejoin_gap_sec=1.5,
    )
    assert eng.evaluate(fast_off) == []

    # Apos bandeira quadriculada NAO deve disparar voz mesmo parado
    after_finish = RaceState(
        source="iracing",
        connected=True,
        is_on_track=True,
        speed_kph=20.0,
        active_flags=["checkered"],
        rejoin_active=True,
        rejoin_status="hold",
        rejoin_gap_sec=1.0,
    )
    assert eng.evaluate(after_finish) == []

    # Parado / lento (< 65 km/h) durante corrida normal DISPARA imediatamente
    slow_hold = RaceState(
        source="iracing",
        connected=True,
        is_on_track=True,
        speed_kph=25.0,
        rejoin_active=True,
        rejoin_status="hold",
        rejoin_gap_sec=1.2,
    )
    evs = eng.evaluate(slow_hold)
    assert any(e.alert_id == "rejoin_hold" for e in evs)


def test_ai_snapshot_formatting_and_sof_fallback() -> None:
    st = RaceState(
        source="iracing",
        connected=True,
        player_position=8,
        sof=1850,
        standings=[
            RivalInfo(car_idx=0, driver_name="Lider", car_number="1", position=1, lap_dist_pct=0.5, on_pit_road=False, last_lap_time_sec=61.86),
            RivalInfo(car_idx=5, driver_name="Rival P6", car_number="6", position=6, lap_dist_pct=0.45, on_pit_road=False, last_lap_time_sec=62.50, gap_to_player_sec=-2.1),
            RivalInfo(car_idx=7, driver_name="Player", car_number="44", position=8, lap_dist_pct=0.40, on_pit_road=False, is_player=True),
        ],
    )
    snap = st.to_ai_snapshot()
    assert snap["leader"]["last_lap"] == "1:01.860"
    assert any(c["pos"] == 6 for c in snap["ahead_pack"])

    strat = RaceStrategist(api_key="")
    ctx = strat.build_context(st)
    assert "voltas_ja_rodadas_no_stint" in ctx["tire_stint_estimate"]

    ans_sof = strat._local_fallback("o que significa soft", st)
    assert "Strength of Field" in ans_sof and "1850" in ans_sof


def test_strategist_conversation_memory_window_and_followup() -> None:
    st = RaceState(source="iracing", connected=True, player_position=4)
    st.timing.current_lap = 8
    st.pit.stint_laps = 8
    st.fuel.level_l = 18.0
    st.fuel.laps_remaining = 6.2

    strat = RaceStrategist(api_key="", max_history_turns=3, history_ttl_sec=300.0)
    # 1) Pergunta inicial sobre pneus
    r1 = strat.ask("como esta o desgaste dos pneus?", st, speak=False)
    assert "desgaste" in r1.text.lower() or "stint" in r1.text.lower()

    # 2) Prompt enviado ao Gemini deve conter o historico recente do radio
    prompt = strat._build_gemini_prompt("e eles aguentam ate o fim?", "{}")
    assert "HISTÓRICO RECENTE DO RÁDIO" in prompt
    assert "como esta o desgaste dos pneus?" in prompt

    # 3) Pergunta curta de continuacao mesmo no fallback local aproveita o assunto anterior (pneus)
    r2 = strat.ask("e isso ainda aguenta?", st, speak=False)
    assert "stint" in r2.text.lower() or "desgaste" in r2.text.lower()

    # 4) Janela deslizante limita a max_history_turns=3
    strat.ask("como esta o combustivel?", st, speak=False)
    strat.ask("qual o clima?", st, speak=False)
    hist = strat.get_recent_history()
    assert len(hist) == 3
    assert hist[-1]["pilot"] == "qual o clima?"

    # 5) Limpeza ao trocar de sessao zera o historico
    strat.clear_history()
    assert strat.get_recent_history() == []
    assert "HISTÓRICO RECENTE DO RÁDIO" not in strat._build_gemini_prompt("teste", "{}")
