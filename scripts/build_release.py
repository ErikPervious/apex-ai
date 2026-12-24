from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.updater.integrity import (
    OFFICIAL_PUBLIC_KEY_B64,
    sha256_file,
    sign_manifest,
    verify_file_integrity,
    verify_manifest_signature,
)
from src.version import __version__


def _run(cmd: list[str], cwd: Path = ROOT) -> None:
    print(f"\n>>> {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, cwd=str(cwd), check=True)


def _zip_directory(src_dir: Path, zip_path: Path) -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(src_dir.rglob("*")):
            if file_path.is_file():
                zf.write(file_path, file_path.relative_to(src_dir))


def build_release() -> Path:
    version = __version__
    priv_key = ROOT / ".signing_keys" / "apex_ai_release.pem"
    if not priv_key.is_file():
        raise FileNotFoundError(
            f"Chave privada Ed25519 ausente em {priv_key}. Gere-a antes de assinar a release oficial."
        )

    ico_path = ROOT / "assets" / "branding" / "apex_ai.ico"
    banner_path = ROOT / "assets" / "branding" / "apex_ai_banner.png"
    if not ico_path.is_file() or not banner_path.is_file():
        raise FileNotFoundError("Logo (.ico) ou banner (.png) nao encontrados em assets/branding/.")

    out_dir = ROOT / "builds" / f"v{version}"
    work_dir = ROOT / "build" / f"release_v{version}"
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    py = sys.executable

    # Usa sempre o config/settings.yaml limpo versionado no Git (evita empacotar preferencias locais do dev)
    clean_settings = work_dir / "config" / "settings.yaml"
    clean_settings.parent.mkdir(parents=True, exist_ok=True)
    try:
        raw_cfg = subprocess.check_output(
            ["git", "show", "HEAD:config/settings.yaml"],
            cwd=str(ROOT),
        )
        clean_settings.write_bytes(raw_cfg)
    except Exception:
        shutil.copy2(ROOT / "config" / "settings.yaml", clean_settings)

    # 1) Empacota o aplicativo principal standalone (ApexAI.exe + _internal com Python + libs)
    app_dist = work_dir / "app_dist"
    app_build = work_dir / "app_build"
    _run(
        [
            py,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onedir",
            "--windowed",
            "--name",
            "ApexAI",
            "--icon",
            str(ico_path),
            "--distpath",
            str(app_dist),
            "--workpath",
            str(app_build),
            "--specpath",
            str(work_dir),
            "--add-data",
            f"{ROOT / 'assets'};assets",
            "--add-data",
            f"{ROOT / 'docs' / 'images'};docs/images",
            "--add-data",
            f"{clean_settings};config",
            "--add-data",
            f"{ROOT / 'obs'};obs",
            "--hidden-import",
            "pynput.keyboard._win32",
            "--hidden-import",
            "pynput.mouse._win32",
            "--hidden-import",
            "speech_recognition",
            "--hidden-import",
            "edge_tts",
            "--hidden-import",
            "av",
            "--hidden-import",
            "irsdk",
            "--collect-all",
            "av",
            "--collect-all",
            "sounddevice",
            "--collect-all",
            "certifi",
            str(ROOT / "src" / "main.py"),
        ]
    )

    apex_dir = app_dist / "ApexAI"
    apex_exe = apex_dir / "ApexAI.exe"
    if not apex_exe.is_file():
        raise RuntimeError(f"ApexAI.exe nao foi gerado em {apex_exe}")

    # 2) Assina build_integrity.json (verificado pelo proprio ApexAI.exe ao abrir)
    exe_sha256 = sha256_file(apex_exe)
    built_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    build_integrity = sign_manifest(
        {
            "app": "Apex AI",
            "version": version,
            "exe_filename": "ApexAI.exe",
            "exe_sha256": exe_sha256,
            "built_at": built_at,
        },
        priv_key,
    )
    (apex_dir / "build_integrity.json").write_text(
        json.dumps(build_integrity, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    # 3) Compacta o aplicativo assinado em apex_ai_payload.zip
    payload_zip = work_dir / "apex_ai_payload.zip"
    print(f"\n>>> Compactando {apex_dir} -> {payload_zip}...", flush=True)
    _zip_directory(apex_dir, payload_zip)
    ver_txt = work_dir / "payload_version.txt"
    ver_txt.write_text(version, encoding="utf-8")

    # 4) Empacota o Instalador grafico standalone (ApexAI-Setup-<version>.exe)
    setup_name = f"ApexAI-Setup-{version}"
    setup_build = work_dir / "setup_build"
    _run(
        [
            py,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onefile",
            "--windowed",
            "--name",
            setup_name,
            "--icon",
            str(ico_path),
            "--distpath",
            str(out_dir),
            "--workpath",
            str(setup_build),
            "--specpath",
            str(work_dir),
            "--add-data",
            f"{payload_zip};.",
            "--add-data",
            f"{ver_txt};.",
            "--add-data",
            f"{ico_path};.",
            "--add-data",
            f"{banner_path};.",
            str(ROOT / "scripts" / "installer_gui.py"),
        ]
    )

    installer_exe = out_dir / f"{setup_name}.exe"
    if not installer_exe.is_file():
        raise RuntimeError(f"Instalador nao foi gerado em {installer_exe}")

    # 5) Gera release_manifest.json assinado com Ed25519 + SHA256SUMS.txt
    installer_sha256 = sha256_file(installer_exe)
    release_manifest = sign_manifest(
        {
            "app": "Apex AI",
            "version": version,
            "installer_filename": installer_exe.name,
            "installer_size_bytes": installer_exe.stat().st_size,
            "installer_sha256": installer_sha256,
            "exe_sha256": exe_sha256,
            "built_at": built_at,
        },
        priv_key,
    )
    manifest_path = out_dir / "release_manifest.json"
    manifest_path.write_text(
        json.dumps(release_manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    sums_path = out_dir / "SHA256SUMS.txt"
    sums_path.write_text(
        f"{installer_sha256}  {installer_exe.name}\n"
        f"{exe_sha256}  ApexAI.exe\n",
        encoding="utf-8",
    )

    # 6) Auto-validacao criptografica final
    sig_ok, sig_msg = verify_manifest_signature(release_manifest, OFFICIAL_PUBLIC_KEY_B64)
    assert sig_ok, f"Falha na verificacao da assinatura: {sig_msg}"
    assert verify_file_integrity(installer_exe, installer_sha256), "Falha no SHA-256 do instalador!"
    assert verify_file_integrity(apex_exe, exe_sha256), "Falha no SHA-256 do ApexAI.exe!"

    size_mb = installer_exe.stat().st_size / (1024 * 1024)
    print("\n============================================================")
    print(f"  BUILD OFICIAL CONCLUIDA E ASSINADA (v{version})")
    print("============================================================")
    print(f"  Instalador : {installer_exe} ({size_mb:.1f} MB)")
    print(f"  Manifesto  : {manifest_path}")
    print(f"  Checksums  : {sums_path}")
    print(f"  Assinatura : {sig_msg}")
    print("============================================================")
    return installer_exe


if __name__ == "__main__":
    build_release()
