from __future__ import annotations

from collections.abc import Callable
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time
from typing import Any

from src.version import get_user_data_dir, is_frozen

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_TERMINATE = 0x0001
_STILL_ACTIVE = 259
_TH32CS_SNAPPROCESS = 0x00000002
_WAIT_OBJECT_0 = 0x00000000
_WAIT_ABANDONED = 0x00000080
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_MUTEX_NAME = "Local\\ApexAI_SingleInstance_Handoff"


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * wintypes.MAX_PATH),
    ]


def _normalize_exe_path(path: str | Path) -> str:
    try:
        resolved = str(Path(path).resolve())
    except OSError:
        resolved = str(path)
    return resolved.lower() if sys.platform == "win32" else resolved


def is_pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == _STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _get_process_image_path(pid: int) -> str | None:
    if pid <= 0 or sys.platform != "win32":
        return None
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None
    try:
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return None
    finally:
        kernel32.CloseHandle(handle)


def _is_same_or_expected_process(pid: int, expected_exe: str | None) -> bool:
    if not expected_exe:
        return False
    if sys.platform != "win32":
        return True
    actual = _get_process_image_path(pid)
    if not actual:
        return False
    return _normalize_exe_path(actual) == _normalize_exe_path(expected_exe)


def _list_sibling_pids_by_image(image_path: Path) -> list[int]:
    if sys.platform != "win32":
        return []
    target_norm = _normalize_exe_path(image_path)
    my_pid = os.getpid()
    parent_pid = os.getppid()
    kernel32 = ctypes.windll.kernel32
    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if snapshot == _INVALID_HANDLE_VALUE or not snapshot:
        return []
    siblings: list[int] = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            while True:
                pid = int(entry.th32ProcessID)
                if pid > 0 and pid not in (my_pid, parent_pid):
                    img = _get_process_image_path(pid)
                    if img and _normalize_exe_path(img) == target_norm:
                        siblings.append(pid)
                if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                    break
    finally:
        kernel32.CloseHandle(snapshot)
    return siblings


def _terminate_pid(pid: int) -> bool:
    if pid <= 0 or pid == os.getpid():
        return False
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(_PROCESS_TERMINATE, False, int(pid))
        if not handle:
            return False
        try:
            return bool(kernel32.TerminateProcess(handle, 0))
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 15)
        return True
    except OSError:
        return False


def _wait_for_exit(pid: int, timeout_sec: float) -> bool:
    deadline = time.monotonic() + max(0.0, timeout_sec)
    while time.monotonic() < deadline:
        if not is_pid_running(pid):
            return True
        time.sleep(0.08)
    return not is_pid_running(pid)


def _send_graceful_quit(port: int, token: str, timeout_sec: float = 0.8) -> bool:
    if port <= 0 or not token:
        return False
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout_sec) as sock:
            sock.settimeout(timeout_sec)
            sock.sendall(f"{token}\nQUIT\n".encode("utf-8"))
            resp = sock.recv(64)
            return resp.startswith(b"OK")
    except OSError:
        return False


class SingleInstanceGuard:
    """Garante uma unica instancia ativa do Apex AI, fechando a anterior (ex: mock ao abrir o real)."""

    def __init__(
        self,
        lock_file: Path | None = None,
        *,
        scan_frozen_siblings: bool | None = None,
    ) -> None:
        self.lock_file = Path(lock_file) if lock_file is not None else (get_user_data_dir() / "apex_ai.instance.json")
        self._scan_frozen_siblings = is_frozen() if scan_frozen_siblings is None else bool(scan_frozen_siblings)
        self._token = secrets.token_hex(16)
        self._sock: socket.socket | None = None
        self._port: int = 0
        self._stop_event = threading.Event()
        self._server_thread: threading.Thread | None = None
        self._cb_lock = threading.Lock()
        self._quit_callback: Callable[[], None] | None = None
        self._quit_requested = False

    def _read_lock_data(self) -> dict[str, Any]:
        if not self.lock_file.is_file():
            return {}
        try:
            raw = json.loads(self.lock_file.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _write_lock_data(self, mode: str) -> None:
        self.lock_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "pid": os.getpid(),
            "port": self._port,
            "token": self._token,
            "mode": mode,
            "exe": str(Path(sys.executable).resolve()),
            "started_at": time.time(),
        }
        tmp_path = self.lock_file.with_name(f"{self.lock_file.name}.{os.getpid()}.tmp")
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, self.lock_file)

    def _start_control_server(self) -> None:
        if self._sock is not None:
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        sock.listen(4)
        sock.settimeout(0.5)
        self._sock = sock
        self._port = int(sock.getsockname()[1])
        self._stop_event.clear()
        self._server_thread = threading.Thread(
            target=self._serve_control_loop,
            name="SingleInstanceControl",
            daemon=True,
        )
        self._server_thread.start()

    def _serve_control_loop(self) -> None:
        expected = f"{self._token}\nQUIT"
        while not self._stop_event.is_set():
            sock = self._sock
            if sock is None:
                break
            try:
                conn, _ = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                try:
                    conn.settimeout(0.5)
                    data = conn.recv(256).decode("utf-8", errors="ignore")
                    if data.startswith(expected):
                        conn.sendall(b"OK\n")
                        with self._cb_lock:
                            self._quit_requested = True
                            cb = self._quit_callback
                        if cb is not None:
                            try:
                                cb()
                            except Exception:
                                pass
                except OSError:
                    pass

    def _acquire_handoff_mutex(self) -> int | None:
        if sys.platform != "win32":
            return None
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
        if not handle:
            return None
        wait_res = kernel32.WaitForSingleObject(handle, 5000)
        if wait_res in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
            return int(handle)
        kernel32.CloseHandle(handle)
        return None

    @staticmethod
    def _release_handoff_mutex(handle: int | None) -> None:
        if handle is None or sys.platform != "win32":
            return
        kernel32 = ctypes.windll.kernel32
        try:
            kernel32.ReleaseMutex(handle)
        finally:
            kernel32.CloseHandle(handle)

    def acquire_and_replace_previous(self, mode: str = "") -> list[int]:
        if os.environ.get("APEX_AI_ALLOW_MULTI_INSTANCE") == "1":
            return []

        replaced: list[int] = []
        mutex = self._acquire_handoff_mutex()
        try:
            data = self._read_lock_data()
            old_pid = int(data.get("pid") or 0)
            if old_pid > 0 and old_pid != os.getpid() and is_pid_running(old_pid):
                old_port = int(data.get("port") or 0)
                old_token = str(data.get("token") or "")
                old_exe = str(data.get("exe") or "") or None
                _send_graceful_quit(old_port, old_token, timeout_sec=0.8)
                exited = _wait_for_exit(old_pid, timeout_sec=3.5)
                if not exited and _is_same_or_expected_process(old_pid, old_exe):
                    _terminate_pid(old_pid)
                    exited = _wait_for_exit(old_pid, timeout_sec=2.0)
                if exited or _is_same_or_expected_process(old_pid, old_exe):
                    replaced.append(old_pid)

            if self._scan_frozen_siblings:
                my_exe = Path(sys.executable).resolve()
                for sib_pid in _list_sibling_pids_by_image(my_exe):
                    if sib_pid in replaced or not is_pid_running(sib_pid):
                        continue
                    if not _wait_for_exit(sib_pid, timeout_sec=0.5):
                        _terminate_pid(sib_pid)
                        _wait_for_exit(sib_pid, timeout_sec=2.0)
                    replaced.append(sib_pid)

            self._start_control_server()
            self._write_lock_data(mode=mode)
            return replaced
        finally:
            self._release_handoff_mutex(mutex)

    def set_quit_callback(self, callback: Callable[[], None] | None) -> None:
        should_call = False
        with self._cb_lock:
            self._quit_callback = callback
            should_call = callback is not None and self._quit_requested
        if should_call and callback is not None:
            try:
                callback()
            except Exception:
                pass

    def release(self) -> None:
        self._stop_event.set()
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        thread = self._server_thread
        self._server_thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.5)

        try:
            data = self._read_lock_data()
            if int(data.get("pid") or 0) == os.getpid():
                self.lock_file.unlink(missing_ok=True)
        except OSError:
            pass
