from __future__ import annotations

import base64
import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from PySide6.QtWidgets import QApplication

from src.ui.desktop.update_dialog import UpdateDialog
from src.updater.integrity import (
    OFFICIAL_PUBLIC_KEY_B64,
    is_trusted_download_url,
    sha256_file,
    sign_manifest,
    verify_file_integrity,
    verify_manifest_signature,
    verify_self_integrity,
)
from src.updater.updater import (
    ReleaseInfo,
    check_for_updates,
    download_and_verify_update,
    is_newer_version,
    parse_semver,
)
from src.version import __version__


def _make_temp_ed25519_pair(tmp_path: Path) -> tuple[Path, str]:
    priv = Ed25519PrivateKey.generate()
    priv_path = tmp_path / "test_key.pem"
    priv_path.write_bytes(
        priv.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    pub_raw = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return priv_path, base64.b64encode(pub_raw).decode("ascii")


def test_ed25519_manifest_signing_and_tamper_detection(tmp_path: Path) -> None:
    priv_path, pub_b64 = _make_temp_ed25519_pair(tmp_path)
    fake_exe = tmp_path / "ApexAI.exe"
    fake_exe.write_bytes(b"OFFICIAL_BINARY_BYTES_V1")
    exe_hash = sha256_file(fake_exe)

    manifest = sign_manifest(
        {
            "app": "Apex AI",
            "version": "1.0.0",
            "exe_filename": "ApexAI.exe",
            "exe_sha256": exe_hash,
        },
        priv_path,
    )
    manifest_file = tmp_path / "build_integrity.json"
    manifest_file.write_text(json.dumps(manifest), encoding="utf-8")

    # 1) Assinatura + hash validos -> verified=True
    ok, _ = verify_manifest_signature(manifest, public_key_b64=pub_b64)
    assert ok is True
    self_status = verify_self_integrity(exe_path=fake_exe, manifest_path=manifest_file, public_key_b64=pub_b64)
    assert self_status.verified is True
    assert self_status.status == "verified"

    # 2) Adulteracao de 1 byte no .exe -> hash_mismatch!
    fake_exe.write_bytes(b"MODIFIED_BINARY_BYTES_V1")
    tampered_status = verify_self_integrity(exe_path=fake_exe, manifest_path=manifest_file, public_key_b64=pub_b64)
    assert tampered_status.verified is False
    assert tampered_status.status == "hash_mismatch"

    # 3) Adulteracao do manifesto sem a chave privada -> invalid_signature!
    fake_exe.write_bytes(b"OFFICIAL_BINARY_BYTES_V1")
    tampered_manifest = dict(manifest)
    tampered_manifest["version"] = "9.9.9"
    manifest_file.write_text(json.dumps(tampered_manifest), encoding="utf-8")
    sig_bad = verify_self_integrity(exe_path=fake_exe, manifest_path=manifest_file, public_key_b64=pub_b64)
    assert sig_bad.verified is False
    assert sig_bad.status == "invalid_signature"

    # 4) Assinatura com outra chave (impostor) rejeitada pela chave publica oficial
    ok_impostor, _ = verify_manifest_signature(manifest, public_key_b64=OFFICIAL_PUBLIC_KEY_B64)
    assert ok_impostor is False


def test_trusted_download_urls_and_semver() -> None:
    assert parse_semver("v1.2.3") == (1, 2, 3)
    assert is_newer_version("1.1.0", "1.0.0") is True
    assert is_newer_version("1.0.0", "1.0.0") is False
    assert is_newer_version("0.9.9", "1.0.0") is False

    assert is_trusted_download_url("https://github.com/ErikPervious/apex-ai/releases/download/v1.1.0/ApexAI-Setup-1.1.0.exe")
    assert is_trusted_download_url("https://objects.githubusercontent.com/github-production-release-asset/12345")
    # Bloqueia HTTP, outro repositorio ou site externo!
    assert not is_trusted_download_url("http://github.com/ErikPervious/apex-ai/releases/download/v1.1.0/a.exe")
    assert not is_trusted_download_url("https://github.com/Atacante/apex-ai/releases/download/v1.1.0/a.exe")
    assert not is_trusted_download_url("https://evil-site.example/ApexAI-Setup.exe")


def test_check_for_updates_and_verified_download_flow(tmp_path: Path, monkeypatch) -> None:
    priv_path, pub_b64 = _make_temp_ed25519_pair(tmp_path)

    fake_setup_bytes = b"MZ_FAKE_INSTALLER_PAYLOAD_1_2_0"
    fake_setup_src = tmp_path / "src_setup.exe"
    fake_setup_src.write_bytes(fake_setup_bytes)
    setup_sha = sha256_file(fake_setup_src)

    signed_manifest = sign_manifest(
        {
            "app": "Apex AI",
            "version": "1.2.0",
            "installer_filename": "ApexAI-Setup-1.2.0.exe",
            "installer_sha256": setup_sha,
        },
        priv_path,
    )

    def _fake_get_json(_url: str, timeout: float = 8.0) -> dict:
        return {
            "tag_name": "v1.2.0",
            "name": "Apex AI v1.2.0",
            "body": "- Novo recurso X\n- Correção Y",
            "html_url": "https://github.com/ErikPervious/apex-ai/releases/tag/v1.2.0",
            "assets": [
                {
                    "name": "ApexAI-Setup-1.2.0.exe",
                    "size": len(fake_setup_bytes),
                    "browser_download_url": "https://github.com/ErikPervious/apex-ai/releases/download/v1.2.0/ApexAI-Setup-1.2.0.exe",
                },
                {
                    "name": "release_manifest.json",
                    "size": 300,
                    "browser_download_url": "https://github.com/ErikPervious/apex-ai/releases/download/v1.2.0/release_manifest.json",
                },
            ],
        }

    def _fake_download(url: str, dest: Path, **_kwargs) -> Path:
        assert is_trusted_download_url(url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if url.endswith("release_manifest.json"):
            dest.write_text(json.dumps(signed_manifest), encoding="utf-8")
        else:
            dest.write_bytes(fake_setup_bytes)
        return dest

    monkeypatch.setattr("src.updater.updater._http_get_json", _fake_get_json)
    monkeypatch.setattr("src.updater.updater._download_file", _fake_download)

    res = check_for_updates(current_version=__version__)
    assert res.update_available is True
    assert res.release is not None
    assert res.release.version == "1.2.0"
    assert "Novo recurso X" in res.release.changelog

    # Download com assinatura valida -> sucesso!
    verified_exe = download_and_verify_update(
        res.release,
        dest_dir=tmp_path / "dl_ok",
        public_key_b64=pub_b64,
    )
    assert verified_exe.is_file()
    assert verify_file_integrity(verified_exe, setup_sha)

    # Se um atacante trocar os bytes do instalador durante download -> BLOQUEADO e deletado!
    def _fake_download_tampered(url: str, dest: Path, **_kwargs) -> Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if url.endswith("release_manifest.json"):
            dest.write_text(json.dumps(signed_manifest), encoding="utf-8")
        else:
            dest.write_bytes(b"TAMPERED_MALICIOUS_EXE")
        return dest

    monkeypatch.setattr("src.updater.updater._download_file", _fake_download_tampered)
    try:
        download_and_verify_update(
            res.release,
            dest_dir=tmp_path / "dl_bad",
            public_key_b64=pub_b64,
        )
        assert False, "Deveria ter bloqueado instalador adulterado!"
    except RuntimeError as exc:
        assert "SHA-256" in str(exc)
    assert not (tmp_path / "dl_bad" / "ApexAI-Setup-1.2.0.exe").exists()


def test_update_dialog_and_branding_assets_exist() -> None:
    qapp = QApplication.instance() or QApplication([])
    assert Path("assets/branding/apex_ai.ico").is_file()
    assert Path("assets/branding/apex_ai_logo.png").is_file()
    assert Path("assets/branding/apex_ai_banner.png").is_file()
    assert len(list(Path("assets/audio/help_demos").glob("*.mp3"))) == 11

    rel = ReleaseInfo(
        version="1.2.0",
        tag_name="v1.2.0",
        title="Apex AI v1.2.0",
        changelog="- Melhoria 1\n- Melhoria 2",
        release_url="https://github.com/ErikPervious/apex-ai/releases/tag/v1.2.0",
        installer_name="ApexAI-Setup-1.2.0.exe",
        installer_url="https://github.com/ErikPervious/apex-ai/releases/download/v1.2.0/ApexAI-Setup-1.2.0.exe",
        manifest_url="https://github.com/ErikPervious/apex-ai/releases/download/v1.2.0/release_manifest.json",
    )
    dlg = UpdateDialog(rel)
    qapp.processEvents()
    assert "v1.2.0" in dlg.windowTitle()
    assert dlg.btn_update.text() == "Atualizar Agora"
    assert "Melhoria 1" in dlg.txt_notes.toPlainText()
    dlg.close()


def test_perform_install_succeeds_even_when_cwd_is_inside_app_dir(tmp_path: Path, monkeypatch) -> None:
    import zipfile
    import scripts.installer_gui as ig

    install_dir = tmp_path / "ApexAI"
    app_dir = install_dir / "app"
    user_data = install_dir / "user_data"
    app_dir.mkdir(parents=True)
    user_data.mkdir(parents=True)

    # Simula instalacao anterior + .env do usuario
    (app_dir / "ApexAI.exe").write_bytes(b"OLD_EXE_V100")
    (app_dir / "old_leftover.dll").write_bytes(b"OLD_DLL")
    (user_data / ".env").write_text("GEMINI_API_KEY=keep_me\n", encoding="utf-8")

    # Monta bundle falso com payload zip + icone
    bundle_dir = tmp_path / "bundle"
    bundle_dir.mkdir()
    (bundle_dir / "payload_version.txt").write_text("1.0.2", encoding="utf-8")
    (bundle_dir / "apex_ai.ico").write_bytes(b"FAKE_ICO_DATA")
    with zipfile.ZipFile(bundle_dir / "apex_ai_payload.zip", "w") as zf:
        zf.writestr("ApexAI.exe", b"NEW_EXE_V102")
        zf.writestr("_internal/assets/branding/apex_ai.ico", b"FAKE_ICO_DATA")

    monkeypatch.setattr(ig, "_bundle_root", lambda: bundle_dir)
    monkeypatch.setattr(ig, "_register_uninstaller", lambda *args, **kwargs: None)

    orig_cwd = os.getcwd()
    try:
        # Reproduz exatamente o bug: instalador herdando CWD de dentro de app/
        os.chdir(app_dir)
        exe = ig.perform_install(
            install_dir,
            create_desktop=False,
            create_start_menu=False,
            create_mock_shortcut=False,
        )
    finally:
        os.chdir(orig_cwd)

    assert exe == app_dir / "ApexAI.exe"
    assert exe.read_bytes() == b"NEW_EXE_V102"
    assert not (app_dir / "old_leftover.dll").exists()
    assert not (install_dir / "app_staging").exists()
    assert not (install_dir / "app_old").exists()
    assert (install_dir / "apex_ai.ico").read_bytes() == b"FAKE_ICO_DATA"
    assert (user_data / ".env").read_text(encoding="utf-8") == "GEMINI_API_KEY=keep_me\n"

