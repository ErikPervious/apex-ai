from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
import pytest
import yaml

from src.ai.env_config import mask_api_key, save_gemini_api_key
from src.main import RaceEngineerApp
from src.telemetry.monitor import load_settings
from src.ui.desktop.help_dialog import HelpGuideDialog
from src.ui.desktop.settings_dialog import SettingsDialog
from src.ui.desktop.window import PitWallWindow


def test_save_gemini_api_key_creates_updates_and_clears_env(tmp_path: Path, monkeypatch) -> None:
    env_file = tmp_path / ".env"
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    # 1) Cria .env do zero quando nao existe
    saved = save_gemini_api_key('  "AIzaTestKey123456789"  ', env_file)
    assert saved == "AIzaTestKey123456789"
    assert env_file.exists()
    assert "GEMINI_API_KEY=AIzaTestKey123456789" in env_file.read_text(encoding="utf-8")
    assert os.environ.get("GEMINI_API_KEY") == "AIzaTestKey123456789"
    assert mask_api_key(saved) == "AIza••••6789"

    # 2) Atualiza chave preservando comentarios e outras variaveis
    env_file.write_text("# Meu comentario\nOUTRA_VAR=abc\nGEMINI_API_KEY=antiga\n", encoding="utf-8")
    save_gemini_api_key("AIzaNovaChave9876", env_file)
    content = env_file.read_text(encoding="utf-8")
    assert "# Meu comentario" in content
    assert "OUTRA_VAR=abc" in content
    assert "GEMINI_API_KEY=AIzaNovaChave9876" in content
    assert "GEMINI_API_KEY=antiga" not in content

    # 3) Limpar chave volta para modo offline sem apagar outras variaveis
    cleared = save_gemini_api_key("", env_file)
    assert cleared == ""
    assert "OUTRA_VAR=abc" in env_file.read_text(encoding="utf-8")
    assert "GEMINI_API_KEY=" in env_file.read_text(encoding="utf-8")
    assert "GEMINI_API_KEY" not in os.environ


def test_offline_banner_and_settings_dialog_api_key_flow(tmp_path: Path, monkeypatch) -> None:
    qapp = QApplication.instance() or QApplication([])
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    cfg = load_settings(Path("config/settings.yaml"))
    cfg["ui"] = {"show_discord_card": False}
    cfg["obs"] = {"enabled": False, "port": 14799}
    tmp_cfg = tmp_path / "settings.yaml"
    tmp_env = tmp_path / ".env"

    app = RaceEngineerApp(
        cfg,
        config_path=tmp_cfg,
        env_path=tmp_env,
        mode="mock",
        dry_run_audio=True,
        enable_voice=False,
    )
    # Garante inicio sem chave (modo offline)
    app.strategist.set_api_key("")

    win = PitWallWindow(app)
    win.show()
    qapp.processEvents()

    # 1) Sem chave -> banner de modo offline deve aparecer
    assert win._offline_ai_banner.isVisible() is True

    # 2) Usuario cola chave na SettingsDialog e salva -> grava no .env, ativa IA e oculta banner
    dlg = SettingsDialog(app, parent=win, focus_api_key=True)
    assert dlg.ed_api_key.text() == ""
    dlg.ed_api_key.setText("AIzaMinhaChaveTeste0047")
    dlg._on_api_key_edited("AIzaMinhaChaveTeste0047")
    dlg._save()
    win._sync_ai_banner()
    qapp.processEvents()

    assert app.strategist.is_configured is True
    assert win._offline_ai_banner.isVisible() is False
    assert "GEMINI_API_KEY=AIzaMinhaChaveTeste0047" in tmp_env.read_text(encoding="utf-8")

    # Seguranca: chave NUNCA pode vazar para settings.yaml!
    saved_yaml = yaml.safe_load(tmp_cfg.read_text(encoding="utf-8"))
    assert "AIzaMinhaChaveTeste0047" not in yaml.safe_dump(saved_yaml)

    # 3) Ao reabrir SettingsDialog (ex: gravando video/live), chave real NAO aparece em texto aberto
    #    e salvar outras configuracoes sem mexer no campo preserva a chave existente
    dlg2 = SettingsDialog(app, parent=win)
    assert dlg2.ed_api_key.text() == ""
    assert "AIza••••0047" in dlg2.ed_api_key.placeholderText()
    dlg2.chk_radio.setChecked(not dlg2.chk_radio.isChecked())
    dlg2._save()
    assert app.strategist.is_configured is True
    assert app.strategist.get_api_key_masked() == "AIza••••0047"

    # 4) Remover chave nas Configuracoes volta para modo offline e reexibe banner
    dlg3 = SettingsDialog(app, parent=win)
    dlg3._clear_api_key()
    dlg3._save()
    win._offline_banner_dismissed = False
    win._sync_ai_banner()
    qapp.processEvents()
    assert app.strategist.is_configured is False
    assert win._offline_ai_banner.isVisible() is True

    win.close()
    app.stop()


def test_bat_launcher_crlf_and_python_download_guidance() -> None:
    bat_bytes = Path("abrir_engenheiro.bat").read_bytes()
    assert b"\r\n" in bat_bytes
    assert b"\n" not in bat_bytes.replace(b"\r\n", b"")
    text = bat_bytes.decode("utf-8")
    assert "https://www.python.org/downloads/windows/" in text
    assert "Add python.exe to PATH" in text


@pytest.mark.skipif(sys.platform != "win32", reason="launcher .bat so existe no Windows")
@pytest.mark.parametrize("has_env", [True, False])
def test_bat_launcher_runs_until_the_app_starts(tmp_path: Path, has_env: bool) -> None:
    """Executa o .bat de verdade: um ')' sem escape dentro de um bloco if derruba o cmd antes de abrir o app."""
    for name in ("abrir_engenheiro.bat", "abrir_engenheiro_mock.bat"):
        shutil.copy(name, tmp_path / name)
    for rel in ("src/__init__.py", "config/settings.yaml", "requirements.txt"):
        (tmp_path / rel).parent.mkdir(exist_ok=True)
        (tmp_path / rel).write_text("", encoding="utf-8")
    (tmp_path / "src/preflight.py").write_text("", encoding="utf-8")
    (tmp_path / "src/main.py").write_text("import sys; print('APP', *sys.argv[1:])", encoding="utf-8")
    if has_env:
        (tmp_path / ".env").write_text("", encoding="utf-8")
    venv.create(tmp_path / ".venv", with_pip=False)

    result = subprocess.run(
        ["cmd.exe", "/d", "/c", str(tmp_path / "abrir_engenheiro_mock.bat")],
        cwd=tmp_path,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )

    output = result.stdout.decode("utf-8", errors="replace")
    assert result.returncode == 0, output + result.stderr.decode("utf-8", errors="replace")
    assert "APP --mode mock" in output
    assert ("Ollama local - em Configuracoes!" in output) is not has_env


def test_help_guide_dialog_pages_images_and_audio_demos(tmp_path: Path, monkeypatch) -> None:
    qapp = QApplication.instance() or QApplication([])
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    cfg = load_settings(Path("config/settings.yaml"))
    cfg["ui"] = {"show_discord_card": False}
    cfg["obs"] = {"enabled": False, "port": 14797}
    app = RaceEngineerApp(
        cfg,
        config_path=tmp_path / "settings.yaml",
        env_path=tmp_path / ".env",
        mode="mock",
        dry_run_audio=True,
        enable_voice=False,
    )
    app.strategist.set_api_key("")
    app.audio.start()

    try:
        win = PitWallWindow(app)
        assert win._btn_help.text() == "Ajuda ?"

        opened_api = {"called": False}
        dlg = HelpGuideDialog(
            app,
            on_open_api_settings=lambda: opened_api.__setitem__("called", True),
            parent=win,
        )
        qapp.processEvents()

        # 5 paginas navegaveis
        assert dlg._pages.count() == 5
        assert len(dlg._nav_buttons) == 5
        for idx in range(5):
            dlg._select_page(idx)
            assert dlg._pages.currentIndex() == idx

        # Todas as imagens reais de documentacao carregaram com sucesso
        assert len(dlg._image_cards) >= 6
        assert all(card.image_loaded for card in dlg._image_cards)

        # Botoes de exemplo com som existem e reproduzem no AudioPlayer sem erro
        assert len(dlg._audio_buttons) >= 8
        ok = dlg.play_audio_sample("Rádio checado, piloto! Teste de áudio da ajuda.")
        assert ok is True
        assert "Tocando no rádio" in dlg._lbl_audio_status.text()
        assert app.audio.wait_until_idle(timeout=5.0)

        # Status sincroniza ao ativar IA
        assert "Modo Offline" in dlg._lbl_side_status.text()
        app.strategist.set_api_key("AIzaHelpDialogTest12345")
        dlg.refresh_ai_status()
        assert "IA Gemini ATIVA" in dlg._lbl_side_status.text()

        # Botao de configurar chave API dispara callback
        dlg._trigger_api_settings()
        assert opened_api["called"] is True

        dlg.close()
        win.close()
    finally:
        app.stop()

