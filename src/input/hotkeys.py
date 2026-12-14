from __future__ import annotations

from collections.abc import Callable
import logging
import threading
import time

try:
    from pynput import keyboard
except ImportError:  # pragma: no cover
    keyboard = None

logger = logging.getLogger(__name__)


class HotkeyManager:
    """Escuta atalhos globais do teclado no Windows (mesmo com o iRacing em foco)."""

    def __init__(
        self,
        bindings: dict[str, str],
        on_trigger: Callable[[str], None],
        debounce_sec: float = 0.8,
    ) -> None:
        self.bindings = dict(bindings)
        self._on_trigger = on_trigger
        self._debounce_sec = debounce_sec
        self._last_fired: dict[str, float] = {}
        self._lock = threading.Lock()
        self._listener = None

    @property
    def is_available(self) -> bool:
        return keyboard is not None

    def _make_handler(self, hotkey: str, command: str) -> Callable[[], None]:
        def _handler() -> None:
            now = time.monotonic()
            with self._lock:
                prev = self._last_fired.get(hotkey, 0.0)
                if (now - prev) < self._debounce_sec:
                    return
                self._last_fired[hotkey] = now
            # Executa em thread separada para nunca travar o hook de teclado do Windows
            threading.Thread(
                target=self._safe_dispatch,
                args=(hotkey, command),
                name=f"Hotkey-{hotkey}",
                daemon=True,
            ).start()

        return _handler

    def _safe_dispatch(self, hotkey: str, command: str) -> None:
        try:
            self._on_trigger(command)
        except Exception as exc:  # pragma: no cover
            logger.exception("Erro ao executar atalho '%s' (%s): %s", hotkey, command, exc)

    def start(self) -> bool:
        if not self.is_available or not self.bindings:
            return False
        assert keyboard is not None
        mapping = {hk: self._make_handler(hk, cmd) for hk, cmd in self.bindings.items()}
        self._listener = keyboard.GlobalHotKeys(mapping)
        self._listener.start()
        return True

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
