from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import time

from src.diagnostics.single_instance import SingleInstanceGuard


def _wait_for_lock_pid(lock_file: Path, expected_pid: int | None = None, timeout_sec: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if lock_file.is_file():
            try:
                data = json.loads(lock_file.read_text(encoding="utf-8"))
                if expected_pid is None or int(data.get("pid") or 0) == expected_pid:
                    return data
            except Exception:
                pass
        time.sleep(0.05)
    raise AssertionError(f"Lock file {lock_file} not ready (expected_pid={expected_pid})")


def test_close_window_exits_process_cleanly_when_minimize_to_tray_disabled(tmp_path: Path) -> None:
    script = f"""
import sys
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from src.main import RaceEngineerApp
from src.telemetry.monitor import load_settings
from src.ui.desktop.window import PitWallWindow, run_desktop_app

qt_app = QApplication(sys.argv)
tmp = Path(r"{tmp_path}")
cfg = load_settings(Path("config/settings.yaml"))
cfg.setdefault("ui", {{}})["show_discord_card"] = False
cfg["ui"]["minimize_to_tray"] = False
cfg["ui"]["start_minimized_to_tray"] = False
cfg["ui"]["auto_check_updates"] = False
cfg.setdefault("obs", {{}})["enabled"] = False
for k in ("standings", "relative", "spotter_rejoin", "inputs", "radar", "pit_lane", "delta_bar", "mini_fuel", "track_map"):
    cfg.setdefault("overlays", {{}}).setdefault(k, {{}})["enabled"] = False

app = RaceEngineerApp(
    settings=cfg,
    config_path=tmp / "settings.yaml",
    env_path=tmp / ".env",
    mode="mock",
    dry_run_audio=True,
    enable_voice=False,
)
app.obs_server.local_dir = tmp / "obs"

def _schedule_close():
    for w in QApplication.topLevelWidgets():
        if isinstance(w, PitWallWindow):
            w.close()
            return

QTimer.singleShot(500, _schedule_close)
rc = run_desktop_app(app, on_ready=lambda: app.start(enable_hotkeys=False))
sys.exit(rc or 0)
"""
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, f"rc={proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


def test_minimize_to_tray_hides_and_external_quit_closes_cleanly(tmp_path: Path) -> None:
    script = f"""
import sys
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from src.main import RaceEngineerApp
from src.telemetry.monitor import load_settings
from src.ui.desktop.window import PitWallWindow, run_desktop_app

qt_app = QApplication(sys.argv)
tmp = Path(r"{tmp_path}")
cfg = load_settings(Path("config/settings.yaml"))
cfg.setdefault("ui", {{}})["show_discord_card"] = False
cfg["ui"]["minimize_to_tray"] = True
cfg["ui"]["start_minimized_to_tray"] = False
cfg["ui"]["auto_check_updates"] = False
cfg.setdefault("obs", {{}})["enabled"] = False
for k in ("standings", "relative", "spotter_rejoin", "inputs", "radar", "pit_lane", "delta_bar", "mini_fuel", "track_map"):
    cfg.setdefault("overlays", {{}}).setdefault(k, {{}})["enabled"] = False

app = RaceEngineerApp(
    settings=cfg,
    config_path=tmp / "settings.yaml",
    env_path=tmp / ".env",
    mode="mock",
    dry_run_audio=True,
    enable_voice=False,
)
app.obs_server.local_dir = tmp / "obs"

state = {{"hidden_ok": False}}

def _step1_close_to_tray():
    for w in QApplication.topLevelWidgets():
        if isinstance(w, PitWallWindow):
            w.close()
            state["hidden_ok"] = not w.isVisible()
            print(f"HIDDEN={{state['hidden_ok']}}", flush=True)
            QTimer.singleShot(300, w.request_external_quit)
            return

QTimer.singleShot(450, _step1_close_to_tray)
rc = run_desktop_app(app, on_ready=lambda: app.start(enable_hotkeys=False))
sys.exit(rc or 0)
"""
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, f"rc={proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "HIDDEN=True" in proc.stdout, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


def test_single_instance_replaces_running_mock_with_new_instance(tmp_path: Path) -> None:
    lock_file = tmp_path / "apex_ai.instance.json"

    def _make_script(mode: str, close_after_ms: int | None) -> str:
        close_block = ""
        if close_after_ms is not None:
            close_block = f"""
def _close_me():
    for w in QApplication.topLevelWidgets():
        if isinstance(w, PitWallWindow):
            w.close()
            return
QTimer.singleShot({close_after_ms}, _close_me)
"""
        return f"""
import sys
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from src.diagnostics.single_instance import SingleInstanceGuard
from src.main import RaceEngineerApp
from src.telemetry.monitor import load_settings
from src.ui.desktop.window import PitWallWindow, run_desktop_app

qt_app = QApplication(sys.argv)
tmp = Path(r"{tmp_path}")
lock_file = Path(r"{lock_file}")
guard = SingleInstanceGuard(lock_file=lock_file, scan_frozen_siblings=False)
replaced = guard.acquire_and_replace_previous(mode="{mode}")
print(f"REPLACED={{replaced}}", flush=True)

cfg = load_settings(Path("config/settings.yaml"))
cfg.setdefault("ui", {{}})["show_discord_card"] = False
cfg["ui"]["minimize_to_tray"] = False
cfg["ui"]["start_minimized_to_tray"] = False
cfg["ui"]["auto_check_updates"] = False
cfg.setdefault("obs", {{}})["enabled"] = False
for k in ("standings", "relative", "spotter_rejoin", "inputs", "radar", "pit_lane", "delta_bar", "mini_fuel", "track_map"):
    cfg.setdefault("overlays", {{}}).setdefault(k, {{}})["enabled"] = False

app = RaceEngineerApp(
    settings=cfg,
    config_path=tmp / "settings.yaml",
    env_path=tmp / ".env",
    mode="{mode}",
    dry_run_audio=True,
    enable_voice=False,
)
app.obs_server.local_dir = tmp / "obs"
{close_block}
try:
    rc = run_desktop_app(
        app,
        on_ready=lambda: app.start(enable_hotkeys=False),
        single_instance=guard,
    )
    sys.exit(rc or 0)
finally:
    guard.release()
"""

    proc_a = subprocess.Popen(
        [sys.executable, "-c", _make_script("mock", None)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        lock_a = _wait_for_lock_pid(lock_file, timeout_sec=10.0)
        pid_a = int(lock_a["pid"])
        assert pid_a > 0
        assert proc_a.poll() is None

        proc_b = subprocess.Popen(
            [sys.executable, "-c", _make_script("auto", 800)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            rc_a = proc_a.wait(timeout=8.0)
            assert rc_a == 0, f"Instance A exited with {rc_a}, stderr={proc_a.stderr.read()}"
            lock_b = _wait_for_lock_pid(lock_file, timeout_sec=5.0)
            assert int(lock_b["pid"]) != pid_a
            assert lock_b["mode"] == "auto"
            rc_b = proc_b.wait(timeout=10.0)
            assert rc_b == 0, f"Instance B exited with {rc_b}, stderr={proc_b.stderr.read()}"
            assert not lock_file.exists()
        finally:
            if proc_b.poll() is None:
                proc_b.kill()
                proc_b.wait(timeout=3.0)
    finally:
        if proc_a.poll() is None:
            proc_a.kill()
            proc_a.wait(timeout=3.0)


def test_single_instance_recovers_from_stale_lock_file(tmp_path: Path) -> None:
    lock_file = tmp_path / "apex_ai.instance.json"
    lock_file.write_text(
        json.dumps({"pid": 999999, "port": 1, "token": "dead", "mode": "mock", "exe": sys.executable}),
        encoding="utf-8",
    )
    guard = SingleInstanceGuard(lock_file=lock_file, scan_frozen_siblings=False)
    try:
        replaced = guard.acquire_and_replace_previous(mode="mock")
        assert replaced == []
        assert lock_file.is_file()
        data = json.loads(lock_file.read_text(encoding="utf-8"))
        assert int(data["pid"]) > 0
        assert data["mode"] == "mock"
    finally:
        guard.release()
    assert not lock_file.exists()
