from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import platform
import re
import sys
import threading
import time
import traceback
from types import TracebackType
from urllib.parse import urlencode

GITHUB_REPO_URL = "https://github.com/ErikPervious/apex-ai"
GITHUB_NEW_ISSUE_URL = f"{GITHUB_REPO_URL}/issues/new"
DISCORD_INVITE_URL = "https://discord.gg/dFawEuKMbr"
YOUTUBE_CHANNEL_URL = "https://www.youtube.com/@PerviousEight47"

_MAX_URL_BODY_CHARS = 2400
_USER_PATH_RE = re.compile(r"([A-Za-z]:[\\/]+Users[\\/]+)([^\\/\s\"']+)", re.IGNORECASE)
_API_KEY_RE = re.compile(
    r"(?:AIza[0-9A-Za-z\-_]{20,}|AQ\.[0-9A-Za-z\-_]{20,}|gsk_[0-9A-Za-z]{20,}|sk-or-v1-[0-9A-Za-z]{20,}|xai-[0-9A-Za-z\-_]{20,}|sk-(?:proj-)?[0-9A-Za-z\-_]{20,})"
)
_ENV_KEY_RE = re.compile(r"((?:GEMINI|GROQ|OPENROUTER|XAI|OPENAI|CUSTOM_AI)_API_KEY(?:_\d+)?\s*=\s*)([^\s\"']+)", re.IGNORECASE)


def sanitize_text(text: str) -> str:
    """Remove nome de usuario local e possiveis chaves de API antes de gerar relatorios/URLs."""
    clean = _USER_PATH_RE.sub(r"\1<USER>", text)
    clean = _API_KEY_RE.sub("[REDACTED_KEY]", clean)
    clean = _ENV_KEY_RE.sub(r"\1[REDACTED]", clean)
    return clean


def _extract_location(exc_tb: TracebackType | None) -> str:
    if exc_tb is None:
        return "desconhecido"
    frames = traceback.extract_tb(exc_tb)
    if not frames:
        return "desconhecido"
    # Prefere o ultimo frame dentro de src/ para facilitar diagnostico
    chosen = frames[-1]
    for frame in reversed(frames):
        norm = frame.filename.replace("\\", "/")
        if "/src/" in norm:
            chosen = frame
            break
    fname = chosen.filename.replace("\\", "/")
    if "/src/" in fname:
        fname = "src/" + fname.split("/src/", 1)[1]
    else:
        fname = Path(chosen.filename).name
    return f"{fname}:{chosen.lineno}"


def build_github_issue_url(title: str, body: str, labels: str = "bug") -> str:
    trimmed_body = body
    if len(trimmed_body) > _MAX_URL_BODY_CHARS:
        trimmed_body = (
            trimmed_body[: _MAX_URL_BODY_CHARS - 80]
            + "\n```\n\n*(Traceback truncado pelo limite de URL — cole o log completo se necessario.)*"
        )
    params = urlencode({"title": title, "body": trimmed_body, "labels": labels})
    return f"{GITHUB_NEW_ISSUE_URL}?{params}"


@dataclass(frozen=True)
class CrashReport:
    timestamp: str
    exc_type: str
    exc_message: str
    location: str
    context: str
    traceback_text: str
    issue_title: str
    issue_body: str
    issue_url: str
    log_path: Path | None = None


def build_crash_report(
    exc_type: type[BaseException],
    exc_value: BaseException,
    exc_tb: TracebackType | None,
    *,
    context: str = "MainThread",
    mode: str = "",
    log_dir: Path | None = Path("logs"),
) -> CrashReport:
    now = datetime.now()
    ts_iso = now.strftime("%Y-%m-%d %H:%M:%S")
    exc_name = getattr(exc_type, "__name__", str(exc_type))
    exc_msg = sanitize_text(str(exc_value).strip() or "Sem mensagem detalhada")
    location = sanitize_text(_extract_location(exc_tb))
    raw_tb = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    clean_tb = sanitize_text(raw_tb).strip()

    short_msg = exc_msg.splitlines()[0][:72]
    issue_title = f"[Bug] {exc_name}: {short_msg} ({location})"

    os_info = f"{platform.system()} {platform.release()} ({platform.machine()})"
    py_info = platform.python_version()
    mode_line = f"- **Modo:** `{mode}`\n" if mode else ""

    tb_for_issue = clean_tb
    if len(tb_for_issue) > 1500:
        tb_for_issue = "...\n" + tb_for_issue[-1480:]

    issue_body = (
        "### O que aconteceu\n"
        "O Apex AI encontrou um erro inesperado durante a execução.\n\n"
        "*(Se puder, descreva em 1 frase o que você estava fazendo quando o erro apareceu.)*\n\n"
        "### Ambiente\n"
        f"- **Data/Hora:** {ts_iso}\n"
        f"- **Sistema:** {os_info}\n"
        f"- **Python:** {py_info}\n"
        f"- **Contexto:** `{context}`\n"
        f"{mode_line}"
        f"- **Local:** `{location}`\n\n"
        "### Detalhes do erro\n"
        f"```python\n{tb_for_issue}\n```\n"
    )

    issue_url = build_github_issue_url(issue_title, issue_body, labels="bug")

    saved_path: Path | None = None
    if log_dir is not None:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            saved_path = log_dir / f"crash_{now.strftime('%Y%m%d_%H%M%S')}.log"
            saved_path.write_text(
                f"Apex AI Crash Report ({ts_iso})\n"
                f"Context: {context} | Mode: {mode or 'n/a'} | OS: {os_info} | Python: {py_info}\n"
                f"Title: {issue_title}\n"
                f"GitHub Issue URL: {issue_url}\n\n"
                f"{clean_tb}\n",
                encoding="utf-8",
            )
        except Exception:
            saved_path = None

    return CrashReport(
        timestamp=ts_iso,
        exc_type=exc_name,
        exc_message=exc_msg,
        location=location,
        context=context,
        traceback_text=clean_tb,
        issue_title=issue_title,
        issue_body=issue_body,
        issue_url=issue_url,
        log_path=saved_path,
    )


class GlobalCrashManager:
    """Instala hooks globais (sys + threading) para capturar erros inesperados e notificar o usuario."""

    def __init__(self, mode: str = "", log_dir: Path | None = Path("logs"), cooldown_sec: float = 6.0) -> None:
        self.mode = mode
        self.log_dir = log_dir
        self.cooldown_sec = cooldown_sec
        self._lock = threading.Lock()
        self._ui_handler: Callable[[CrashReport], None] | None = None
        self._last_report_ts: float = 0.0
        self._last_sig: tuple[str, str] | None = None
        self._installed = False
        self._orig_sys_hook = sys.excepthook
        self._orig_thread_hook = threading.excepthook

    def set_ui_handler(self, handler: Callable[[CrashReport], None] | None) -> None:
        with self._lock:
            self._ui_handler = handler

    def install(self) -> None:
        if self._installed:
            return
        self._orig_sys_hook = sys.excepthook
        self._orig_thread_hook = threading.excepthook
        sys.excepthook = self._sys_excepthook
        threading.excepthook = self._thread_excepthook
        self._installed = True

    def uninstall(self) -> None:
        if not self._installed:
            return
        sys.excepthook = self._orig_sys_hook
        threading.excepthook = self._orig_thread_hook
        self._installed = False

    def handle_exception(
        self,
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_tb: TracebackType | None,
        *,
        context: str = "MainThread",
    ) -> CrashReport | None:
        if issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            return None

        report = build_crash_report(
            exc_type,
            exc_value,
            exc_tb,
            context=context,
            mode=self.mode,
            log_dir=self.log_dir,
        )

        sig = (report.exc_type, report.location)
        now = time.monotonic()
        with self._lock:
            handler = self._ui_handler
            is_dup = (
                self._last_sig == sig
                and (now - self._last_report_ts) < self.cooldown_sec
            )
            if not is_dup:
                self._last_sig = sig
                self._last_report_ts = now

        print(
            f"\n[ERRO INESPERADO] {report.exc_type}: {report.exc_message} ({report.location})\n"
            f"Abra uma issue pre-preenchida no GitHub:\n  {report.issue_url}\n",
            file=sys.stderr,
            flush=True,
        )
        if not is_dup and handler is not None:
            try:
                handler(report)
            except Exception:
                pass
        return report

    def _sys_excepthook(
        self,
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_tb: TracebackType | None,
    ) -> None:
        if issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            self._orig_sys_hook(exc_type, exc_value, exc_tb)
            return
        self.handle_exception(exc_type, exc_value, exc_tb, context="MainThread")

    def _thread_excepthook(self, args: threading.ExceptHookArgs) -> None:
        if args.exc_value is None or issubclass(args.exc_type, (KeyboardInterrupt, SystemExit)):
            return
        tname = args.thread.name if args.thread is not None else "BackgroundThread"
        self.handle_exception(args.exc_type, args.exc_value, args.exc_traceback, context=tname)
