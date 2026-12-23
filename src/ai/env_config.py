from __future__ import annotations

import os
from pathlib import Path
import re

GEMINI_STUDIO_URL = "https://aistudio.google.com/apikey"
_PLACEHOLDER_KEYS = {"", "sua_chave_aqui", "your_api_key_here", "coloque_sua_chave_aqui"}
_KEY_LINE_RE = re.compile(r"^\s*GEMINI_API_KEY\s*=")


def normalize_api_key(api_key: str | None) -> str:
    raw = (api_key or "").strip().strip('"').strip("'").strip()
    if raw.lower() in _PLACEHOLDER_KEYS:
        return ""
    return raw


def is_valid_api_key(api_key: str | None) -> bool:
    return bool(normalize_api_key(api_key))


def mask_api_key(api_key: str | None) -> str:
    clean = normalize_api_key(api_key)
    if not clean:
        return ""
    if len(clean) <= 8:
        return "••••"
    return f"{clean[:4]}••••{clean[-4:]}"


def save_gemini_api_key(api_key: str | None, env_path: Path = Path(".env")) -> str:
    """Salva ou remove GEMINI_API_KEY no arquivo .env preservando outras variaveis e atualiza os.environ."""
    clean = normalize_api_key(api_key)
    env_path.parent.mkdir(parents=True, exist_ok=True)

    lines: list[str] = []
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()

    new_lines: list[str] = []
    replaced = False
    for line in lines:
        if _KEY_LINE_RE.match(line):
            if not replaced:
                new_lines.append(f"GEMINI_API_KEY={clean}")
                replaced = True
        else:
            new_lines.append(line)

    if not replaced:
        if not new_lines:
            new_lines.append("# Chave da API Google AI Studio (Gemini) — gerenciada pelo Apex AI")
        new_lines.append(f"GEMINI_API_KEY={clean}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")

    if clean:
        os.environ["GEMINI_API_KEY"] = clean
    else:
        os.environ.pop("GEMINI_API_KEY", None)

    return clean
