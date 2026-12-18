from __future__ import annotations

import json
from pathlib import Path
import time

from src.ai.strategist import RaceStrategist
from src.audio.tts_client import EdgeTTSClient
from src.main import RaceEngineerApp
from src.telemetry.monitor import load_settings


def test_strategist_thinking_config_per_model() -> None:
    s3 = RaceStrategist(api_key="dummy", model="gemini-3.5-flash-lite")
    tc3 = s3._build_thinking_config()
    assert tc3 is not None
    assert str(tc3.thinking_level).lower().endswith("minimal")

    s25 = RaceStrategist(api_key="dummy", model="gemini-2.5-flash")
    tc25 = s25._build_thinking_config()
    assert tc25 is not None
    assert tc25.thinking_budget == 0


def test_edge_tts_client_uses_lru_cache_for_repeated_phrases() -> None:
    tts = EdgeTTSClient(voice_name="pt-BR-AntonioNeural", rate="+40%", cache_max_entries=4)
    calls = {"n": 0}

    async def _fake_fetch(text: str) -> bytes:
        calls["n"] += 1
        return f"mp3:{text}".encode("utf-8")

    tts._fetch_mp3 = _fake_fetch  # type: ignore[method-assign]
    tts._decode_mp3_to_pcm = lambda b: b + b":pcm"  # type: ignore[method-assign]

    p1 = tts.synthesize_pcm("Confirmado: todos os overlays ocultados.")
    p2 = tts.synthesize_pcm("Confirmado: todos os overlays ocultados.")
    p3 = tts.synthesize_pcm("Box nesta volta confirmado.")

    assert p1 == p2
    assert p1 != p3
    assert calls["n"] == 2


def test_qa_audit_logs_complete_e2e_latency_breakdown(tmp_path: Path) -> None:
    settings = load_settings(Path("config/settings.yaml"))
    settings["obs"] = {"enabled": False, "port": 14760}
    tmp_cfg = tmp_path / "settings.yaml"
    app = RaceEngineerApp(
        settings=settings,
        config_path=tmp_cfg,
        mode="mock",
        dry_run_audio=True,
        enable_voice=False,
    )
    app.lap_analyzer.store.mock_dir = tmp_path / "mock_sessions"
    app.session_store.mock_dir = tmp_path / "mock_sessions"
    app._fallback_radio_log = tmp_path / "fallback_radio.jsonl"

    app.start(enable_hotkeys=False)
    try:
        # Aguarda telemetry loop popular latest_state
        for _ in range(30):
            if app.latest_state.connected:
                break
            time.sleep(0.05)

        fake_speech_end = time.monotonic() - 1.15
        app.handle_command(
            "desliga todos os overlays",
            turn_metrics={
                "input_mode": "wake_word",
                "speech_end_ts": fake_speech_end,
                "vad_wait_ms": 560,
                "stt_ms": 590,
            },
        )
        assert app.audio.wait_until_idle(timeout=5.0)
        time.sleep(0.1)

        radio_files = list(tmp_path.rglob("*_radio.jsonl"))
        assert radio_files, "Nenhum arquivo *_radio.jsonl foi gravado"
        audits = []
        for rf in radio_files:
            for line in rf.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                rec = json.loads(line)
                if rec.get("kind") == "qa_audit":
                    audits.append(rec)

        assert len(audits) == 1
        rec = audits[0]
        assert rec["input_mode"] == "wake_word"
        assert rec["vad_wait_ms"] == 560
        assert rec["stt_ms"] == 590
        assert isinstance(rec["ai_ms"], int) and rec["ai_ms"] >= 0
        assert rec["tts_ms"] == 0  # dry_run_audio=True
        assert isinstance(rec["total_e2e_ms"], int) and rec["total_e2e_ms"] >= 1100
    finally:
        app.stop()
