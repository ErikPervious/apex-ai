from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
import re
import subprocess
import tempfile
import urllib.error
import urllib.request

from src.updater.integrity import (
    OFFICIAL_PUBLIC_KEY_B64,
    is_trusted_download_url,
    verify_file_integrity,
    verify_manifest_signature,
)
from src.version import APP_NAME, GITHUB_RELEASES_API, GITHUB_RELEASES_URL, __version__

_SEMVER_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")


@dataclass(frozen=True, slots=True)
class ReleaseInfo:
    version: str
    tag_name: str
    title: str
    changelog: str
    release_url: str
    installer_name: str | None = None
    installer_url: str | None = None
    installer_size_bytes: int = 0
    manifest_url: str | None = None


@dataclass(frozen=True, slots=True)
class UpdateCheckResult:
    update_available: bool
    current_version: str
    release: ReleaseInfo | None = None
    error: str | None = None


def parse_semver(version_str: str) -> tuple[int, int, int]:
    m = _SEMVER_RE.search(version_str or "")
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def is_newer_version(remote_version: str, current_version: str = __version__) -> bool:
    return parse_semver(remote_version) > parse_semver(current_version)


def _http_get_json(url: str, timeout: float = 8.0) -> dict:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"{APP_NAME}/{__version__}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def check_for_updates(
    *,
    current_version: str = __version__,
    api_url: str = GITHUB_RELEASES_API,
    timeout: float = 8.0,
) -> UpdateCheckResult:
    """Consulta o GitHub Releases oficial e informa se ha uma versao mais recente."""
    try:
        data = _http_get_json(api_url, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return UpdateCheckResult(update_available=False, current_version=current_version)
        return UpdateCheckResult(
            update_available=False,
            current_version=current_version,
            error=f"HTTP {exc.code} ao consultar atualizações.",
        )
    except Exception as exc:
        return UpdateCheckResult(
            update_available=False,
            current_version=current_version,
            error=f"Sem conexão com GitHub Releases: {exc}",
        )

    tag = str(data.get("tag_name") or "").strip()
    remote_ver = tag.lstrip("vV")
    if not remote_ver:
        return UpdateCheckResult(update_available=False, current_version=current_version)

    assets = data.get("assets") or []
    installer_name: str | None = None
    installer_url: str | None = None
    installer_size = 0
    manifest_url: str | None = None

    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        dl_url = str(asset.get("browser_download_url") or "")
        lower = name.lower()
        if lower == "release_manifest.json":
            manifest_url = dl_url
        elif lower.endswith(".exe") and ("setup" in lower or "apexai" in lower):
            installer_name = name
            installer_url = dl_url
            installer_size = int(asset.get("size") or 0)

    rel = ReleaseInfo(
        version=remote_ver,
        tag_name=tag,
        title=str(data.get("name") or f"Apex AI {tag}"),
        changelog=str(data.get("body") or "Melhorias gerais de estabilidade e desempenho.").strip(),
        release_url=str(data.get("html_url") or GITHUB_RELEASES_URL),
        installer_name=installer_name,
        installer_url=installer_url,
        installer_size_bytes=installer_size,
        manifest_url=manifest_url,
    )
    return UpdateCheckResult(
        update_available=is_newer_version(remote_ver, current_version),
        current_version=current_version,
        release=rel,
    )


def _download_file(
    url: str,
    dest: Path,
    *,
    timeout: float = 60.0,
    on_progress: Callable[[int, int], None] | None = None,
) -> Path:
    if not is_trusted_download_url(url):
        raise ValueError(f"URL de download não autorizada: {url}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{__version__}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        downloaded = 0
        with dest.open("wb") as fh:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                fh.write(chunk)
                downloaded += len(chunk)
                if on_progress is not None:
                    on_progress(downloaded, total)
    return dest


def download_and_verify_update(
    release: ReleaseInfo,
    *,
    dest_dir: Path | None = None,
    public_key_b64: str = OFFICIAL_PUBLIC_KEY_B64,
    on_progress: Callable[[int, int], None] | None = None,
    on_stage: Callable[[str], None] | None = None,
) -> Path:
    """Baixa release_manifest.json + instalador e valida assinatura Ed25519 + SHA-256 antes de liberar."""
    if not release.installer_url or not release.installer_name:
        raise RuntimeError("Esta versão não possui instalador Windows anexado na release.")
    if not release.manifest_url:
        raise RuntimeError(
            "Atualização bloqueada por segurança: arquivo 'release_manifest.json' assinado não encontrado."
        )

    out_dir = dest_dir or (Path(tempfile.gettempdir()) / "ApexAI_Update" / release.version)
    out_dir.mkdir(parents=True, exist_ok=True)

    if on_stage:
        on_stage("Baixando manifesto assinado de integridade...")
    manifest_path = _download_file(release.manifest_url, out_dir / "release_manifest.json", timeout=15.0)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    sig_ok, sig_msg = verify_manifest_signature(manifest, public_key_b64=public_key_b64)
    if not sig_ok:
        manifest_path.unlink(missing_ok=True)
        raise RuntimeError(f"Atualização BLOQUEADA: {sig_msg}")

    manifest_ver = str(manifest.get("version") or "").lstrip("vV")
    if parse_semver(manifest_ver) != parse_semver(release.version):
        raise RuntimeError(
            f"Versão divergente no manifesto assinado ({manifest_ver} != {release.version})."
        )

    expected_sha = str(manifest.get("installer_sha256") or "")
    if len(expected_sha) != 64:
        raise RuntimeError("Manifesto assinado não contém SHA-256 válido do instalador.")

    if on_stage:
        on_stage(f"Baixando {release.installer_name}...")
    installer_path = out_dir / release.installer_name
    _download_file(release.installer_url, installer_path, timeout=180.0, on_progress=on_progress)

    if on_stage:
        on_stage("Verificando integridade criptográfica (SHA-256 + Ed25519)...")
    if not verify_file_integrity(installer_path, expected_sha):
        installer_path.unlink(missing_ok=True)
        raise RuntimeError(
            "ALERTA DE SEGURANÇA: o hash SHA-256 do instalador baixado não bate com a assinatura oficial! "
            "Arquivo removido automaticamente."
        )

    return installer_path


def launch_verified_installer(installer_path: Path) -> None:
    """Executa o instalador ja verificado em modo silencioso para atualizar e reabrir o Apex AI."""
    if not installer_path.is_file():
        raise FileNotFoundError(f"Instalador não encontrado: {installer_path}")
    subprocess.Popen(
        [str(installer_path), "--silent", "--relaunch"],
        cwd=str(installer_path.parent),
        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        close_fds=True,
    )
