from __future__ import annotations

from collections.abc import Callable
import io
import itertools
from pathlib import Path
from typing import TYPE_CHECKING

try:
    import av
except ImportError:  # pragma: no cover
    av = None

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from src.ai.env_config import GEMINI_STUDIO_URL
from src.audio.alerts import AlertPriority
from src.diagnostics.crash_reporter import DISCORD_INVITE_URL
from src.ui.desktop.assets import FONT_FAMILY, load_app_fonts
from src.updater.integrity import IntegrityStatus, verify_self_integrity
from src.version import __version__, get_resource_path

if TYPE_CHECKING:
    from src.main import RaceEngineerApp

_DOCS_IMG_DIR = get_resource_path("docs", "images")
_HELP_AUDIO_DIR = get_resource_path("assets", "audio", "help_demos")
_BANNER_PADDOCK = get_resource_path("assets", "branding", "banner_paddock47.jpg")
_BANNER_APEX = get_resource_path("assets", "branding", "apex_ai_banner.png")


def _decode_mp3_file_to_pcm(mp3_path: Path, sample_rate: int = 24000) -> bytes:
    if av is None or not mp3_path.is_file():
        return b""
    container = av.open(io.BytesIO(mp3_path.read_bytes()), format="mp3")
    resampler = av.AudioResampler(format="s16", layout="mono", rate=sample_rate)
    parts: list[bytes] = []
    for frame in container.decode(audio=0):
        for rframe in resampler.resample(frame):
            parts.append(rframe.to_ndarray().tobytes())
    return b"".join(parts)


class _ImagePreviewCard(QFrame):
    """Card visual para exibir prints reais do HUD, overlays ou configuracoes com legenda."""

    def __init__(
        self,
        title: str,
        caption: str,
        image_path: Path,
        max_width: int = 680,
        max_height: int = 340,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.image_loaded = False
        self.setObjectName("imgCard")
        self.setStyleSheet(
            "QFrame#imgCard { background: #131922; border: 1px solid #263344; border-radius: 9px; }"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(6)

        lbl_title = QLabel(title)
        lbl_title.setStyleSheet("color: #eef3f8; font-size: 12px; font-weight: 800; border: none;")
        lay.addWidget(lbl_title)

        img_lbl = QLabel()
        img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        img_lbl.setStyleSheet(
            "background: #0b0f14; border: 1px solid #1f2a38; border-radius: 6px; padding: 4px;"
        )
        pix = QPixmap(str(image_path)) if image_path.is_file() else QPixmap()
        if not pix.isNull():
            scaled = pix.scaled(
                max_width,
                max_height,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            img_lbl.setPixmap(scaled)
            self.image_loaded = True
        else:
            img_lbl.setText(f"[Imagem indisponível: {image_path.name}]")
            img_lbl.setStyleSheet("color: #64748b; padding: 18px; background: #0b0f14; border-radius: 6px;")
        lay.addWidget(img_lbl)

        if caption:
            lbl_cap = QLabel(caption)
            lbl_cap.setWordWrap(True)
            lbl_cap.setStyleSheet("color: #95a4b8; font-size: 11px; border: none;")
            lay.addWidget(lbl_cap)


class HelpGuideDialog(QDialog):
    """Guia visual interativo e sonoro (estilo documentacao) do Apex AI."""

    def __init__(
        self,
        app: RaceEngineerApp,
        on_open_api_settings: Callable[[], None] | None = None,
        on_check_updates: Callable[[], str] | None = None,
        integrity_status: IntegrityStatus | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.app = app
        self._on_open_api_settings = on_open_api_settings
        self._on_check_updates = on_check_updates
        self._integrity_status = integrity_status or verify_self_integrity()
        self._demo_seq = itertools.count(1)
        self._nav_buttons: list[QPushButton] = []
        self._image_cards: list[_ImagePreviewCard] = []
        self._audio_buttons: list[QPushButton] = []
        fam = load_app_fonts()
        ico_path = get_resource_path("assets", "branding", "apex_ai.ico")
        if ico_path.is_file():
            self.setWindowIcon(QIcon(str(ico_path)))

        self.setWindowTitle(f"Ajuda & Manual Interativo — Apex AI v{__version__}")
        self.resize(1060, 750)
        self.setMinimumSize(900, 620)
        self.setStyleSheet(
            f"""
            QDialog {{ background: #0e1319; color: #eef3f8; font-family: '{fam}', '{FONT_FAMILY}', 'Segoe UI'; }}
            QFrame#sidebar {{
                background: #121821; border-right: 1px solid #243040;
            }}
            QFrame#footerBar {{
                background: #121821; border-top: 1px solid #243040;
            }}
            QScrollArea {{ border: none; background: transparent; }}
            QPushButton {{
                background: #1d2734; color: #eef3f8; border: 1px solid #2f3e52;
                border-radius: 6px; padding: 7px 13px; font-size: 11.5px; font-weight: 700;
            }}
            QPushButton:hover {{ background: #273547; border-color: #56c8ff; }}
            QPushButton.audioBtn {{
                background: #153447; color: #7dd3fc; border: 1px solid #2b6a94;
                border-radius: 6px; padding: 5px 11px; font-size: 11px; font-weight: 800;
            }}
            QPushButton.audioBtn:hover {{ background: #1c4761; border-color: #56c8ff; color: #ffffff; }}
            QPushButton.ctaPrimary {{
                background: #13689c; color: #ffffff; border: 1px solid #38bdf8;
                border-radius: 6px; padding: 8px 14px; font-size: 11.5px; font-weight: 800;
            }}
            QPushButton.ctaPrimary:hover {{ background: #197cb8; }}
            QPushButton.ctaAmber {{
                background: #d97706; color: #0e1217; border: none;
                border-radius: 6px; padding: 8px 14px; font-size: 11.5px; font-weight: 800;
            }}
            QPushButton.ctaAmber:hover {{ background: #f59e0b; }}
            QPushButton.ctaGreen {{
                background: #16794b; color: #ffffff; border: 1px solid #2fd675;
                border-radius: 6px; padding: 8px 14px; font-size: 11.5px; font-weight: 800;
            }}
            QPushButton.ctaGreen:hover {{ background: #1d965d; }}
            """
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body_row = QHBoxLayout()
        body_row.setContentsMargins(0, 0, 0, 0)
        body_row.setSpacing(0)

        body_row.addWidget(self._build_sidebar())

        self._pages = QStackedWidget()
        self._pages.setStyleSheet("background: #0e1319;")
        self._pages.addWidget(self._wrap_scroll(self._build_page_overview()))
        self._pages.addWidget(self._wrap_scroll(self._build_page_offline()))
        self._pages.addWidget(self._wrap_scroll(self._build_page_with_ai()))
        self._pages.addWidget(self._wrap_scroll(self._build_page_voice_obs()))
        self._pages.addWidget(self._wrap_scroll(self._build_page_quickstart()))
        body_row.addWidget(self._pages, 1)

        outer.addLayout(body_row, 1)
        outer.addWidget(self._build_footer())

        self._select_page(0)
        self.refresh_ai_status()

    # ---------- Estrutura geral ----------

    def _build_sidebar(self) -> QFrame:
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(226)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(14, 18, 14, 16)
        lay.setSpacing(6)

        lbl_brand = QLabel(f"APEX AI  v{__version__}")
        lbl_brand.setStyleSheet("color: #56c8ff; font-size: 15px; font-weight: 900; letter-spacing: 1px;")
        lbl_sub = QLabel("Manual Interativo do Piloto")
        lbl_sub.setStyleSheet("color: #8fa0b5; font-size: 11px; font-weight: 600; margin-bottom: 6px;")
        lay.addWidget(lbl_brand)
        lay.addWidget(lbl_sub)

        self._lbl_side_status = QLabel()
        self._lbl_side_status.setWordWrap(True)
        lay.addWidget(self._lbl_side_status)
        lay.addSpacing(8)

        nav_items = (
            ("1. Visão Geral", "O que é e como funciona"),
            ("2. Sem IA (Offline)", "Grátis · 0 ms · Box e Overlays"),
            ("3. Com IA (Gemini)", "Estratégia e conversa livre"),
            ("4. Voz, Volante && OBS", "Wake Word, PTT e Live"),
            ("5. Guia Rápido && Discord", "Checklist e Paddock 47"),
        )
        for idx, (title, sub) in enumerate(nav_items):
            btn = QPushButton(f"{title}\n{sub}")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, i=idx: self._select_page(i))
            self._nav_buttons.append(btn)
            lay.addWidget(btn)

        lay.addStretch()

        if self._on_check_updates is not None:
            self._btn_check_upd = QPushButton("Verificar Atualizações")
            self._btn_check_upd.setCursor(Qt.CursorShape.PointingHandCursor)
            self._btn_check_upd.clicked.connect(self._run_manual_update_check)
            lay.addWidget(self._btn_check_upd)

        ver_ok = self._integrity_status.verified
        tip_card = QFrame()
        tip_card.setStyleSheet(
            f"QFrame {{ background: {'#16202d' if ver_ok else '#301418'}; "
            f"border: 1px solid {'#26364a' if ver_ok else '#b91c1c'}; border-radius: 8px; }}"
        )
        tl = QVBoxLayout(tip_card)
        tl.setContentsMargins(10, 9, 10, 9)
        tl.setSpacing(4)
        t1 = QLabel("INTEGRIDADE & ATALHO" if ver_ok else "ALERTA DE INTEGRIDADE")
        t1.setStyleSheet(
            f"color: {'#4ade80' if ver_ok else '#fca5a5'}; font-size: 9.5px; font-weight: 800; letter-spacing: 0.7px; border: none;"
        )
        t2 = QLabel(f"{self._integrity_status.detail}\nAtalho: F1 abre esta Ajuda.")
        t2.setWordWrap(True)
        t2.setStyleSheet("color: #b7c6d8; font-size: 10px; border: none;")
        tl.addWidget(t1)
        tl.addWidget(t2)
        lay.addWidget(tip_card)
        return side

    def _run_manual_update_check(self) -> None:
        if self._on_check_updates is None:
            return
        self._btn_check_upd.setEnabled(False)
        self._btn_check_upd.setText("Verificando...")
        self._lbl_audio_status.setText("Consultando GitHub Releases oficial...")
        try:
            msg = self._on_check_updates()
            self._lbl_audio_status.setText(msg)
        finally:
            self._btn_check_upd.setEnabled(True)
            self._btn_check_upd.setText("Verificar Atualizações")

    def _build_footer(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("footerBar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 10, 16, 10)
        lay.setSpacing(10)

        self._lbl_audio_status = QLabel("🔊 Clique em qualquer botão 'Ouvir' para escutar exemplos reais na voz do engenheiro.")
        self._lbl_audio_status.setStyleSheet("color: #9bb0c7; font-size: 11px; font-weight: 600;")
        lay.addWidget(self._lbl_audio_status, 1)

        self._btn_footer_api = QPushButton("Configurar Chave API")
        self._btn_footer_api.setProperty("class", "ctaAmber")
        self._btn_footer_api.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_footer_api.clicked.connect(self._trigger_api_settings)
        lay.addWidget(self._btn_footer_api)

        btn_close = QPushButton("Fechar")
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.clicked.connect(self.accept)
        lay.addWidget(btn_close)
        return bar

    @staticmethod
    def _wrap_scroll(content: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        return scroll

    def _select_page(self, index: int) -> None:
        self._pages.setCurrentIndex(index)
        for i, btn in enumerate(self._nav_buttons):
            if i == index:
                btn.setStyleSheet(
                    "QPushButton { background: #14354c; color: #ffffff; border: 1px solid #38bdf8; "
                    "border-radius: 7px; padding: 9px 10px; text-align: left; font-size: 11.5px; font-weight: 800; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background: #161d27; color: #9fb0c4; border: 1px solid #243040; "
                    "border-radius: 7px; padding: 9px 10px; text-align: left; font-size: 11.5px; font-weight: 700; }"
                    "QPushButton:hover { background: #1d2735; color: #eef3f8; border-color: #3d526b; }"
                )

    def refresh_ai_status(self) -> None:
        configured = self.app.strategist.is_configured
        if configured:
            masked = self.app.strategist.get_api_key_masked()
            self._lbl_side_status.setText(f"● IA Gemini ATIVA\nChave {masked}")
            self._lbl_side_status.setStyleSheet(
                "background: #112a1f; color: #4ade80; border: 1px solid #22874f; "
                "border-radius: 7px; padding: 7px 9px; font-size: 10.5px; font-weight: 800;"
            )
            self._btn_footer_api.setText("Gerenciar Chave API")
            self._btn_footer_api.setStyleSheet(
                "background: #1f2936; color: #eef3f8; border: 1px solid #324052; "
                "border-radius: 6px; padding: 8px 14px; font-size: 11.5px; font-weight: 700;"
            )
        else:
            self._lbl_side_status.setText("○ Modo Offline Ativo\nSem chave Gemini API")
            self._lbl_side_status.setStyleSheet(
                "background: #291e0e; color: #fbbf24; border: 1px solid #b45309; "
                "border-radius: 7px; padding: 7px 9px; font-size: 10.5px; font-weight: 800;"
            )
            self._btn_footer_api.setText("Configurar Chave API")
            self._btn_footer_api.setStyleSheet(
                "background: #d97706; color: #0e1217; border: none; "
                "border-radius: 6px; padding: 8px 14px; font-size: 11.5px; font-weight: 800;"
            )

    def _trigger_api_settings(self) -> None:
        if self._on_open_api_settings is not None:
            self._on_open_api_settings()
            self.refresh_ai_status()

    # ---------- Helpers visuais de documento ----------

    @staticmethod
    def _page_container() -> tuple[QWidget, QVBoxLayout]:
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(24, 20, 24, 24)
        lay.setSpacing(14)
        return w, lay

    @staticmethod
    def _hero_header(badge: str, badge_color: str, title: str, subtitle: str) -> QFrame:
        box = QFrame()
        box.setStyleSheet(
            "QFrame { background: #141c26; border: 1px solid #263446; border-radius: 10px; }"
        )
        lay = QVBoxLayout(box)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(5)

        b = QLabel(badge)
        b.setStyleSheet(
            f"color: {badge_color}; font-size: 10px; font-weight: 900; letter-spacing: 1px; border: none;"
        )
        t = QLabel(title)
        t.setWordWrap(True)
        t.setStyleSheet("color: #ffffff; font-size: 19px; font-weight: 900; border: none;")
        s = QLabel(subtitle)
        s.setWordWrap(True)
        s.setStyleSheet("color: #b4c2d4; font-size: 12.5px; line-height: 1.4; border: none;")

        lay.addWidget(b)
        lay.addWidget(t)
        lay.addWidget(s)
        return box

    @staticmethod
    def _section_title(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setStyleSheet(
            "color: #56c8ff; font-size: 12px; font-weight: 900; letter-spacing: 0.9px; margin-top: 4px;"
        )
        return lbl

    def _make_example_card(
        self,
        *,
        tag: str,
        tag_bg: str,
        tag_fg: str,
        pilot_says: str,
        engineer_reply: str,
        what_happens: str,
        demo_id: str | None = None,
        audio_text: str | None = None,
        alert_id: str | None = None,
    ) -> QFrame:
        card = QFrame()
        card.setStyleSheet(
            "QFrame { background: #141b24; border: 1px solid #253243; border-radius: 9px; }"
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 11, 14, 11)
        lay.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        badge = QLabel(tag)
        badge.setStyleSheet(
            f"background: {tag_bg}; color: {tag_fg}; border-radius: 4px; "
            "padding: 2px 8px; font-size: 10px; font-weight: 800; border: none;"
        )
        top.addWidget(badge)
        top.addStretch()

        if demo_id or audio_text or engineer_reply or alert_id:
            btn = QPushButton("🔊 Ouvir exemplo")
            btn.setProperty("class", "audioBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            spoken = audio_text or engineer_reply
            btn.clicked.connect(
                lambda _=False, txt=spoken, did=demo_id, aid=alert_id, b=btn: self.play_audio_sample(
                    txt, demo_id=did, alert_id=aid, button=b
                )
            )
            self._audio_buttons.append(btn)
            top.addWidget(btn)
        lay.addLayout(top)

        if pilot_says:
            lbl_p = QLabel(f"🎙️ Você fala:  \"{pilot_says}\"")
            lbl_p.setWordWrap(True)
            lbl_p.setStyleSheet("color: #eef3f8; font-size: 12.5px; font-weight: 800; border: none;")
            lay.addWidget(lbl_p)

        lbl_e = QLabel(f"📻 Engenheiro responde:  \"{engineer_reply}\"")
        lbl_e.setWordWrap(True)
        lbl_e.setStyleSheet("color: #7dd3fc; font-size: 12px; font-weight: 600; border: none;")
        lay.addWidget(lbl_e)

        if what_happens:
            lbl_w = QLabel(f"→ {what_happens}")
            lbl_w.setWordWrap(True)
            lbl_w.setStyleSheet("color: #95a4b8; font-size: 11px; border: none;")
            lay.addWidget(lbl_w)

        return card

    def play_audio_sample(
        self,
        text: str,
        *,
        demo_id: str | None = None,
        alert_id: str | None = None,
        button: QPushButton | None = None,
    ) -> bool:
        """Toca um exemplo real na voz do engenheiro (usa MP3 local em ~3 ms sem depender de internet)."""
        seq = next(self._demo_seq)
        played = False
        try:
            # 1) Prioridade maxima: clipe MP3 local pre-gerado (0 ms offline, zero timeout!)
            if demo_id:
                mp3_path = get_resource_path("assets", "audio", "help_demos", f"{demo_id}.mp3")
                if mp3_path.is_file():
                    pcm = _decode_mp3_file_to_pcm(mp3_path, sample_rate=self.app.audio.sample_rate)
                    if pcm:
                        played = self.app.audio.enqueue_pcm(
                            pcm_bytes=pcm,
                            key=f"help_demo_pcm_{seq}",
                            priority=AlertPriority.CRITICAL,
                            cooldown_sec=0.0,
                            category="help_demo",
                            sample_rate=self.app.audio.sample_rate,
                            label=text,
                        )
            # 2) Cache local .wav de alertas fixos
            if not played and alert_id:
                wav_path = self.app.audio.cache_dir / f"{alert_id}.wav"
                if wav_path.exists():
                    played = self.app.audio.enqueue_wav(
                        wav_path=wav_path,
                        key=f"help_demo_wav_{seq}",
                        priority=AlertPriority.CRITICAL,
                        cooldown_sec=0.0,
                        category="help_demo",
                        label=text,
                    )
            # 3) Fallback online via TTS (com timeouts estendidos)
            if not played:
                played = self.app.audio.enqueue_tts(
                    text,
                    key=f"help_demo_tts_{seq}",
                    priority=AlertPriority.CRITICAL,
                    cooldown_sec=0.0,
                    category="ai",
                )
        except Exception as exc:
            self._lbl_audio_status.setText(f"⚠ Não foi possível reproduzir o exemplo: {exc}")
            return False

        short = text if len(text) <= 88 else text[:85] + "..."
        self._lbl_audio_status.setText(f"🔊 Tocando no rádio: \"{short}\"")
        if button is not None:
            orig = button.text()
            button.setText("🔊 Tocando...")
            QTimer.singleShot(2200, lambda b=button, t=orig: b.setText(t))
        return played

    # ---------- Página 1: Visão Geral ----------

    def _build_page_overview(self) -> QWidget:
        page, lay = self._page_container()

        lay.addWidget(
            self._hero_header(
                "DOCUMENTAÇÃO INTERATIVA · APEX AI",
                "#56c8ff",
                "Seu Engenheiro de Corrida nativo para iRacing",
                "O Apex AI lê a telemetria oficial da SDK do iRacing a 60 Hz e transforma seu segundo monitor em um "
                "Pit Wall completo, projeta overlays transparentes no monitor principal e executa comandos de box, "
                "chat e estratégia sem você precisar tirar a mão do volante.",
            )
        )

        # Teste de som imediato
        sound_bar = QFrame()
        sound_bar.setStyleSheet(
            "QFrame { background: #132533; border: 1px solid #24577a; border-radius: 9px; }"
        )
        sb_lay = QHBoxLayout(sound_bar)
        sb_lay.setContentsMargins(14, 10, 14, 10)
        sb_lay.setSpacing(12)
        sb_txt = QLabel(
            "🎧 Teste o som do rádio agora: escute como o engenheiro fala com você durante a corrida."
        )
        sb_txt.setWordWrap(True)
        sb_txt.setStyleSheet("color: #d7ecf9; font-size: 12px; font-weight: 700; border: none;")
        sb_lay.addWidget(sb_txt, 1)

        btn_intro = QPushButton("🔊 Ouvir boas-vindas do Engenheiro")
        btn_intro.setProperty("class", "ctaPrimary")
        btn_intro.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_intro.clicked.connect(
            lambda: self.play_audio_sample(
                "Rádio checado, piloto! Apex AI pronto na escuta. Foco na pista que eu cuido do box, dos overlays e da estratégia.",
                demo_id="intro",
                button=btn_intro,
            )
        )
        self._audio_buttons.append(btn_intro)
        sb_lay.addWidget(btn_intro)
        lay.addWidget(sound_bar)

        # Print principal do Pit Wall
        hud_card = _ImagePreviewCard(
            "Painel de Pit Wall (Monitor 2)",
            "Mostra diagnóstico real do carro (reparos, água, óleo, brake bias), pneus, delta ao vivo, "
            "grid BO2 com bandeiras e ±iR, cálculo de combustível, atalhos de 1 clique e transcrição do rádio.",
            _DOCS_IMG_DIR / "pitwall_hud.png",
            max_width=660,
            max_height=340,
        )
        self._image_cards.append(hud_card)
        lay.addWidget(hud_card)

        # Resumo visual dos 2 modos
        lay.addWidget(self._section_title("DOIS MODOS DE USO — VOCÊ ESCOLHE"))
        cmp_row = QHBoxLayout()
        cmp_row.setSpacing(12)

        off_card = QFrame()
        off_card.setStyleSheet(
            "QFrame { background: #141c24; border: 1px solid #2a5f42; border-radius: 9px; }"
        )
        ol = QVBoxLayout(off_card)
        ol.setContentsMargins(14, 12, 14, 12)
        ol.setSpacing(5)
        ol.addWidget(self._badge_lbl("SEM IA · MODO OFFLINE (100% GRÁTIS)", "#4ade80"))
        ol.addWidget(
            self._body_lbl(
                "• Funciona assim que você abre o programa (sem precisar criar conta nem chave API).\n"
                "• Comandos de box por voz ou clique em 0 ms.\n"
                "• Liga, desliga, trava e destrava overlays por voz.\n"
                "• Alertas automáticos (combustível, chuva, incidentes, bandeiras, Rejoin Helper).\n"
                "• Telemetria 60 Hz, Auto-Fuel, 9 overlays (Radar Forza, Pit Lane, Delta F1, Mini Comb., Mapa da Pista + Pit Exit Ghost), modo bandeja e OBS Studio."
            )
        )
        btn_go_off = QPushButton("Ver exemplos Sem IA →")
        btn_go_off.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_go_off.clicked.connect(lambda: self._select_page(1))
        ol.addWidget(btn_go_off)
        cmp_row.addWidget(off_card, 1)

        ai_card = QFrame()
        ai_card.setStyleSheet(
            "QFrame { background: #141b26; border: 1px solid #2b6a94; border-radius: 9px; }"
        )
        al = QVBoxLayout(ai_card)
        al.setContentsMargins(14, 12, 14, 12)
        al.setSpacing(5)
        al.addWidget(self._badge_lbl("COM IA · GEMINI API (CONVERSA LIVRE)", "#56c8ff"))
        al.addWidget(
            self._body_lbl(
                "• Basta colar uma chave gratuita do Google AI Studio nas Configurações.\n"
                "• Pergunte qualquer coisa em português natural (undercut, ritmo, rivais, clima, SOF, ±iR).\n"
                "• Memória das últimas falas: entende perguntas de continuação ('e eles aguentam até o fim?').\n"
                "• Analisa suas curvas e compara seu ritmo online oficial vs treino offline.\n"
                "• Zero alucinação: responde só com os números reais da SDK."
            )
        )
        btn_go_ai = QPushButton("Ver exemplos Com IA →")
        btn_go_ai.setProperty("class", "ctaPrimary")
        btn_go_ai.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_go_ai.clicked.connect(lambda: self._select_page(2))
        al.addWidget(btn_go_ai)
        cmp_row.addWidget(ai_card, 1)
        lay.addLayout(cmp_row)

        lay.addStretch()
        return page

    # ---------- Página 2: Sem IA (Modo Offline) ----------

    def _build_page_offline(self) -> QWidget:
        page, lay = self._page_container()

        lay.addWidget(
            self._hero_header(
                "MODO OFFLINE · SEM CHAVE DE API · 0 MS",
                "#4ade80",
                "O que você já pode fazer SEM IA (100% grátis)",
                "Mesmo sem configurar nenhuma chave da API Gemini, o motor determinístico local do Apex AI "
                "executa todos os comandos de box, macros de chat, controle de overlays, alertas automáticos "
                "de telemetria e Rejoin Helper instantaneamente.",
            )
        )

        lay.addWidget(self._section_title("1. COMANDOS DE BOX E CHAT POR VOZ (OU CLIQUE NO PAINEL)"))
        lay.addWidget(
            self._make_example_card(
                tag="BOX EXCLUSIVO · 0 ms",
                tag_bg="#143322",
                tag_fg="#4ade80",
                pilot_says="Apex, quero entrar no box e apenas abastecer 50 litros",
                engineer_reply="Confirmado: demais serviços de box desmarcados, apenas 50 litros de combustível, macro de chat 1 enviada.",
                what_happens="Desmarca pneus/para-brisa/reparo automaticamente, programa exatamente 50 L (limitado ao tanque) e avisa no chat do iRacing.",
                demo_id="offline_box_exclusive",
            )
        )
        lay.addWidget(
            self._make_example_card(
                tag="CÁLCULO AUTOMÁTICO + PNEUS",
                tag_bg="#143322",
                tag_fg="#4ade80",
                pilot_says="Apex, combustível até o fim e troca só os pneus dianteiros",
                engineer_reply="Confirmado: 38 litros calculados até o fim, troca dos pneus dianteiros.",
                what_happens="Calcula o consumo real por volta da sessão + margem de segurança e marca apenas LF e RF no Black Box.",
                demo_id="offline_fuel_tires",
            )
        )
        lay.addWidget(
            self._make_example_card(
                tag="COMPOSTO SECO / CHUVA + REPARO",
                tag_bg="#143322",
                tag_fg="#4ade80",
                pilot_says="Apex, coloca pneu de chuva no box e ativa reparo rápido",
                engineer_reply="Confirmado: composto selecionado: pneu de chuva (Wet), troca dos quatro pneus, reparo rápido ativado.",
                what_happens="Alterna o composto oficial da SDK (Dry/Wet), seleciona os 4 pneus e marca Fast Repair. Também aceita 'limpa o box' para zerar tudo.",
                demo_id="offline_wet_repair",
            )
        )

        lay.addWidget(self._section_title("2. OVERLAYS TRANSPARENTES NO MONITOR 1 (CONTROLE POR VOZ)"))
        ov_grid = QGridLayout()
        ov_grid.setSpacing(10)
        ov_specs = (
            ("Standings BO2", "Grid, bandeiras, logos das montadoras e ±iR ao vivo.", "overlay_standings.png"),
            ("Relative BO2", "Carros à frente/atrás com cor de volta e SOF.", "overlay_relative.png"),
            ("Inputs 60 Hz", "Gráfico ao vivo de acelerador, freio, ABS e volante.", "overlay_inputs.png"),
            ("Spotter + Rejoin Helper", "Sinaliza lado ocupado e tempo para voltar à pista.", "overlay_rejoin.png"),
        )
        for idx, (title, cap, fname) in enumerate(ov_specs):
            card = _ImagePreviewCard(title, cap, _DOCS_IMG_DIR / fname, max_width=305, max_height=150)
            self._image_cards.append(card)
            ov_grid.addWidget(card, idx // 2, idx % 2)
        lay.addLayout(ov_grid)

        lay.addWidget(
            self._make_example_card(
                tag="OVERLAYS POR VOZ · 0 ms",
                tag_bg="#142b3d",
                tag_fg="#7dd3fc",
                pilot_says="Apex, oculta o overlay de grid  /  ativa o overlay de pedais  /  destrava os overlays",
                engineer_reply="Confirmado: overlay de grid ocultado.",
                what_happens="Mostra, oculta, trava (click-through) ou destrava qualquer overlay no Monitor 1 sem tirar a mão do volante.",
                demo_id="offline_overlay_hide",
            )
        )

        lay.addWidget(self._section_title("3. ALERTAS AUTOMÁTICOS & REJOIN HELPER (COM ÁUDIO)"))
        lay.addWidget(
            self._make_example_card(
                tag="ALERTA DE COMBUSTÍVEL",
                tag_bg="#3b2610",
                tag_fg="#fbbf24",
                pilot_says="",
                engineer_reply="Atenção, combustível baixo. Três voltas restantes.",
                what_happens="Dispara automaticamente quando a autonomia cai para o limite configurado. Você pode ligar/desligar cada alerta individualmente nas Configurações.",
                demo_id="offline_fuel_low",
                alert_id="fuel_low",
            )
        )
        lay.addWidget(
            self._make_example_card(
                tag="REJOIN HELPER POR VOZ",
                tag_bg="#3d171c",
                tag_fg="#fca5a5",
                pilot_says="",
                engineer_reply="Aguarde! Tráfego chegando em 2.1 segundos. Segure fora da pista.",
                what_happens="Quando você sai da pista ou roda, avisa se há tráfego chegando (HOLD / Caution) e libera quando a pista ficar limpa (Clear).",
                demo_id="offline_rejoin_hold",
            )
        )

        lay.addStretch()
        return page

    # ---------- Página 3: Com IA (Gemini API) ----------

    def _build_page_with_ai(self) -> QWidget:
        page, lay = self._page_container()

        lay.addWidget(
            self._hero_header(
                "MODO COM IA · GEMINI FLASH · CONVERSA LIVRE",
                "#56c8ff",
                "O que você desbloqueia COM A IA (Gemini API)",
                "Com uma chave gratuita do Google AI Studio colada nas Configurações, o Apex AI passa a entender "
                "qualquer pergunta aberta sobre estratégia, rivais, clima, curvas, SOF e seu histórico de carreira — "
                "respondendo rápido (~0,8 s de IA) usando exclusivamente os dados reais da telemetria.",
            )
        )

        # Barra de acao direta para configurar chave API
        cta_box = QFrame()
        cta_box.setStyleSheet(
            "QFrame { background: #142230; border: 1px solid #2b6a94; border-radius: 9px; }"
        )
        cl = QVBoxLayout(cta_box)
        cl.setContentsMargins(14, 11, 14, 11)
        cl.setSpacing(8)
        cl.addWidget(
            self._body_lbl(
                "<b>Ativação em 30 segundos (sem editar .env):</b> abra o Google AI Studio, copie sua chave gratuita "
                "e cole direto nas Configurações do Apex AI."
            )
        )
        cta_btns = QHBoxLayout()
        cta_btns.setSpacing(8)
        btn_cfg_api = QPushButton("Colar Chave API agora")
        btn_cfg_api.setProperty("class", "ctaPrimary")
        btn_cfg_api.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cfg_api.clicked.connect(self._trigger_api_settings)
        cta_btns.addWidget(btn_cfg_api)

        btn_studio = QPushButton("Abrir Google AI Studio (Chave Grátis)")
        btn_studio.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_studio.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GEMINI_STUDIO_URL)))
        cta_btns.addWidget(btn_studio)
        cta_btns.addStretch()
        cl.addLayout(cta_btns)
        lay.addWidget(cta_box)

        lay.addWidget(self._section_title("EXEMPLOS REAIS COM A IA (CLIQUE EM 'OUVIR' PARA TESTAR)"))
        lay.addWidget(
            self._make_example_card(
                tag="ESTRATÉGIA & UNDERCUT",
                tag_bg="#15324a",
                tag_fg="#7dd3fc",
                pilot_says="Apex, vale a pena parar agora ou estender o stint?",
                engineer_reply="Você tem 18 litros no tanque para seis voltas e meia. O P3 virou dois décimos mais lento na última volta, boa janela para tentar o undercut.",
                what_happens="Cruza seu combustível restante, voltas da corrida, ritmo dos 3 últimos giros e tempo do rival à frente.",
                demo_id="ai_undercut",
            )
        )
        lay.addWidget(
            self._make_example_card(
                tag="MEMÓRIA DE CONVERSA (CONTINUIDADE)",
                tag_bg="#1f2547",
                tag_fg="#c4b5fd",
                pilot_says="Como estão os pneus?  →  (10 segundos depois)  →  E eles aguentam até o fim?",
                engineer_reply="Você já rodou oito voltas nesse stint com desgaste moderado e queda de ritmo baixa. Dá para ir até o fim sem trocar se segurar as freadas na curva um.",
                what_happens="O engenheiro lembra das últimas 6 trocas do rádio para entender perguntas curtas como 'e ele?', 'eles aguentam?', 'e no box?'.",
                demo_id="ai_memory_tires",
            )
        )
        lay.addWidget(
            self._make_example_card(
                tag="ANÁLISE DE CURVAS 60 HZ",
                tag_bg="#143322",
                tag_fg="#4ade80",
                pilot_says="Apex, em qual curva estou perdendo mais tempo?",
                engineer_reply="Na curva três você perdeu quatro décimos no apex em relação à sua melhor passagem. Tente soltar o freio um pouco antes e carregar mais velocidade mínima.",
                what_happens="Usa o mapeamento automático de curvas da sessão comparando velocidade de entrada, apex, saída e uso de ABS.",
                demo_id="ai_corners",
            )
        )
        lay.addWidget(
            self._make_example_card(
                tag="SOF, ±iRATING & PROGRAMAÇÃO DO BOX",
                tag_bg="#362612",
                tag_fg="#fcd34d",
                pilot_says="Qual o SOF da sala, quanto de iRating estou ganhando e o que está marcado no box?",
                engineer_reply="SOF da sala em 1.850 e em P4 você está ganhando cerca de 28 pontos de iRating. No box está programado apenas 45 litros, sem troca de pneus.",
                what_happens="Lê o cálculo Elo ao vivo, o Strength of Field real da sala e decodifica as flags oficiais do Black Box de pit stop.",
                demo_id="ai_sof_box",
            )
        )

        # Tabela comparativa direta
        lay.addWidget(self._section_title("RESUMO RÁPIDO: SEM IA vs COM IA"))
        tbl = QFrame()
        tbl.setStyleSheet("QFrame { background: #131922; border: 1px solid #263344; border-radius: 9px; }")
        gl = QGridLayout(tbl)
        gl.setContentsMargins(14, 12, 14, 12)
        gl.setHorizontalSpacing(14)
        gl.setVerticalSpacing(8)
        headers = ("Recurso", "Sem IA (Offline)", "Com IA (Gemini)")
        for col, h in enumerate(headers):
            hl = QLabel(h)
            hl.setStyleSheet("color: #56c8ff; font-size: 11px; font-weight: 900; border: none;")
            gl.addWidget(hl, 0, col)

        rows = (
            ("Comandos de Box e Chat por voz/clique", "✅ Sim (0 ms)", "✅ Sim (0 ms)"),
            ("Overlays Transparentes BO2 + Controle por voz", "✅ Sim (0 ms)", "✅ Sim (0 ms)"),
            ("Alertas automáticos + Rejoin Helper voz", "✅ Sim", "✅ Sim"),
            ("Telemetria 60 Hz, Auto-Fuel, Curvas e OBS", "✅ Sim", "✅ Sim"),
            ("Perguntas livres de estratégia e ritmo", "⚡ Respostas locais básicas", "✅ Análise completa Gemini"),
            ("Memória de conversa contínua no rádio", "⚡ Limitada", "✅ Últimas 6 falas"),
            ("Pós-corrida: Minhas Corridas & Debriefing", "📊 Gráficos + resumo local", "✅ Debriefing IA + voz"),
        )
        for r_idx, (feat, c_off, c_ai) in enumerate(rows, start=1):
            l0 = QLabel(feat)
            l0.setStyleSheet("color: #dce6f2; font-size: 11.5px; font-weight: 700; border: none;")
            l1 = QLabel(c_off)
            l1.setStyleSheet("color: #9bb0c7; font-size: 11px; border: none;")
            l2 = QLabel(c_ai)
            l2.setStyleSheet("color: #4ade80; font-size: 11px; font-weight: 700; border: none;")
            gl.addWidget(l0, r_idx, 0)
            gl.addWidget(l1, r_idx, 1)
            gl.addWidget(l2, r_idx, 2)
        lay.addWidget(tbl)

        lay.addStretch()
        return page

    # ---------- Página 4: Voz, Volante (PTT) & OBS ----------

    def _build_page_voice_obs(self) -> QWidget:
        page, lay = self._page_container()

        lay.addWidget(
            self._hero_header(
                "VOZ, VOLANTE & TRANSMISSÃO",
                "#56c8ff",
                "Push-to-Talk no Volante, Wake Word e OBS Studio",
                "Configure do jeito mais confortável para o seu cockpit: chame o engenheiro por voz ou mapeie "
                "um botão (ou combinação como RSB + A) direto no volante.",
            )
        )

        ptt_card = _ImagePreviewCard(
            "Configurações de Voz & Push-to-Talk (botão único ou combo)",
            "Em Config → Voz & Push-to-Talk você escolhe entre Wake Word ('Apex' / 'Engenheiro'), "
            "Push-to-Talk (segurar botão no volante/teclado para falar) ou Híbrido (os dois juntos).",
            _DOCS_IMG_DIR / "settings_ptt.png",
            max_width=520,
            max_height=340,
        )
        self._image_cards.append(ptt_card)
        lay.addWidget(ptt_card)

        lay.addWidget(self._section_title("DICAS DE MICROFONE PARA ZERO FALHA NA PISTA"))
        lay.addWidget(
            self._info_box(
                "• <b>Push-to-Talk (Recomendado em corrida):</b> clique em <i>Gravar Botão / Combo</i> nas Configurações e "
                "aperte 1 ou mais botões no volante (ex: RSB + A). É instantâneo, não depende de silêncio e ignora barulho de motor.\n"
                "• <b>Wake Word ('Apex' ou 'Engenheiro'):</b> fale tudo numa frase só (ex: <i>'Apex, quanto falta de combustível?'</i>). "
                "O app pausa a escuta enquanto o próprio engenheiro fala para evitar eco.\n"
                "• <b>Apenas quando conectado:</b> com o iRacing fechado, microfone e IA ficam em standby automático para não gastar tokens."
            )
        )

        lay.addWidget(self._section_title("OBS STUDIO — OVERLAYS TRANSPARENTES SOBRE CAPTURA DE JOGO"))
        lay.addWidget(
            self._info_box(
                "A Captura de Jogo do OBS não enxerga janelas flutuantes do Windows. Por isso o Apex AI já traz um "
                "servidor local pronto para OBS:\n"
                "1. Abra <b>Config → OBS Studio</b> e ative o <b>Modo Preview no OBS</b> para posicionar com o jogo fechado.\n"
                "2. No OBS, clique em <b>+ → Navegador</b>, marque <b>Arquivo local</b> e cole o caminho copiado (pasta <code>obs/</code>).\n"
                "3. Use a Largura × Altura indicadas ao lado de cada overlay. Os overlays aparecem e somem sozinhos ao abrir/fechar o Apex AI, sem nunca precisar atualizar o cache!"
            )
        )

        lay.addStretch()
        return page

    # ---------- Página 5: Guia Rápido & Comunidade ----------

    def _build_page_quickstart(self) -> QWidget:
        page, lay = self._page_container()

        lay.addWidget(
            self._hero_header(
                "CHECKLIST ANTES DE IR PARA A PISTA",
                "#4ade80",
                "3 passos para correr sem dor de cabeça",
                "Siga este checklist rápido na primeira vez que configurar seu simulador com o Apex AI.",
            )
        )

        lay.addWidget(
            self._info_box(
                "<b>Passo 1 — Vídeo do iRacing:</b> nas opções gráficas do iRacing, use modo <b>Windowed / Borderless</b> "
                "(sem bordas) para que os overlays transparentes do Monitor 1 flutuem por cima do jogo.\n\n"
                "<b>Passo 2 — Evite vozes duplicadas:</b> em <b>Config → Alertas Automáticos</b>, deixe desligados os avisos "
                "que o spotter nativo do iRacing já fala (como Bandeira Azul e Última Volta).\n\n"
                "<b>Passo 3 — Teste sem entrar na corrida:</b> use o atalho <code>abrir_engenheiro_mock.bat</code> para "
                "testar voz, botões, overlays e alertas com telemetria simulada antes de entrar numa corrida oficial!"
            )
        )

        lay.addWidget(self._section_title("COMUNIDADE OFICIAL — PADDOCK 47"))
        paddock_card = _ImagePreviewCard(
            "Paddock 47 — Comunidade Brasileira de Simulação e Corridas",
            "Tire dúvidas, mande sugestões de novas features, acompanhe atualizações do Apex AI e corra com a galera "
            "no Discord oficial do Paddock 47!",
            _BANNER_PADDOCK,
            max_width=640,
            max_height=260,
        )
        self._image_cards.append(paddock_card)
        lay.addWidget(paddock_card)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_discord = QPushButton("Entrar no Discord do Paddock 47")
        btn_discord.setProperty("class", "ctaGreen")
        btn_discord.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_discord.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(DISCORD_INVITE_URL)))
        btn_row.addWidget(btn_discord)
        btn_row.addStretch()
        lay.addLayout(btn_row)

        lay.addStretch()
        return page

    @staticmethod
    def _badge_lbl(text: str, color: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setStyleSheet(f"color: {color}; font-size: 11px; font-weight: 900; letter-spacing: 0.6px; border: none;")
        return lbl

    @staticmethod
    def _body_lbl(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color: #cbd5e1; font-size: 11.5px; line-height: 1.45; border: none;")
        return lbl

    @staticmethod
    def _info_box(html_text: str) -> QFrame:
        box = QFrame()
        box.setStyleSheet("QFrame { background: #141b24; border: 1px solid #263344; border-radius: 9px; }")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(14, 12, 14, 12)
        lbl = QLabel(html_text)
        lbl.setWordWrap(True)
        lbl.setTextFormat(Qt.TextFormat.RichText)
        lbl.setStyleSheet("color: #cfdbe8; font-size: 12px; line-height: 1.45; border: none;")
        lay.addWidget(lbl)
        return box
