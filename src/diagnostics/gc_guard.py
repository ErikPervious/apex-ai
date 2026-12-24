from __future__ import annotations

import gc
import sys
from typing import Any


def needs_py314_incremental_gc_guard(version_info: tuple[int, ...] | None = None) -> bool:
    """True para CPython 3.14.0..3.14.4, que possui bug no GC incremental (mark_stacks)."""
    info = sys.version_info if version_info is None else version_info
    ver = tuple(info[:3])
    return (3, 14, 0) <= ver < (3, 14, 5)


class QtMainThreadGCGuard:
    """Desativa o GC incremental automatico em threads secundarias e agenda gc.collect(2) na thread Qt."""

    def __init__(self, interval_ms: int = 10_000, *, force: bool = False) -> None:
        self._interval_ms = max(500, int(interval_ms))
        self._force = bool(force)
        self._active = False
        self._was_enabled = True
        self._timer: Any = None
        self._collections_count = 0

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def collections_count(self) -> int:
        return self._collections_count

    def install(self, qt_app: Any) -> bool:
        if self._active:
            return True
        if not self._force and not needs_py314_incremental_gc_guard():
            return False

        from PySide6.QtCore import QTimer

        self._was_enabled = gc.isenabled()
        gc.disable()

        timer = QTimer(qt_app)
        timer.setInterval(self._interval_ms)
        timer.timeout.connect(self._collect_full)
        timer.start()
        self._timer = timer
        self._active = True
        return True

    def _collect_full(self) -> None:
        try:
            gc.collect(2)
            self._collections_count += 1
        except Exception:
            pass

    def uninstall(self) -> None:
        if not self._active:
            return
        timer = self._timer
        self._timer = None
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass
        try:
            gc.collect(2)
        except Exception:
            pass
        if self._was_enabled:
            gc.enable()
        self._active = False
