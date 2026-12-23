from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import threading

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from src.ui.desktop.assets import FONT_FAMILY, load_app_fonts
from src.updater.updater import ReleaseInfo, download_and_verify_update, launch_verified_installer
from src.version import __version__, get_resource_path


class UpdateDialog(QDialog):
    """Notifica sobre nova versao, exibe 'O que ha de novo' e baixa/verifica/instala automaticamente."""

    _progress_signal = Signal(int, int)
    _stage_signal = Signal(str)
    _done_signal = Signal(object)
    _error_signal = Signal(str)

    def __init__(
        self,
        release: ReleaseInfo,
        *,
        on_ready_to_restart: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.release = release
        self._on_ready_to_restart = on_ready_to_restart
        self._downloading = False

        self._progress_signal.connect(self._on_progress)
        self._stage_signal.connect(self._on_stage)
        self._done_signal.connect(self._on_download_done)
        self._error_signal.connect(self._on_download_error)

        fam = load_app_fonts()
        ico_path = get_resource_path("assets", "branding", "apex_ai.ico")
        if ico_path.is_file():
            self.setWindowIcon(QIcon(str(ico_path)))

        self.setWindowTitle(f"Atualização Disponível — Apex AI v{release.version}")
        self.setFixedWidth(580)
        self.setStyleSheet(
            f"""
            QDialog {{ background: #10151c; color: #eef3f8; font-family: '{fam}', '{FONT_FAMILY}', 'Segoe UI'; }}
            QFrame#verCard {{
                background: #141d29; border: 1px solid #2b6a94; border-radius: 9px;
            }}
            QTextBrowser {{
                background: #0c1117; color: #d8e3f0; border: 1px solid #243142;
                border-radius: 7px; padding: 10px; font-size: 12px;
            }}
            QProgressBar {{
                background: #141c26; color: #eef3f8; border: 1px solid #283648;
                border-radius: 6px; text-align: center; height: 22px; font-size: 11px; font-weight: 700;
            }}
            QProgressBar::chunk {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #13689c, stop:1 #2fd675);
                border-radius: 5px;
            }}
            QPushButton {{
                background: #1d2734; color: #eef3f8; border: 1px solid #2f3e52;
                border-radius: 6px; padding: 8px 14px; font-size: 12px; font-weight: 700;
            }}
            QPushButton:hover {{ background: #273547; border-color: #56c8ff; }}
            QPushButton#btnUpdate {{
                background: #16794b; color: #ffffff; border: 1px solid #2fd675;
                padding: 9px 18px; font-weight: 800;
            }}
            QPushButton#btnUpdate:hover {{ background: #1d965d; }}
            QPushButton#btnUpdate:disabled {{ background: #1b2822; color: #6c8075; border-color: #25382e; }}
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        # Cabecalho com logo e versao
        top_card = QFrame()
        top_card.setObjectName("verCard")
        tl = QHBoxLayout(top_card)
        tl.setContentsMargins(14, 12, 14, 12)
        tl.setSpacing(12)

        logo_lbl = QLabel()
        logo_path = get_resource_path("assets", "branding", "apex_ai_logo.png")
        if logo_path.is_file():
            pix = QPixmap(str(logo_path)).scaled(
                54,
                54,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            logo_lbl.setPixmap(pix)
        logo_lbl.setStyleSheet("border: none; background: transparent;")
        tl.addWidget(logo_lbl)

        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        lbl_badge = QLabel("NOVA VERSÃO OFICIAL DISPONÍVEL")
        lbl_badge.setStyleSheet("color: #4ade80; font-size: 10px; font-weight: 900; letter-spacing: 0.9px; border: none;")
        lbl_title = QLabel(f"Apex AI v{__version__}  →  v{release.version}")
        lbl_title.setStyleSheet("color: #ffffff; font-size: 17px; font-weight: 900; border: none;")
        lbl_sec = QLabel("Verificação criptográfica Ed25519 + SHA-256 ativa antes da instalação.")
        lbl_sec.setStyleSheet("color: #7dd3fc; font-size: 11px; font-weight: 600; border: none;")
        title_col.addWidget(lbl_badge)
        title_col.addWidget(lbl_title)
        title_col.addWidget(lbl_sec)
        tl.addLayout(title_col, 1)
        root.addWidget(top_card)

        lbl_whats_new = QLabel("O QUE HÁ DE NOVO NESTA VERSÃO")
        lbl_whats_new.setStyleSheet("color: #56c8ff; font-size: 10.5px; font-weight: 900; letter-spacing: 0.8px;")
        root.addWidget(lbl_whats_new)

        self.txt_notes = QTextBrowser()
        self.txt_notes.setOpenExternalLinks(True)
        self.txt_notes.setMarkdown(release.changelog or "Melhorias gerais e correções de bugs.")
        self.txt_notes.setFixedHeight(190)
        root.addWidget(self.txt_notes)

        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet("color: #9bb0c7; font-size: 11.5px; font-weight: 700;")
        self.lbl_status.setVisible(False)
        root.addWidget(self.lbl_status)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        root.addWidget(self.progress)

        btns = QHBoxLayout()
        btns.setSpacing(8)

        self.btn_github = QPushButton("Ver no GitHub")
        self.btn_github.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_github.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(release.release_url)))
        btns.addWidget(self.btn_github)

        btns.addStretch()

        self.btn_later = QPushButton("Depois")
        self.btn_later.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_later.clicked.connect(self.reject)
        btns.addWidget(self.btn_later)

        can_auto = bool(release.installer_url and release.manifest_url)
        self.btn_update = QPushButton("Atualizar Agora" if can_auto else "Baixar no GitHub")
        self.btn_update.setObjectName("btnUpdate")
        self.btn_update.setCursor(Qt.CursorShape.PointingHandCursor)
        if can_auto:
            self.btn_update.clicked.connect(self._start_auto_update)
        else:
            self.btn_update.clicked.connect(lambda: (QDesktopServices.openUrl(QUrl(release.release_url)), self.accept()))
        btns.addWidget(self.btn_update)
        root.addLayout(btns)

    def _start_auto_update(self) -> None:
        if self._downloading:
            return
        self._downloading = True
        self.btn_update.setEnabled(False)
        self.btn_later.setEnabled(False)
        self.lbl_status.setVisible(True)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)  # indeterminado enquanto baixa manifesto

        def _worker() -> None:
            try:
                installer = download_and_verify_update(
                    self.release,
                    on_progress=lambda done, total: self._progress_signal.emit(done, total),
                    on_stage=lambda msg: self._stage_signal.emit(msg),
                )
                self._done_signal.emit(installer)
            except Exception as exc:
                self._error_signal.emit(str(exc))

        threading.Thread(target=_worker, name="ApexAIUpdater", daemon=True).start()

    def _on_stage(self, msg: str) -> None:
        self.lbl_status.setText(msg)
        self.lbl_status.setStyleSheet("color: #7dd3fc; font-size: 11.5px; font-weight: 700;")

    def _on_progress(self, downloaded: int, total: int) -> None:
        if total > 0:
            self.progress.setRange(0, 100)
            pct = min(100, int(downloaded * 100 / total))
            self.progress.setValue(pct)
            mb_d = downloaded / (1024 * 1024)
            mb_t = total / (1024 * 1024)
            self.progress.setFormat(f"{pct}%  ({mb_d:.1f} / {mb_t:.1f} MB)")

    def _on_download_done(self, installer_obj: object) -> None:
        installer_path = installer_obj if isinstance(installer_obj, Path) else Path(str(installer_obj))
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self.progress.setFormat("100% — Integridade verificada!")
        self.lbl_status.setText("Assinatura Ed25519 + SHA-256 confirmada! Iniciando atualização automática...")
        self.lbl_status.setStyleSheet("color: #4ade80; font-size: 11.5px; font-weight: 800;")
        try:
            launch_verified_installer(installer_path)
            self.accept()
            if self._on_ready_to_restart is not None:
                self._on_ready_to_restart()
        except Exception as exc:
            self._on_download_error(f"Falha ao iniciar o instalador: {exc}")

    def _on_download_error(self, msg: str) -> None:
        self._downloading = False
        self.btn_update.setEnabled(True)
        self.btn_later.setEnabled(True)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.lbl_status.setText(f"⚠ {msg}")
        self.lbl_status.setStyleSheet("color: #fca5a5; font-size: 11.5px; font-weight: 800;")
