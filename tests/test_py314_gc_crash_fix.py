from __future__ import annotations

import gc
import subprocess
import sys

from PySide6.QtWidgets import QApplication

from src.diagnostics.gc_guard import QtMainThreadGCGuard, needs_py314_incremental_gc_guard


def test_needs_py314_incremental_gc_guard_version_matrix() -> None:
    assert needs_py314_incremental_gc_guard((3, 13, 9)) is False
    assert needs_py314_incremental_gc_guard((3, 14, 0)) is True
    assert needs_py314_incremental_gc_guard((3, 14, 4)) is True
    assert needs_py314_incremental_gc_guard((3, 14, 5)) is False
    assert needs_py314_incremental_gc_guard((3, 14, 11)) is False
    assert needs_py314_incremental_gc_guard((3, 15, 0)) is False


def test_qt_main_thread_gc_guard_lifecycle_and_idempotency() -> None:
    qt_app = QApplication.instance() or QApplication([])
    prev_enabled = gc.isenabled()
    gc.enable()
    guard = QtMainThreadGCGuard(interval_ms=500, force=True)
    try:
        assert guard.is_active is False
        assert guard.install(qt_app) is True
        assert guard.is_active is True
        assert gc.isenabled() is False

        assert guard.install(qt_app) is True
        assert guard.is_active is True

        before = guard.collections_count
        guard._collect_full()
        assert guard.collections_count == before + 1

        guard.uninstall()
        assert guard.is_active is False
        assert gc.isenabled() is True

        guard.uninstall()
        assert guard.is_active is False
    finally:
        if guard.is_active:
            guard.uninstall()
        if prev_enabled:
            gc.enable()
        else:
            gc.disable()


def test_mock_gui_voice_obs_and_alloc_stress_no_segfault() -> None:
    script = r"""
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.request import urlopen

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from src.diagnostics.gc_guard import QtMainThreadGCGuard
from src.main import RaceEngineerApp
from src.telemetry.monitor import load_settings
from src.ui.desktop.assets import load_app_fonts
from src.ui.desktop.window import PitWallWindow

with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
    s.bind(("127.0.0.1", 0))
    obs_port = s.getsockname()[1]

with tempfile.TemporaryDirectory(prefix="apex_gc_stress_") as tmp:
    cfg = load_settings(Path("config/settings.yaml"))
    cfg.setdefault("obs", {})["enabled"] = True
    cfg["obs"]["port"] = obs_port
    cfg.setdefault("ui", {})["show_discord_card"] = False
    cfg.setdefault("overlays", {})["standings"]["enabled"] = False
    cfg["overlays"]["relative"]["enabled"] = False
    cfg["overlays"]["inputs"]["enabled"] = False
    cfg["overlays"]["spotter_rejoin"]["enabled"] = False

    qt_app = QApplication.instance() or QApplication(sys.argv)
    load_app_fonts()

    gc_guard = QtMainThreadGCGuard(interval_ms=500, force=True)
    gc_guard.install(qt_app)

    app_logic = RaceEngineerApp(
        settings=cfg,
        config_path=Path(tmp) / "settings.yaml",
        env_path=Path(tmp) / ".env",
        mode="mock",
        dry_run_audio=True,
        enable_voice=False,
    )
    app_logic.obs_server.local_dir = Path(tmp) / "obs"
    app_logic.strategist.set_api_key("")
    app_logic.start(enable_hotkeys=False)

    win = PitWallWindow(app_logic)
    win.show()

    stop = threading.Event()
    ring = [None] * 256

    def alloc_worker():
        idx = 0
        while not stop.is_set():
            d = {"self": None, "items": [{} for _ in range(40)]}
            d["self"] = d
            ring[idx & 255] = d
            idx += 1
            if idx % 20 == 0:
                time.sleep(0.001)

    def voice_worker():
        cmds = ("qual a minha posicao", "como esta o combustivel", "ativar radar")
        i = 0
        while not stop.is_set():
            app_logic._on_voice_command(cmds[i % len(cmds)])
            i += 1
            time.sleep(0.15)

    def obs_worker():
        while not stop.is_set():
            for ep in ("/api/state", "/api/track_map"):
                try:
                    with urlopen(f"http://127.0.0.1:{obs_port}{ep}", timeout=1.0) as r:
                        r.read()
                except Exception:
                    pass
            time.sleep(0.05)

    threads = [
        threading.Thread(target=alloc_worker, daemon=True) for _ in range(3)
    ] + [
        threading.Thread(target=voice_worker, daemon=True),
        threading.Thread(target=obs_worker, daemon=True),
    ]
    for t in threads:
        t.start()

    paint_timer = QTimer(qt_app)
    paint_timer.timeout.connect(win.update)
    paint_timer.start(10)

    QTimer.singleShot(5000, qt_app.quit)
    qt_app.exec()

    paint_timer.stop()
    stop.set()
    for t in threads:
        t.join(timeout=2.0)
    win.close()
    app_logic.stop()
    gc_guard.uninstall()
    assert gc_guard.collections_count >= 1, f"Expected full GC runs, got {gc_guard.collections_count}"
    print(f"STRESS_PASS collections={gc_guard.collections_count}", flush=True)
"""
    proc = subprocess.run(
        [sys.executable, "-X", "faulthandler", "-c", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    assert proc.returncode == 0, f"rc={proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "STRESS_PASS" in proc.stdout, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "access violation" not in proc.stderr.lower(), f"STDERR:\n{proc.stderr}"
