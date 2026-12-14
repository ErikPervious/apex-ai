from __future__ import annotations

from collections.abc import Callable
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import logging
import sys
import threading
import time

try:
    from pynput import keyboard as pynput_kb
except ImportError:  # pragma: no cover
    pynput_kb = None

logger = logging.getLogger(__name__)

_JOY_RETURNALL = 0x000000FF
_MAX_JOYSTICKS = 16
_POV_LABELS = {
    "up": "D-Pad ↑",
    "right": "D-Pad →",
    "down": "D-Pad ↓",
    "left": "D-Pad ←",
}


class _JOYINFOEX(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("dwXpos", wintypes.DWORD),
        ("dwYpos", wintypes.DWORD),
        ("dwZpos", wintypes.DWORD),
        ("dwRpos", wintypes.DWORD),
        ("dwUpos", wintypes.DWORD),
        ("dwVpos", wintypes.DWORD),
        ("dwButtons", wintypes.DWORD),
        ("dwButtonNumber", wintypes.DWORD),
        ("dwPOV", wintypes.DWORD),
        ("dwReserved1", wintypes.DWORD),
        ("dwReserved2", wintypes.DWORD),
    ]


@dataclass(frozen=True)
class PttInput:
    """Um botao ou tecla individual dentro de um atalho/combo Push-to-Talk."""

    kind: str  # 'joy_btn' | 'joy_pov' | 'key'
    device_id: int  # joy_id (0..15) ou 0 para teclado
    code: int | str  # btn 1..32, direcao pov ('up'|'right'|'down'|'left') ou nome da tecla

    def to_token(self) -> str:
        if self.kind == "joy_btn":
            return f"joy:{self.device_id}:btn:{self.code}"
        if self.kind == "joy_pov":
            return f"joy:{self.device_id}:pov:{self.code}"
        return f"key:{self.code}"


def _get_winmm():
    if sys.platform != "win32":
        return None
    try:
        return ctypes.windll.winmm
    except Exception:
        return None


def _decode_pov_direction(pov: int) -> str | None:
    if pov >= 36000 or pov == 0xFFFF:
        return None
    if pov <= 2250 or pov >= 33750:
        return "up"
    if 6750 <= pov <= 11250:
        return "right"
    if 15750 <= pov <= 20250:
        return "down"
    if 24750 <= pov <= 29250:
        return "left"
    return None


def _read_joy_state(winmm, joy_id: int) -> tuple[int, str | None] | None:
    info = _JOYINFOEX()
    info.dwSize = ctypes.sizeof(_JOYINFOEX)
    info.dwFlags = _JOY_RETURNALL
    if winmm.joyGetPosEx(int(joy_id), ctypes.byref(info)) == 0:
        return int(info.dwButtons), _decode_pov_direction(int(info.dwPOV))
    return None


def _normalize_pynput_key(key) -> str | None:
    name = getattr(key, "name", None)
    if name:
        return str(name).lower()
    vk = getattr(key, "vk", None)
    if isinstance(vk, int):
        # Mantem letras/numeros consistentes mesmo com Ctrl/Alt segurado no Windows.
        if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
            return chr(vk).lower()
    if hasattr(key, "char") and key.char:
        ch = key.char.lower()
        if ch.isprintable() and not ch.isspace():
            return ch
    if vk is not None:
        return f"vk_{vk}"
    return None


def _parse_single_token(token: str) -> PttInput | None:
    raw = token.strip().lower()
    if not raw:
        return None
    if raw.startswith("joy:"):
        parts = raw.split(":")
        if len(parts) == 4 and parts[2] == "btn":
            try:
                jid = int(parts[1])
                btn = int(parts[3])
                if 0 <= jid < _MAX_JOYSTICKS and 1 <= btn <= 32:
                    return PttInput("joy_btn", jid, btn)
            except ValueError:
                return None
        if len(parts) == 4 and parts[2] == "pov":
            try:
                jid = int(parts[1])
                direction = parts[3]
                if 0 <= jid < _MAX_JOYSTICKS and direction in _POV_LABELS:
                    return PttInput("joy_pov", jid, direction)
            except ValueError:
                return None
        return None
    if raw.startswith("key:"):
        kname = raw[4:].strip()
        return PttInput("key", 0, kname) if kname else None
    return PttInput("key", 0, raw)


def parse_ptt_combo(binding: str | None) -> tuple[PttInput, ...]:
    """Interpreta atalho unico ou combinado separado por '+' (ex: 'joy:0:btn:11+joy:0:btn:1')."""
    raw = (binding or "").strip()
    if not raw:
        return ()
    tokens: list[PttInput] = []
    seen: set[PttInput] = set()
    for part in raw.split("+"):
        parsed = _parse_single_token(part)
        if parsed is None:
            return ()
        if parsed not in seen:
            seen.add(parsed)
            tokens.append(parsed)
    return tuple(tokens)


def parse_ptt_binding(binding: str | None) -> tuple[str, int | str, int]:
    """Compatibilidade para atalhos simples; combos retornam ('combo', binding, count)."""
    combo = parse_ptt_combo(binding)
    if not combo:
        return "none", "", 0
    if len(combo) == 1:
        item = combo[0]
        if item.kind == "joy_btn":
            return "joy", item.device_id, int(item.code)
        if item.kind == "key":
            return "key", str(item.code), 0
    return "combo", "+".join(item.to_token() for item in combo), len(combo)


def _format_part_short(item: PttInput, include_device: bool) -> str:
    if item.kind == "joy_btn":
        if include_device:
            return f"Volante #{item.device_id + 1} B{item.code}"
        return f"Botão {item.code}"
    if item.kind == "joy_pov":
        label = _POV_LABELS.get(str(item.code), str(item.code).upper())
        if include_device:
            return f"Volante #{item.device_id + 1} {label}"
        return label
    pretty = str(item.code).replace("_", " ").upper()
    return f"Tecla {pretty}" if include_device else pretty


def format_ptt_binding(binding: str | None) -> str:
    combo = parse_ptt_combo(binding)
    if not combo:
        return "Nenhum botão configurado"

    if len(combo) == 1:
        item = combo[0]
        if item.kind == "joy_btn":
            return f"Volante #{item.device_id + 1} · Botão {item.code}"
        if item.kind == "joy_pov":
            return f"Volante #{item.device_id + 1} · {_POV_LABELS[str(item.code)]}"
        return f"Tecla {str(item.code).replace('_', ' ').upper()}"

    if all(item.kind in ("joy_btn", "joy_pov") for item in combo):
        devices = {item.device_id for item in combo}
        if len(devices) == 1:
            dev_id = next(iter(devices))
            parts = " + ".join(_format_part_short(item, include_device=False) for item in combo)
            return f"Volante #{dev_id + 1} · {parts}"

    if all(item.kind == "key" for item in combo):
        parts = " + ".join(_format_part_short(item, include_device=False) for item in combo)
        return f"Teclas {parts}"

    return " + ".join(_format_part_short(item, include_device=True) for item in combo)


def capture_next_ptt_binding(
    timeout_sec: float = 10.0,
    on_progress: Callable[[str], None] | None = None,
) -> str | None:
    """Captura 1 botao ou combinacao simultanea (ex: RSB + A) no volante ou teclado.

    Segure todos os botoes desejados ao mesmo tempo e solte para confirmar (Esc cancela).
    """
    lock = threading.Lock()
    captured: list[PttInput] = []
    kb_held: set[str] = set()
    cancelled = False
    done = threading.Event()

    def _notify_progress() -> None:
        if on_progress is None or not captured:
            return
        try:
            on_progress("+".join(item.to_token() for item in captured))
        except Exception:
            pass

    def _register_input(item: PttInput) -> None:
        added = False
        with lock:
            if item not in captured:
                captured.append(item)
                added = True
        if added:
            _notify_progress()

    def _on_key_press(key) -> bool | None:
        nonlocal cancelled
        kname = _normalize_pynput_key(key)
        if not kname:
            return None
        if kname == "esc":
            with lock:
                cancelled = True
            done.set()
            return False
        with lock:
            kb_held.add(kname)
        _register_input(PttInput("key", 0, kname))
        return None

    def _on_key_release(key) -> None:
        kname = _normalize_pynput_key(key)
        if not kname:
            return
        with lock:
            kb_held.discard(kname)

    kb_listener = None
    if pynput_kb is not None:
        try:
            kb_listener = pynput_kb.Listener(on_press=_on_key_press, on_release=_on_key_release)
            kb_listener.start()
        except Exception as exc:
            logger.warning("Nao foi possivel escutar teclado na captura PTT: %s", exc)

    winmm = _get_winmm()
    start_baseline: dict[int, tuple[int, str | None]] = {}
    if winmm is not None:
        num = min(_MAX_JOYSTICKS, int(winmm.joyGetNumDevs()))
        for jid in range(num):
            st = _read_joy_state(winmm, jid)
            if st is not None:
                start_baseline[jid] = st

    deadline = time.monotonic() + max(1.5, timeout_sec)
    first_release_at: float | None = None
    try:
        while not done.is_set() and time.monotonic() < deadline:
            joy_now: dict[int, tuple[int, str | None]] = {}
            if winmm is not None and start_baseline:
                for jid, (base_mask, base_pov) in list(start_baseline.items()):
                    cur = _read_joy_state(winmm, jid)
                    if cur is None:
                        continue
                    joy_now[jid] = cur
                    cur_mask, cur_pov = cur
                    newly_pressed = cur_mask & ~base_mask
                    if newly_pressed:
                        for bit_idx in range(32):
                            if newly_pressed & (1 << bit_idx):
                                _register_input(PttInput("joy_btn", jid, bit_idx + 1))
                    if cur_pov is not None and cur_pov != base_pov:
                        _register_input(PttInput("joy_pov", jid, cur_pov))

            with lock:
                if cancelled:
                    return None
                if captured:
                    still_down = 0
                    for item in captured:
                        if item.kind == "key":
                            if str(item.code) in kb_held:
                                still_down += 1
                        elif item.kind == "joy_btn":
                            cur_mask = joy_now.get(item.device_id, (0, None))[0]
                            if cur_mask & (1 << (int(item.code) - 1)):
                                still_down += 1
                        elif item.kind == "joy_pov":
                            cur_pov = joy_now.get(item.device_id, (0, None))[1]
                            if cur_pov == item.code:
                                still_down += 1

                    if still_down == 0:
                        done.set()
                        break
                    if still_down < len(captured):
                        if first_release_at is None:
                            first_release_at = time.monotonic()
                        elif time.monotonic() - first_release_at >= 2.0:
                            done.set()
                            break
                    else:
                        first_release_at = None

            time.sleep(0.015)
    finally:
        if kb_listener is not None:
            try:
                kb_listener.stop()
            except Exception:
                pass

    with lock:
        if cancelled or not captured:
            return None
        return "+".join(item.to_token() for item in captured)


class PushToTalkMonitor:
    """Monitora botao unico ou combinacao Push-to-Talk no volante (WinMM) e/ou teclado (pynput)."""

    def __init__(
        self,
        binding: str | None = None,
        on_press: Callable[[], None] | None = None,
        on_release: Callable[[], None] | None = None,
    ) -> None:
        self._binding: str | None = binding
        self._on_press = on_press
        self._on_release = on_release
        self._stop_event = threading.Event()
        self._joy_thread: threading.Thread | None = None
        self._kb_listener = None
        self._required: frozenset[PttInput] = frozenset()
        self._active: set[PttInput] = set()
        self._is_held = False
        self._lock = threading.Lock()

    @property
    def binding(self) -> str | None:
        return self._binding

    @property
    def is_held(self) -> bool:
        return self._is_held

    @property
    def is_running(self) -> bool:
        return (self._joy_thread is not None and self._joy_thread.is_alive()) or (self._kb_listener is not None)

    def set_binding(self, binding: str | None) -> None:
        was_running = self.is_running
        if was_running:
            self.stop()
        self._binding = (binding or "").strip() or None
        if was_running and self._binding:
            self.start()

    def start(self) -> bool:
        self.stop()
        combo = parse_ptt_combo(self._binding)
        if not combo:
            return False

        self._stop_event.clear()
        with self._lock:
            self._required = frozenset(combo)
            self._active.clear()
            self._is_held = False

        joy_items = tuple(item for item in combo if item.kind in ("joy_btn", "joy_pov"))
        key_items = {str(item.code): item for item in combo if item.kind == "key"}

        started_any = False

        if joy_items:
            winmm = _get_winmm()
            if winmm is None:
                logger.warning("Push-to-Talk via volante disponivel apenas no Windows.")
                return False
            self._joy_thread = threading.Thread(
                target=self._poll_joysticks,
                args=(winmm, joy_items),
                name="PTTJoystick",
                daemon=True,
            )
            self._joy_thread.start()
            started_any = True

        if key_items:
            if pynput_kb is None:
                logger.warning("Pacote pynput indisponivel para Push-to-Talk via teclado.")
                self.stop()
                return False

            def _press(key) -> None:
                kname = _normalize_pynput_key(key)
                item = key_items.get(kname or "")
                if item is not None:
                    self._set_input_state(item, True)

            def _release(key) -> None:
                kname = _normalize_pynput_key(key)
                item = key_items.get(kname or "")
                if item is not None:
                    self._set_input_state(item, False)

            try:
                self._kb_listener = pynput_kb.Listener(on_press=_press, on_release=_release)
                self._kb_listener.start()
                started_any = True
            except Exception as exc:
                logger.warning("Erro ao iniciar listener PTT de teclado: %s", exc)
                self._kb_listener = None
                self.stop()
                return False

        return started_any

    def stop(self) -> None:
        self._stop_event.set()
        if self._kb_listener is not None:
            try:
                self._kb_listener.stop()
            except Exception:
                pass
            self._kb_listener = None
        if self._joy_thread is not None:
            self._joy_thread.join(timeout=1.0)
            self._joy_thread = None
        with self._lock:
            self._active.clear()
        self._trigger_state(False)

    def _poll_joysticks(self, winmm, joy_items: tuple[PttInput, ...]) -> None:
        joy_ids = sorted({item.device_id for item in joy_items})
        while not self._stop_event.is_set():
            states = {jid: _read_joy_state(winmm, jid) for jid in joy_ids}
            updates: list[tuple[PttInput, bool]] = []
            for item in joy_items:
                st = states.get(item.device_id)
                if st is None:
                    pressed = False
                elif item.kind == "joy_btn":
                    pressed = bool(st[0] & (1 << (int(item.code) - 1)))
                else:
                    pressed = st[1] == item.code
                updates.append((item, pressed))
            self._apply_batch_states(updates)
            time.sleep(0.015)

    def _set_input_state(self, item: PttInput, pressed: bool) -> None:
        self._apply_batch_states(((item, pressed),))

    def _apply_batch_states(self, updates: list[tuple[PttInput, bool]] | tuple[tuple[PttInput, bool], ...]) -> None:
        with self._lock:
            for item, pressed in updates:
                if pressed:
                    self._active.add(item)
                else:
                    self._active.discard(item)
            all_down = bool(self._required) and self._required.issubset(self._active)
        self._trigger_state(all_down)

    def _trigger_state(self, pressed: bool) -> None:
        cb = None
        with self._lock:
            if pressed == self._is_held:
                return
            self._is_held = pressed
            cb = self._on_press if pressed else self._on_release
        if cb is not None:
            try:
                cb()
            except Exception as exc:
                logger.warning("Erro no callback PTT: %s", exc)
