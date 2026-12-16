from __future__ import annotations

import importlib.util
import sys

MIN_PYTHON = (3, 11)

REQUIRED_PACKAGES: tuple[tuple[str, str], ...] = (
    ("irsdk", "pyirsdk"),
    ("yaml", "pyyaml"),
    ("dotenv", "python-dotenv"),
    ("rich", "rich"),
    ("google.genai", "google-genai"),
    ("edge_tts", "edge-tts"),
    ("av", "av"),
    ("sounddevice", "sounddevice"),
    ("numpy", "numpy"),
    ("PySide6", "PySide6"),
    ("speech_recognition", "SpeechRecognition"),
    ("pynput", "pynput"),
)


def find_missing_packages() -> list[str]:
    missing: list[str] = []
    for module_name, pip_name in REQUIRED_PACKAGES:
        try:
            spec = importlib.util.find_spec(module_name)
        except ModuleNotFoundError:
            spec = None
        if spec is None:
            missing.append(pip_name)
    return missing


def main() -> int:
    if sys.version_info < MIN_PYTHON:
        ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        print(f"[ERRO] Python 3.11+ obrigatorio (encontrado: {ver}).")
        return 1

    missing = find_missing_packages()
    if missing:
        print("[ERRO] Dependencias ausentes na .venv: " + ", ".join(missing))
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
