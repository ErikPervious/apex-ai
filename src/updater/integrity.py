from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sys
from typing import Any
from urllib.parse import urlparse

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from src.version import GITHUB_REPO_SLUG, __version__, get_install_dir, is_frozen

# Chave publica oficial Ed25519 do Apex AI (a chave privada fica apenas fora do repositorio).
# Garante que somente builds e updates assinados oficialmente sejam aceitos.
OFFICIAL_PUBLIC_KEY_B64 = "rmRuZntPZSFP0cAgLzQJgsmA7MNKQu0Gh2jsRJLb7V0="

_TRUSTED_RELEASE_HOSTS = (
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
)


@dataclass(frozen=True, slots=True)
class IntegrityStatus:
    verified: bool
    status: str  # "verified" | "dev_source" | "missing_manifest" | "invalid_signature" | "hash_mismatch"
    detail: str
    version: str = __version__


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def canonical_manifest_bytes(manifest: dict[str, Any]) -> bytes:
    payload = {k: v for k, v in manifest.items() if k != "signature"}
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def sign_manifest(manifest: dict[str, Any], private_key_path: Path) -> dict[str, Any]:
    """Assina um manifesto JSON com a chave privada Ed25519 oficial."""
    priv_key = serialization.load_pem_private_key(private_key_path.read_bytes(), password=None)
    if not isinstance(priv_key, Ed25519PrivateKey):
        raise ValueError("Chave privada fornecida nao e Ed25519.")
    payload = {k: v for k, v in manifest.items() if k != "signature"}
    sig_bytes = priv_key.sign(canonical_manifest_bytes(payload))
    signed = dict(payload)
    signed["signature"] = base64.b64encode(sig_bytes).decode("ascii")
    return signed


def verify_manifest_signature(
    manifest: dict[str, Any],
    public_key_b64: str = OFFICIAL_PUBLIC_KEY_B64,
) -> tuple[bool, str]:
    """Verifica assinatura criptografica Ed25519 de um manifesto oficial."""
    if not isinstance(manifest, dict):
        return False, "Manifesto invalido (nao e JSON dict)."
    sig_b64 = str(manifest.get("signature") or "").strip()
    if not sig_b64:
        return False, "Manifesto sem assinatura criptografica."
    try:
        pub_raw = base64.b64decode(public_key_b64.encode("ascii"))
        pub = Ed25519PublicKey.from_public_bytes(pub_raw)
        sig = base64.b64decode(sig_b64.encode("ascii"))
        pub.verify(sig, canonical_manifest_bytes(manifest))
        return True, "Assinatura Ed25519 oficial valida."
    except InvalidSignature:
        return False, "Assinatura criptografica invalida (arquivo adulterado ou nao oficial)."
    except Exception as exc:
        return False, f"Erro ao validar assinatura: {exc}"


def verify_file_integrity(file_path: Path, expected_sha256: str) -> bool:
    if not file_path.is_file():
        return False
    expected = (expected_sha256 or "").strip().lower()
    if len(expected) != 64:
        return False
    return sha256_file(file_path) == expected


def is_trusted_download_url(url: str) -> bool:
    """Aceita apenas URLs HTTPS oficiais do GitHub Releases do repositorio Apex AI."""
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return False
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower()
    if host not in _TRUSTED_RELEASE_HOSTS:
        return False
    if host == "github.com":
        return parsed.path.lower().startswith(f"/{GITHUB_REPO_SLUG.lower()}/releases/")
    return True


def verify_self_integrity(
    *,
    exe_path: Path | None = None,
    manifest_path: Path | None = None,
    public_key_b64: str = OFFICIAL_PUBLIC_KEY_B64,
) -> IntegrityStatus:
    """Verifica se o executavel atual corresponde a uma build oficial assinada do Apex AI."""
    if exe_path is None and not is_frozen():
        return IntegrityStatus(
            verified=True,
            status="dev_source",
            detail="Executando via código-fonte Python local.",
            version=__version__,
        )

    target_exe = exe_path or Path(sys.executable).resolve()
    target_manifest = manifest_path or (get_install_dir() / "build_integrity.json")
    if not target_manifest.is_file():
        return IntegrityStatus(
            verified=False,
            status="missing_manifest",
            detail="Build não oficial: arquivo build_integrity.json ausente.",
            version=__version__,
        )

    try:
        manifest = json.loads(target_manifest.read_text(encoding="utf-8"))
    except Exception as exc:
        return IntegrityStatus(
            verified=False,
            status="invalid_signature",
            detail=f"Manifesto corrompido: {exc}",
            version=__version__,
        )

    sig_ok, sig_msg = verify_manifest_signature(manifest, public_key_b64=public_key_b64)
    if not sig_ok:
        return IntegrityStatus(
            verified=False,
            status="invalid_signature",
            detail=sig_msg,
            version=str(manifest.get("version") or __version__),
        )

    expected_hash = str(manifest.get("exe_sha256") or "")
    if not verify_file_integrity(target_exe, expected_hash):
        return IntegrityStatus(
            verified=False,
            status="hash_mismatch",
            detail="ALERTA: o executável foi modificado após a assinatura oficial!",
            version=str(manifest.get("version") or __version__),
        )

    return IntegrityStatus(
        verified=True,
        status="verified",
        detail=f"Build oficial v{manifest.get('version', __version__)} verificada (Ed25519 + SHA-256).",
        version=str(manifest.get("version") or __version__),
    )
