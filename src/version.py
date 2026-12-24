from __future__ import annotations

import os
from pathlib import Path
import sys

APP_NAME = "Apex AI"
__version__ = "1.1.2"

GITHUB_OWNER = "ErikPervious"
GITHUB_REPO = "apex-ai"
GITHUB_REPO_SLUG = f"{GITHUB_OWNER}/{GITHUB_REPO}"
GITHUB_RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO_SLUG}/releases/latest"
GITHUB_RELEASES_URL = f"https://github.com/{GITHUB_REPO_SLUG}/releases"


def is_frozen() -> bool:
    """True quando executando a partir do executavel standalone (PyInstaller)."""
    return bool(getattr(sys, "frozen", False))


def get_bundle_dir() -> Path:
    """Diretorio raiz dos recursos empacotados (read-only no .exe, raiz do repo em dev)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def get_install_dir() -> Path:
    """Diretorio onde o executavel (ou repositorio em dev) esta localizado."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def get_user_data_dir() -> Path:
    """Diretorio gravavel para settings.yaml, .env, logs, cache e sessoes."""
    if is_frozen():
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        target = base / "ApexAI" / "user_data"
        target.mkdir(parents=True, exist_ok=True)
        return target
    return Path(__file__).resolve().parents[1]


def get_resource_path(*parts: str) -> Path:
    """Resolve caminho de assets/docs/obs/config tanto em dev quanto no .exe empacotado."""
    candidate = get_bundle_dir().joinpath(*parts)
    if candidate.exists():
        return candidate
    fallback = get_install_dir().joinpath(*parts)
    if fallback.exists():
        return fallback
    return candidate
