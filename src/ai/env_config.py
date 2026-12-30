from __future__ import annotations

from collections.abc import Iterable
import hashlib
import os
from pathlib import Path
import re

GEMINI_STUDIO_URL = "https://aistudio.google.com/apikey"
PROVIDER_ENV_VARS: dict[str, str] = {
    "gemini": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "xai": "XAI_API_KEY",
    "openai": "OPENAI_API_KEY",
}
_PLACEHOLDER_KEYS = {"", "sua_chave_aqui", "your_api_key_here", "coloque_sua_chave_aqui"}
_PLACEHOLDER_KEY_RE = re.compile(r"your_(?:[a-z]+_)*key_here", re.IGNORECASE)


def normalize_api_key(api_key: str | None) -> str:
    raw = (api_key or "").strip().strip('"').strip("'").strip()
    if raw.lower() in _PLACEHOLDER_KEYS or _PLACEHOLDER_KEY_RE.fullmatch(raw):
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


def normalize_api_keys(keys: str | Iterable[str | None] | None) -> list[str]:
    """Lista de chaves validas, sem repeticao e na ordem informada (aceita uma unica chave em texto)."""
    raw = [keys] if keys is None or isinstance(keys, str) else list(keys)
    return list(dict.fromkeys(k for k in map(normalize_api_key, raw) if k))


def api_key_id(api_key: str) -> str:
    """Identificador estavel que a interface usa para apontar uma chave sem nunca receber o valor dela."""
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]


def get_env_api_key(env_var: str) -> str:
    if not env_var:
        return ""
    return normalize_api_key(os.getenv(env_var))


def get_env_api_keys(env_var: str) -> list[str]:
    """Todas as chaves de um provedor: VAR primeiro e depois VAR_2, VAR_3... em ordem numerica."""
    if not env_var:
        return []
    numbered_re = re.compile(rf"{re.escape(env_var)}_(\d+)")
    numbered = sorted((int(m.group(1)), name) for name in os.environ if (m := numbered_re.fullmatch(name)))
    return normalize_api_keys([os.getenv(env_var), *(os.getenv(name) for _, name in numbered)])


def save_env_api_keys(env_var: str, api_keys: Iterable[str | None], env_path: Path = Path(".env")) -> list[str]:
    """Grava a lista completa de chaves de um provedor (VAR, VAR_2, ...), removendo as que sairam dela."""
    var_name = str(env_var or "").strip()
    if not var_name or not re.fullmatch(r"[A-Z][A-Z0-9_]*", var_name):
        raise ValueError(f"Nome de variável de ambiente inválido: {env_var!r}")
    clean = normalize_api_keys(api_keys)
    values = {(var_name if i == 0 else f"{var_name}_{i + 1}"): key for i, key in enumerate(clean)}
    block = [f"{name}={key}" for name, key in values.items()] or [f"{var_name}="]

    env_path.parent.mkdir(parents=True, exist_ok=True)
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    own_line_re = re.compile(rf"^\s*{re.escape(var_name)}(?:_\d+)?\s*=")
    first = next((i for i, line in enumerate(lines) if own_line_re.match(line)), None)
    kept = [line for line in lines if not own_line_re.match(line)]
    if first is None:
        first = len(kept)
        if not kept:
            block.insert(0, "# Chaves de API de IA — gerenciadas pelo Apex AI")
    kept[first:first] = block
    env_path.write_text("\n".join(kept) + "\n", encoding="utf-8")

    own_name_re = re.compile(rf"{re.escape(var_name)}(?:_\d+)?")
    for name in [n for n in os.environ if own_name_re.fullmatch(n)]:
        del os.environ[name]
    os.environ.update(values)
    return clean


def save_env_api_key(env_var: str, api_key: str | None, env_path: Path = Path(".env")) -> str:
    """Salva ou remove uma chave de API no .env preservando demais variaveis e atualiza os.environ."""
    var_name = str(env_var or "").strip()
    if not var_name or not re.fullmatch(r"[A-Z][A-Z0-9_]*", var_name):
        raise ValueError(f"Nome de variável de ambiente inválido: {env_var!r}")
    key_line_re = re.compile(rf"^\s*{re.escape(var_name)}\s*=")
    clean = normalize_api_key(api_key)
    env_path.parent.mkdir(parents=True, exist_ok=True)

    lines: list[str] = []
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()

    new_lines: list[str] = []
    replaced = False
    for line in lines:
        if key_line_re.match(line):
            if not replaced:
                new_lines.append(f"{var_name}={clean}")
                replaced = True
        else:
            new_lines.append(line)

    if not replaced:
        if not new_lines:
            new_lines.append("# Chaves de API de IA — gerenciadas pelo Apex AI")
        new_lines.append(f"{var_name}={clean}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")

    if clean:
        os.environ[var_name] = clean
    else:
        os.environ.pop(var_name, None)

    return clean


def save_gemini_api_key(api_key: str | None, env_path: Path = Path(".env")) -> str:
    """Salva ou remove GEMINI_API_KEY no arquivo .env preservando outras variaveis e atualiza os.environ."""
    return save_env_api_key("GEMINI_API_KEY", api_key, env_path=env_path)
