from __future__ import annotations

from pathlib import Path
import threading
from urllib.parse import parse_qs, urlparse

from src.diagnostics.crash_reporter import (
    GITHUB_NEW_ISSUE_URL,
    GlobalCrashManager,
    build_crash_report,
    sanitize_text,
)
from src.main import RaceEngineerApp
from src.telemetry.monitor import load_settings


def test_sanitize_masks_username_and_api_keys() -> None:
    raw = (
        'File "C:\\Users\\erick\\Projects\\apex\\main.py", line 10\n'
        "GEMINI_API_KEY=AIzaSyDummySecretKey1234567890abcdefg\n"
        "token AIzaSyAnotherFakeKey9876543210xyz12345"
    )
    clean = sanitize_text(raw)
    assert "erick" not in clean
    assert "C:\\Users\\<USER>\\" in clean
    assert "AIzaSy" not in clean
    assert "[REDACTED" in clean


def test_build_crash_report_creates_prefilled_github_issue_url_and_log(tmp_path: Path) -> None:
    try:
        raise ValueError("Falha simulada com caminho C:\\Users\\piloto\\teste.py")
    except ValueError as exc:
        report = build_crash_report(
            type(exc),
            exc,
            exc.__traceback__,
            context="TelemetryLoop",
            mode="iracing",
            log_dir=tmp_path,
        )

    assert report.exc_type == "ValueError"
    assert "piloto" not in report.exc_message
    assert "piloto" not in report.issue_url
    assert report.issue_url.startswith(GITHUB_NEW_ISSUE_URL + "?")

    parsed = urlparse(report.issue_url)
    qs = parse_qs(parsed.query)
    assert qs["labels"] == ["bug"]
    assert "[Bug] ValueError:" in qs["title"][0]
    assert "TelemetryLoop" in qs["body"][0]
    assert "```python" in qs["body"][0]
    assert len(report.issue_url) < 6000

    assert report.log_path is not None
    assert report.log_path.is_file()
    assert "ValueError" in report.log_path.read_text(encoding="utf-8")


def test_global_crash_manager_captures_thread_exception_with_debounce(tmp_path: Path) -> None:
    received = []
    mgr = GlobalCrashManager(mode="mock", log_dir=tmp_path, cooldown_sec=10.0)
    mgr.set_ui_handler(received.append)
    mgr.install()
    try:
        def _boom() -> None:
            raise RuntimeError("boom thread")

        t1 = threading.Thread(target=_boom, name="WorkerA")
        t1.start()
        t1.join(timeout=2.0)

        # Mesmo erro logo em seguida deve ser debounced para evitar flood de janelas
        t2 = threading.Thread(target=_boom, name="WorkerA")
        t2.start()
        t2.join(timeout=2.0)
    finally:
        mgr.uninstall()

    assert len(received) == 1
    assert received[0].exc_type == "RuntimeError"
    assert received[0].context == "WorkerA"


def test_discord_welcome_preference_persists(tmp_path: Path) -> None:
    settings = load_settings(Path("config/settings.yaml"))
    settings["obs"] = {"enabled": False, "port": 14755}
    settings["ui"] = {"show_discord_card": True}
    tmp_cfg = tmp_path / "settings.yaml"
    app = RaceEngineerApp(
        settings=settings,
        config_path=tmp_cfg,
        mode="mock",
        dry_run_audio=True,
        enable_voice=False,
    )
    try:
        assert app.get_public_settings()["ui"]["show_discord_card"] is True
        pub = app.apply_settings_update({"ui": {"show_discord_card": False}, "_silent": True})
        assert pub["ui"]["show_discord_card"] is False
        reloaded = load_settings(tmp_cfg)
        assert reloaded["ui"]["show_discord_card"] is False
    finally:
        app.stop()
