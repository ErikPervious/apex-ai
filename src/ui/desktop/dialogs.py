from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.diagnostics.crash_reporter import CrashReport, DISCORD_INVITE_URL
from src.ui.desktop.assets import FONT_FAMILY
from src.version import get_resource_path

_BRANDING_BANNER = get_resource_path("assets", "branding", "banner_paddock47.jpg")


class _RoundedBannerWidget(QWidget):
    """Exibe o banner Paddock 47 com corte limpo e bordas superiores arredondadas."""

    def __init__(self, image_path: Path, height: int = 232, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pixmap = QPixmap(str(image_path)) if image_path.is_file() else QPixmap()
        self.setFixedHeight(height)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        w, h = float(self.width()), float(self.height())
        path = QPainterPath()
        r = 10.0
        path.moveTo(0.0, h)
        path.lineTo(0.0, r)
        path.quadTo(0.0, 0.0, r, 0.0)
        path.lineTo(w - r, 0.0)
        path.quadTo(w, 0.0, w, r)
        path.lineTo(w, h)
        path.closeSubpath()
        p.setClipPath(path)

        if not self._pixmap.isNull():
            scaled = self._pixmap.scaled(
                int(w),
                int(h),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            sx = max(0, (scaled.width() - int(w)) // 2)
            sy = max(0, (scaled.height() - int(h)) // 2)
            p.drawPixmap(0, 0, scaled, sx, sy, int(w), int(h))
        else:
            p.fillRect(QRectF(0, 0, w, h), QColor("#0c1410"))


class CrashReportDialog(QDialog):
    """Dialogo nativo amigavel para travamentos inesperados com botao de Issue pre-preenchida no GitHub."""

    def __init__(self, report: CrashReport, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.report = report
        self.setWindowTitle("Apex AI — Erro Inesperado")
        self.setMinimumWidth(580)
        self.setMaximumWidth(660)
        self.setStyleSheet(
            f"""
            QDialog {{ background: #101419; color: #eef3f8; font-family: '{FONT_FAMILY}'; }}
            QFrame#headerBar {{
                background: #2b1519; border: 1px solid #7f2934; border-radius: 8px;
            }}
            QFrame#summaryCard {{
                background: #151b23; border: 1px solid #263140; border-radius: 8px;
            }}
            QPlainTextEdit {{
                background: #0b0f14; color: #cbd5e1; border: 1px solid #263140;
                border-radius: 6px; padding: 8px; font-family: 'Consolas', 'Courier New', monospace;
                font-size: 11px;
            }}
            QPushButton {{
                background: #1f2936; color: #eef3f8; border: 1px solid #324052;
                border-radius: 6px; padding: 8px 14px; font-size: 12px; font-weight: 700;
            }}
            QPushButton:hover {{ background: #293647; border-color: #56c8ff; }}
            QPushButton#btnIssue {{
                background: #16794b; color: #ffffff; border: 1px solid #2fd675;
                padding: 9px 16px;
            }}
            QPushButton#btnIssue:hover {{ background: #1d965d; }}
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        header = QFrame()
        header.setObjectName("headerBar")
        h_lay = QVBoxLayout(header)
        h_lay.setContentsMargins(14, 12, 14, 12)
        h_lay.setSpacing(4)

        lbl_badge = QLabel("TRAVAMENTO INESPERADO DETECTADO")
        lbl_badge.setStyleSheet("color: #ff7b89; font-size: 10px; font-weight: 800; letter-spacing: 0.9px;")
        lbl_title = QLabel("Ops! O Apex AI encontrou um erro inesperado.")
        lbl_title.setStyleSheet("color: #ffffff; font-size: 16px; font-weight: 800;")
        lbl_desc = QLabel(
            "Você não precisa saber programação para reportar isso: clique no botão abaixo para abrir "
            "uma Issue no GitHub já com o título e os detalhes do erro preenchidos automaticamente."
        )
        lbl_desc.setWordWrap(True)
        lbl_desc.setStyleSheet("color: #d8c8cc; font-size: 12px;")
        h_lay.addWidget(lbl_badge)
        h_lay.addWidget(lbl_title)
        h_lay.addWidget(lbl_desc)
        root.addWidget(header)

        summary = QFrame()
        summary.setObjectName("summaryCard")
        s_lay = QVBoxLayout(summary)
        s_lay.setContentsMargins(12, 10, 12, 10)
        s_lay.setSpacing(4)

        lbl_err = QLabel(f"{report.exc_type}: {report.exc_message}")
        lbl_err.setWordWrap(True)
        lbl_err.setStyleSheet("color: #fbbf24; font-size: 12px; font-weight: 700;")
        lbl_meta = QLabel(f"Local: {report.location}   ·   Thread: {report.context}   ·   {report.timestamp}")
        lbl_meta.setStyleSheet("color: #95a4b8; font-size: 11px;")
        s_lay.addWidget(lbl_err)
        s_lay.addWidget(lbl_meta)
        if report.log_path is not None:
            lbl_log = QLabel(f"Log salvo localmente em: {report.log_path}")
            lbl_log.setStyleSheet("color: #7dd3fc; font-size: 10.5px;")
            s_lay.addWidget(lbl_log)
        root.addWidget(summary)

        lbl_det = QLabel("DETALHES TÉCNICOS (ENVIO SEGURO — SEM CHAVES OU NOME DE USUÁRIO)")
        lbl_det.setStyleSheet("color: #7b8ba0; font-size: 10px; font-weight: 800; letter-spacing: 0.6px;")
        root.addWidget(lbl_det)

        tb_box = QPlainTextEdit()
        tb_box.setReadOnly(True)
        tb_box.setPlainText(report.traceback_text)
        tb_box.setFixedHeight(145)
        root.addWidget(tb_box)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_issue = QPushButton("Abrir Issue no GitHub (pré-preenchida)")
        self.btn_issue.setObjectName("btnIssue")
        self.btn_issue.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_issue.clicked.connect(self._open_issue)
        btn_row.addWidget(self.btn_issue)

        self.btn_copy = QPushButton("Copiar Relatório")
        self.btn_copy.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy.clicked.connect(self._copy_report)
        btn_row.addWidget(self.btn_copy)

        btn_row.addStretch()

        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)

        root.addLayout(btn_row)

    def _open_issue(self) -> None:
        QDesktopServices.openUrl(QUrl(self.report.issue_url))

    def _copy_report(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(f"{self.report.issue_title}\n\n{self.report.issue_body}")
        self.btn_copy.setText("Copiado!")
        QTimer.singleShot(1400, lambda: self.btn_copy.setText("Copiar Relatório"))


class DiscordWelcomeDialog(QDialog):
    """Card inicial de boas-vindas convidando para o Discord oficial do Paddock 47."""

    def __init__(
        self,
        parent: QWidget | None = None,
        banner_path: Path | None = None,
        invite_url: str = DISCORD_INVITE_URL,
    ) -> None:
        super().__init__(parent)
        self._invite_url = invite_url
        self.setWindowTitle("Bem-vindo ao Apex AI — Comunidade Paddock 47")
        self.setFixedWidth(560)
        self.setStyleSheet(
            f"""
            QDialog {{ background: #0e1318; color: #eef3f8; font-family: '{FONT_FAMILY}'; }}
            QFrame#cardShell {{
                background: #131a21; border: 1px solid #22352c; border-radius: 11px;
            }}
            QLabel#pillTag {{
                background: #102a1d; color: #4ade80; border: 1px solid #1f6b43;
                border-radius: 10px; padding: 3px 10px; font-size: 10px; font-weight: 800; letter-spacing: 0.7px;
            }}
            QLabel.chip {{
                background: #18222c; color: #cfe0ee; border: 1px solid #283645;
                border-radius: 6px; padding: 6px 8px; font-size: 11px; font-weight: 700;
            }}
            QCheckBox {{ color: #a9bacd; font-size: 11.5px; spacing: 8px; }}
            QCheckBox::indicator {{
                width: 15px; height: 15px; border: 1.5px solid #44586e;
                border-radius: 4px; background: #0f151c;
            }}
            QCheckBox::indicator:checked {{
                background: #16a34a; border-color: #4ade80;
            }}
            QPushButton {{
                background-color: #1c2530; color: #dce6f2; border: 1px solid #2e3c4d;
                border-radius: 7px; padding: 9px 14px; font-size: 12px; font-weight: 700;
            }}
            QPushButton:hover {{ background-color: #263241; border-color: #4b617a; }}
            """
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)

        shell = QFrame()
        shell.setObjectName("cardShell")
        lay = QVBoxLayout(shell)
        lay.setContentsMargins(0, 0, 0, 16)
        lay.setSpacing(0)

        banner = _RoundedBannerWidget(banner_path or _BRANDING_BANNER, height=232)
        lay.addWidget(banner)

        content = QWidget()
        content.setStyleSheet("background: transparent;")
        c_lay = QVBoxLayout(content)
        c_lay.setContentsMargins(20, 16, 20, 0)
        c_lay.setSpacing(11)

        tag_row = QHBoxLayout()
        tag = QLabel("COMUNIDADE OFICIAL · PADDOCK 47")
        tag.setObjectName("pillTag")
        tag_row.addWidget(tag)
        tag_row.addStretch()
        lbl_url = QLabel("discord.gg/dFawEuKMbr")
        lbl_url.setStyleSheet("color: #6ee7b7; font-size: 11px; font-weight: 700;")
        tag_row.addWidget(lbl_url)
        c_lay.addLayout(tag_row)

        lbl_h1 = QLabel("Entre no nosso Discord de corridas!")
        lbl_h1.setStyleSheet("color: #ffffff; font-size: 18px; font-weight: 800;")
        c_lay.addWidget(lbl_h1)

        lbl_body = QLabel(
            "O Apex AI faz parte da comunidade brasileira Paddock 47. Cole lá para tirar dúvidas, "
            "acompanhar novas versões do engenheiro, trocar setups, postar clips e correr junto no iRacing e outros sims."
        )
        lbl_body.setWordWrap(True)
        lbl_body.setStyleSheet("color: #b4c3d4; font-size: 12.5px; line-height: 1.35;")
        c_lay.addWidget(lbl_body)

        chips_row = QHBoxLayout()
        chips_row.setSpacing(8)
        for text in ("Suporte & Novidades", "Setups & Telemetria", "Lobbies & Boxes de Voz"):
            chip = QLabel(text)
            chip.setProperty("class", "chip")
            chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            chips_row.addWidget(chip, 1)
        c_lay.addLayout(chips_row)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.setContentsMargins(0, 4, 0, 2)

        self.btn_join = QPushButton("Entrar no Discord — Paddock 47")
        self.btn_join.setObjectName("btnDiscord")
        self.btn_join.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_join.setStyleSheet(
            "QPushButton { background-color: #16804b; color: #ffffff; border: 1px solid #4ade80; "
            "border-radius: 7px; padding: 10px 16px; font-size: 12.5px; font-weight: 800; }"
            "QPushButton:hover { background-color: #1ca05d; }"
        )
        self.btn_join.clicked.connect(self._join_discord)
        btn_row.addWidget(self.btn_join, 3)

        self.btn_later = QPushButton("Continuar para o app")
        self.btn_later.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_later.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_later, 2)
        c_lay.addLayout(btn_row)

        self.chk_dont_show = QCheckBox("Não mostrar novamente ao abrir o Apex AI")
        c_lay.addWidget(self.chk_dont_show)

        lay.addWidget(content)
        outer.addWidget(shell)

    @property
    def dont_show_again(self) -> bool:
        return self.chk_dont_show.isChecked()

    def _join_discord(self) -> None:
        QDesktopServices.openUrl(QUrl(self._invite_url))
        self.accept()
