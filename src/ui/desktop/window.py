from __future__ import annotations

from collections import deque
from datetime import datetime
import sys
import threading
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction, QFont, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from src.diagnostics.crash_reporter import CrashReport, GlobalCrashManager
from src.diagnostics.gc_guard import QtMainThreadGCGuard
from src.input.ptt import format_ptt_binding
from src.rules.engine import RulesEngine
from src.telemetry.irating_calc import format_irating_k
from src.telemetry.state import RaceState, format_lap_time, fuel_lasts_to_finish
from src.ui.desktop.analytics_dialog import PostRaceAnalyticsDialog
from src.ui.desktop.assets import load_app_fonts
from src.ui.desktop.bo2_widgets import Bo2InputsWidget, Bo2RelativeWidget, Bo2StandingsWidget
from src.ui.desktop.dialogs import CrashReportDialog, DiscordWelcomeDialog
from src.ui.desktop.help_dialog import HelpGuideDialog
from src.ui.desktop.overlays import OverlayManager
from src.ui.desktop.settings_dialog import SettingsDialog
from src.ui.desktop.track_map_widget import TrackMapWidget
from src.ui.desktop.update_dialog import UpdateDialog
from src.updater.integrity import IntegrityStatus, verify_self_integrity
from src.updater.updater import ReleaseInfo, check_for_updates
from src.version import __version__, get_resource_path
from src.ui.desktop.widgets import (
    CarDiagramWidget,
    DiagBarRow,
    FuelLineChartWidget,
    GapBarWidget,
    HazardBannerWidget,
    RadioWaveformWidget,
    SpeedTraceWidget,
    TactileTileButton,
    TireCornerWidget,
)

if TYPE_CHECKING:
    from src.main import RaceEngineerApp


def build_base_qss(font_family: str) -> str:
    return f"""
QMainWindow, QWidget#root, QWidget {{
    font-family: '{font_family}';
}}
QMainWindow, QWidget#root {{
    background-color: #0e1217;
    color: #eef3f8;
}}
QFrame#topbar {{
    background-color: #141a22;
    border: 1px solid #263140;
    border-radius: 8px;
}}
QFrame#playerGapCard {{
    background-color: #1c2734;
    border: 1.5px solid #4287b8;
    border-radius: 7px;
}}
QFrame#deltaCard {{
    background-color: #142a22;
    border: 1.5px solid #2fd675;
    border-radius: 7px;
}}
QFrame#deltaCard[positive="true"] {{
    background-color: #2b181d;
    border: 1.5px solid #e03c4a;
}}
QLineEdit#radioInput {{
    background-color: #10151c;
    color: #eef3f8;
    border: 1px solid #293444;
    border-radius: 6px;
    padding: 6px 10px;
}}
QLineEdit#radioInput:focus {{
    border-color: #56c8ff;
}}
"""


class PitWallWindow(QMainWindow):
    """Aplicativo Desktop Nativo (PySide6) responsivo de 1366x768 ate 2560x1600 / 4K."""

    _overlays_updated_signal = Signal(dict)
    _crash_report_signal = Signal(object)
    _update_available_signal = Signal(object)
    _version_pill_done_signal = Signal()
    _external_quit_signal = Signal()

    def __init__(
        self,
        app: RaceEngineerApp,
        crash_manager: GlobalCrashManager | None = None,
    ) -> None:
        super().__init__()
        self._overlays_updated_signal.connect(self._apply_overlays_on_ui_thread)
        self._crash_report_signal.connect(self._show_crash_dialog_on_ui_thread)
        self._update_available_signal.connect(self._show_update_dialog_on_ui_thread)
        self._version_pill_done_signal.connect(self._restore_version_pill)
        self._external_quit_signal.connect(self._force_quit_app)
        self.app = app
        self._crash_manager = crash_manager
        self._showing_crash_dialog = False
        self._integrity_status: IntegrityStatus = verify_self_integrity()
        if self._crash_manager is not None:
            self._crash_manager.set_ui_handler(self._on_crash_report)
        fam = load_app_fonts()
        ico_path = get_resource_path("assets", "branding", "apex_ai.ico")
        app_icon = QIcon(str(ico_path)) if ico_path.is_file() else QIcon()
        qt_inst = QApplication.instance()
        if qt_inst is not None:
            qt_inst.setFont(QFont(fam, 9))
            if not app_icon.isNull():
                qt_inst.setWindowIcon(app_icon)
        if not app_icon.isNull():
            self.setWindowIcon(app_icon)
        self.setWindowTitle(f"Apex AI v{__version__} — Engenheiro de Corrida (iRacing)")
        self.resize(1366, 768)
        self.setMinimumSize(1120, 640)
        self.setStyleSheet(build_base_qss(fam))

        self._fuel_samples: deque[float] = deque(maxlen=6)
        self._last_lap_for_fuel = -1
        self._tiles: dict[str, TactileTileButton] = {}
        self._ui_cache: dict[str, object] = {}
        self._panel_headers: list[QLabel] = []
        self._quick_buttons: list[QPushButton] = []
        self._diag_rows: list[DiagBarRow] = []
        self._small_k_labels: list[QLabel] = []
        self._sector_pills: list[tuple[QFrame, QLabel, QLabel, str]] = []
        self._scale: float = 1.0

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        self._main_lay = QVBoxLayout(root)
        self._main_lay.setContentsMargins(12, 10, 12, 12)
        self._main_lay.setSpacing(10)

        self._topbar = self._build_topbar()
        self._main_lay.addWidget(self._topbar)

        self._offline_banner_dismissed = False
        self._dismissed_api_error: str | None = None
        self._offline_ai_banner = self._build_offline_ai_banner()
        self._main_lay.addWidget(self._offline_ai_banner)
        self._sync_ai_banner()

        self._integrity_banner = self._build_integrity_warning_banner()
        self._main_lay.addWidget(self._integrity_banner)
        self._integrity_banner.setVisible(not self._integrity_status.verified)

        self._cols = QHBoxLayout()
        self._cols.setSpacing(10)
        self._cols.addWidget(self._build_left_column(), 23)
        self._cols.addWidget(self._build_center_column(), 41)
        self._cols.addWidget(self._build_right_column(), 36)
        self._main_lay.addLayout(self._cols, 1)

        self.overlays = OverlayManager(
            get_state=lambda: self.app.latest_state,
            initial_config=self.app.get_public_settings().get("overlays"),
            on_position_changed=self._on_overlay_moved,
            get_track_points=self.app.get_track_map_points,
            get_apex_live=self.app.get_apex_live_snapshot,
        )
        self.app.register_overlay_callback(self._on_overlays_config_updated)

        QShortcut(QKeySequence("F11"), self, activated=self.toggle_fullscreen)
        QShortcut(QKeySequence("F1"), self, activated=self._open_help)

        self._app_icon = app_icon
        self._force_quit = False
        self._tray_hint_shown = False
        self._analytics_dlg: PostRaceAnalyticsDialog | None = None
        self._tray: QSystemTrayIcon | None = None
        self._act_tray_lock: QAction | None = None
        self._init_system_tray()

        self._apply_responsive_scale(force=True)
        self._sync_overlay_menu_state()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh_ui)
        self._timer.start(100)

        self._fast_inputs_timer = QTimer(self)
        self._fast_inputs_timer.timeout.connect(self._refresh_embedded_inputs)
        self._fast_inputs_timer.start(33)

        if bool((self.app.get_public_settings().get("ui") or {}).get("show_discord_card", True)):
            QTimer.singleShot(350, self._maybe_show_discord_welcome)

        if bool((self.app.get_public_settings().get("ui") or {}).get("auto_check_updates", True)):
            QTimer.singleShot(2500, self._check_updates_async)

    def _make_panel(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        frame = QFrame()
        frame.setObjectName("panelFrame")
        frame.setStyleSheet(
            "QFrame#panelFrame { background-color: #151b23; border: 1px solid #263140; border-radius: 9px; }"
        )
        outer = QVBoxLayout(frame)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        hdr = QLabel(title)
        hdr.setObjectName("panelHeader")
        self._panel_headers.append(hdr)
        outer.addWidget(hdr)

        body = QWidget()
        body.setObjectName("panelBody")
        body.setStyleSheet("QWidget#panelBody { background: transparent; border: none; }")
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(12, 10, 12, 10)
        body_lay.setSpacing(7)
        outer.addWidget(body, 1)
        return frame, body_lay

    def _small_k(self, text: str) -> QLabel:
        lbl = QLabel(text)
        self._small_k_labels.append(lbl)
        return lbl

    def _build_topbar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("topbar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(14, 5, 12, 5)
        lay.setSpacing(14)

        self._lbl_top_left = QLabel("PAINEL SECUNDÁRIO DO ENGENHEIRO  ·  AGUARDANDO SESSÃO")
        lay.addWidget(self._lbl_top_left, 25)

        self._banner = HazardBannerWidget()
        lay.addWidget(self._banner, 34)

        right_box = QHBoxLayout()
        right_box.setSpacing(8)
        self._lbl_top_right = QLabel("TEMPO: --:--:--  ·  PISTA: --°C  ·  AR: --°C  ·  CHUVA: 0%")
        self._lbl_top_right.setMinimumWidth(0)
        self._lbl_top_right.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        right_box.addWidget(self._lbl_top_right, 1)

        self._btn_mic = QPushButton("● MIC ON")
        self._btn_mic.setToolTip("Ligar / Pausar Microfone Wake Word")
        self._btn_mic.clicked.connect(self._toggle_mic)
        right_box.addWidget(self._btn_mic)

        self._btn_ov = QPushButton("Overlays")
        self._btn_ov.setToolTip("Overlays transparentes BO2 no Monitor 1")
        self._ov_menu = self._build_overlay_menu()
        self._btn_ov.setMenu(self._ov_menu)
        right_box.addWidget(self._btn_ov)

        self._btn_telemetry = QPushButton("Telemetria")
        self._btn_telemetry.setToolTip("Minhas Corridas & Telemetria pós-corrida (funciona com o iRacing fechado)")
        self._btn_telemetry.clicked.connect(self._open_analytics)
        right_box.addWidget(self._btn_telemetry)

        self._btn_cfg = QPushButton("Config")
        self._btn_cfg.setToolTip("Configurações (Chave API, Voz, Áudio, Overlays, OBS e Alertas)")
        self._btn_cfg.clicked.connect(self._open_settings)
        right_box.addWidget(self._btn_cfg)

        self._btn_help = QPushButton("Ajuda ?")
        self._btn_help.setToolTip("Manual Interativo: Sem IA vs Com IA, exemplos com som e guia rápido (F1)")
        self._btn_help.clicked.connect(self._open_help)
        right_box.addWidget(self._btn_help)

        self._btn_ver = QPushButton(f"v{__version__}")
        self._btn_ver.setToolTip(f"Apex AI v{__version__} — clique para verificar atualizações")
        self._btn_ver.clicked.connect(self._on_version_pill_clicked)
        right_box.addWidget(self._btn_ver)

        self._btn_fs = QPushButton("F11")
        self._btn_fs.setToolTip("Tela Cheia (F11)")
        self._btn_fs.clicked.connect(self.toggle_fullscreen)
        right_box.addWidget(self._btn_fs)

        lay.addLayout(right_box, 41)
        return bar

    def _build_offline_ai_banner(self) -> QFrame:
        banner = QFrame()
        banner.setObjectName("offlineAiBanner")
        banner.setStyleSheet(
            "QFrame#offlineAiBanner { "
            "background-color: #241b0d; border: 1px solid #d97706; border-radius: 7px; }"
        )
        lay = QHBoxLayout(banner)
        lay.setContentsMargins(14, 6, 10, 6)
        lay.setSpacing(10)

        self._lbl_offline_ai = QLabel(
            "MODO OFFLINE (SEM IA GEMINI)  ·  Comandos de box, overlays e alertas funcionam normalmente. "
            "Cole sua chave gratuita do Google AI Studio nas Configurações para ativar o engenheiro IA."
        )
        self._lbl_offline_ai.setWordWrap(True)
        self._lbl_offline_ai.setStyleSheet("color: #fde68a; font-size: 11.5px; font-weight: 700; border: none; background: transparent;")
        lay.addWidget(self._lbl_offline_ai, 1)

        self._btn_setup_api = QPushButton("Configurar Chave API")
        self._btn_setup_api.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_setup_api.setStyleSheet(
            "QPushButton { background: #d97706; color: #0e1217; border: none; border-radius: 5px; "
            "padding: 5px 12px; font-size: 11px; font-weight: 800; }"
            "QPushButton:hover { background: #f59e0b; }"
        )
        self._btn_setup_api.clicked.connect(lambda: self._open_settings(focus_api_key=True))
        lay.addWidget(self._btn_setup_api)

        self._btn_dismiss_offline = QPushButton("✕")
        self._btn_dismiss_offline.setToolTip("Ocultar aviso nesta sessão")
        self._btn_dismiss_offline.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_dismiss_offline.setFixedWidth(28)
        self._btn_dismiss_offline.setStyleSheet(
            "QPushButton { background: transparent; color: #fcd34d; border: 1px solid #92400e; "
            "border-radius: 5px; padding: 4px; font-size: 11px; font-weight: 800; }"
            "QPushButton:hover { background: #3b2a12; }"
        )
        self._btn_dismiss_offline.clicked.connect(self._dismiss_offline_ai_banner)
        lay.addWidget(self._btn_dismiss_offline)
        return banner

    def _dismiss_offline_ai_banner(self) -> None:
        err = self.app.strategist.last_api_error
        if err:
            self._dismissed_api_error = err
        else:
            self._offline_banner_dismissed = True
        self._offline_ai_banner.setVisible(False)

    def _sync_ai_banner(self) -> None:
        err = self.app.strategist.last_api_error
        configured = self.app.strategist.is_configured
        if err is None:
            self._dismissed_api_error = None
        if configured and err:
            if self._dismissed_api_error == err:
                self._offline_ai_banner.setVisible(False)
                return
            self._offline_ai_banner.setStyleSheet(
                "QFrame#offlineAiBanner { "
                "background-color: #301216; border: 1.5px solid #e03c4a; border-radius: 7px; }"
            )
            self._lbl_offline_ai.setText(f"⚠ IA GEMINI COM ERRO  ·  {err} Operando em fallback local.")
            self._lbl_offline_ai.setStyleSheet("color: #fecaca; font-size: 11.5px; font-weight: 700; border: none; background: transparent;")
            self._btn_setup_api.setText("Corrigir Chave API")
            self._btn_setup_api.setStyleSheet(
                "QPushButton { background: #e03c4a; color: #ffffff; border: none; border-radius: 5px; "
                "padding: 5px 12px; font-size: 11px; font-weight: 800; }"
                "QPushButton:hover { background: #f0525f; }"
            )
            self._btn_dismiss_offline.setStyleSheet(
                "QPushButton { background: transparent; color: #fecaca; border: 1px solid #991b1b; "
                "border-radius: 5px; padding: 4px; font-size: 11px; font-weight: 800; }"
                "QPushButton:hover { background: #451a1f; }"
            )
            self._offline_ai_banner.setVisible(True)
        elif (not configured) and (not self._offline_banner_dismissed):
            self._offline_ai_banner.setStyleSheet(
                "QFrame#offlineAiBanner { "
                "background-color: #241b0d; border: 1px solid #d97706; border-radius: 7px; }"
            )
            self._lbl_offline_ai.setText(
                "MODO OFFLINE (SEM IA GEMINI)  ·  Comandos de box, overlays e alertas funcionam normalmente. "
                "Cole sua chave gratuita do Google AI Studio nas Configurações para ativar o engenheiro IA."
            )
            self._lbl_offline_ai.setStyleSheet("color: #fde68a; font-size: 11.5px; font-weight: 700; border: none; background: transparent;")
            self._btn_setup_api.setText("Configurar Chave API")
            self._btn_setup_api.setStyleSheet(
                "QPushButton { background: #d97706; color: #0e1217; border: none; border-radius: 5px; "
                "padding: 5px 12px; font-size: 11px; font-weight: 800; }"
                "QPushButton:hover { background: #f59e0b; }"
            )
            self._btn_dismiss_offline.setStyleSheet(
                "QPushButton { background: transparent; color: #fcd34d; border: 1px solid #92400e; "
                "border-radius: 5px; padding: 4px; font-size: 11px; font-weight: 800; }"
                "QPushButton:hover { background: #3b2a12; }"
            )
            self._offline_ai_banner.setVisible(True)
        else:
            self._offline_ai_banner.setVisible(False)

    def _build_integrity_warning_banner(self) -> QFrame:
        banner = QFrame()
        banner.setObjectName("integrityBanner")
        banner.setStyleSheet(
            "QFrame#integrityBanner { "
            "background-color: #301216; border: 1.5px solid #e03c4a; border-radius: 7px; }"
        )
        lay = QHBoxLayout(banner)
        lay.setContentsMargins(14, 6, 12, 6)
        lay.setSpacing(10)
        lbl = QLabel(
            f"⚠ ALERTA DE INTEGRIDADE: {self._integrity_status.detail} "
            "Baixe somente do GitHub oficial (ErikPervious/apex-ai)."
        )
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color: #fecaca; font-size: 11.5px; font-weight: 800; border: none; background: transparent;")
        lay.addWidget(lbl, 1)
        return banner

    def _build_left_column(self) -> QWidget:
        col = QWidget()
        lay = QVBoxLayout(col)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        p_car, c_lay = self._make_panel("SITUAÇÃO DO CARRO (DIAGNÓSTICO SDK)")
        row = QHBoxLayout()
        row.setSpacing(12)
        self._car_diag = CarDiagramWidget()
        row.addWidget(self._car_diag, 34)

        bars = QVBoxLayout()
        bars.setSpacing(4)
        self._d_rep_req = DiagBarRow("REPARO OBR.:", "OK", 100, "#2fd675")
        self._d_rep_opt = DiagBarRow("REPARO OPC.:", "OK", 100, "#2fd675")
        self._d_water = DiagBarRow("TEMP. ÁGUA:", "--°C", 0, "#2fd675")
        self._d_oil = DiagBarRow("TEMP. ÓLEO:", "--°C", 0, "#2fd675")
        self._d_gear = DiagBarRow("CÂMBIO:", "N · 0 km/h", 0, "#2fd675")
        self._d_rpm = DiagBarRow("MOTOR:", "0 RPM", 0, "#f5b82e")
        self._d_abs = DiagBarRow("FREIO / BIAS:", "--", 0, "#f07c3e")
        self._diag_rows = [
            self._d_rep_req,
            self._d_rep_opt,
            self._d_water,
            self._d_oil,
            self._d_gear,
            self._d_rpm,
            self._d_abs,
        ]
        for b in self._diag_rows:
            bars.addWidget(b)
        row.addLayout(bars, 66)
        c_lay.addLayout(row)
        self._lbl_car_badges = QLabel("")
        self._lbl_car_badges.setVisible(False)
        self._lbl_car_badges.setWordWrap(True)
        self._lbl_car_badges.setStyleSheet(
            "color: #7dd3fc; font-size: 10.5px; font-weight: 700; "
            "background: #101720; border: 1px solid #263447; border-radius: 5px; padding: 3px 8px;"
        )
        c_lay.addWidget(self._lbl_car_badges)
        lay.addWidget(p_car, 37)

        p_tires, t_lay = self._make_panel("PNEUS (PRESSÃO FRIA / ÚLTIMO BOX)")
        t_grid = QGridLayout()
        t_grid.setSpacing(8)
        self._tire_fl = TireCornerWidget("FL")
        self._tire_fr = TireCornerWidget("FR")
        self._tire_rl = TireCornerWidget("RL")
        self._tire_rr = TireCornerWidget("RR")
        t_grid.addWidget(self._tire_fl, 0, 0)
        t_grid.addWidget(self._tire_fr, 0, 1)
        t_grid.addWidget(self._tire_rl, 1, 0)
        t_grid.addWidget(self._tire_rr, 1, 1)
        t_lay.addLayout(t_grid)
        lay.addWidget(p_tires, 27)

        p_time, tm_lay = self._make_panel("TEMPOS DE VOLTA & DELTA")
        tm_row = QHBoxLayout()
        tm_row.setSpacing(12)

        left_t = QVBoxLayout()
        left_t.setSpacing(2)
        left_t.addWidget(self._small_k("ÚLTIMA VOLTA:"))
        self._lbl_last_lap = QLabel("--:--.---")
        left_t.addWidget(self._lbl_last_lap)
        left_t.addSpacing(6)
        left_t.addWidget(self._small_k("MELHOR VOLTA:"))
        self._lbl_best_lap = QLabel("--:--.---")
        left_t.addWidget(self._lbl_best_lap)
        left_t.addStretch()
        tm_row.addLayout(left_t, 50)

        right_t = QVBoxLayout()
        right_t.setSpacing(4)
        self._delta_frame = QFrame()
        self._delta_frame.setObjectName("deltaCard")
        df_lay = QVBoxLayout(self._delta_frame)
        df_lay.setContentsMargins(9, 4, 9, 5)
        df_lay.setSpacing(0)
        self._lbl_delta_hdr = QLabel("DELTA:")
        self._lbl_delta = QLabel("0.000s")
        df_lay.addWidget(self._lbl_delta_hdr)
        df_lay.addWidget(self._lbl_delta)
        right_t.addWidget(self._delta_frame)

        self._s1_lbl = self._make_sector_pill("VEL:", "0 km/h", "#eef3f8")
        self._s2_lbl = self._make_sector_pill("PROGR:", "0.0%", "#f5b82e")
        self._s3_lbl = self._make_sector_pill("STINT:", "0v", "#56c8ff")
        right_t.addWidget(self._s1_lbl[0])
        right_t.addWidget(self._s2_lbl[0])
        right_t.addWidget(self._s3_lbl[0])
        right_t.addStretch()
        tm_row.addLayout(right_t, 50)
        tm_lay.addLayout(tm_row)

        # Mini-tracado de velocidade + ABS aproveitando o espaco vertical em telas grandes
        self._speed_trace = SpeedTraceWidget()
        tm_lay.addWidget(self._speed_trace, 1)

        lay.addWidget(p_time, 36)
        return col

    def _make_sector_pill(self, k: str, v: str, val_color: str) -> tuple[QFrame, QLabel]:
        f = QFrame()
        f.setStyleSheet("background: #1b232e; border: 1px solid #283342; border-radius: 5px;")
        hl = QHBoxLayout(f)
        hl.setContentsMargins(8, 4, 8, 4)
        lk = QLabel(k)
        lv = QLabel(v)
        lv.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        hl.addWidget(lk)
        hl.addWidget(lv, 1)
        self._sector_pills.append((f, lk, lv, val_color))
        return f, lv

    def _build_center_column(self) -> QWidget:
        col = QWidget()
        lay = QVBoxLayout(col)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(9)

        p_cmd, cmd_lay = self._make_panel("COMANDOS & INTERAÇÃO COM O ENGENHEIRO")
        cmd_lay.setSpacing(6)
        grid = QGridLayout()
        grid.setSpacing(6)

        tiles_spec = [
            ("resumo", "RESUMO", "flag", "→", "", False, "Me dá um resumo geral da corrida agora"),
            ("carro", "CARRO", "wrench", "→", "", False, "Qual a situação geral do carro, motor e marcha agora?"),
            ("danos", "DANOS / INC.", "wing", "→", "", False, "Quantos incidentes e danos eu tenho agora?"),
            ("rivais", "RIVAIS / iR", "rivals", "»", "", False, "Qual o gap para os carros da frente e de trás e minha projeção de iRating?"),
            ("estrategia", "ESTRATÉGIA", "strategy", "••", "", False, "Qual a melhor estratégia de pit agora?"),
            ("pneus", "PNEUS", "tire", "••", "", False, "Como está meu ritmo e o desgaste estimado dos pneus?"),
            ("combustivel", "COMBUSTÍVEL", "fuel", "••", "", False, "Como está o combustível agora?"),
            ("tempo", "CLIMA / CHUVA", "weather", "••", "", False, "Como está o clima e a chuva agora?"),
            ("pista", "PISTA / FLAGS", "track", "••", "", False, "Qual o estado da pista, bandeiras e aderência agora?"),
            ("freio", "FREIO / ABS", "brake", "••", "", False, "Como está o comportamento de freio e ABS?"),
            ("motor", "LIMPAR BOX", "ers", "••", "", False, "/pit clear"),
            ("box", "BOX AGORA", "pit_red", "", "CONFIRMAR", True, "__BOX_THIS_LAP__"),
        ]

        for idx, (tid, title, icon, mark, sub, is_danger, action) in enumerate(tiles_spec):
            btn = TactileTileButton(title=title, icon_name=icon, corner_mark=mark, subtitle=sub, danger=is_danger)
            btn.clicked.connect(lambda _checked=False, act=action: self._dispatch_async(act))
            self._tiles[tid] = btn
            grid.addWidget(btn, idx // 3, idx % 3)

        cmd_lay.addLayout(grid, 1)

        pit_row = QHBoxLayout()
        pit_row.setSpacing(5)
        for lbl, cmd, accent in (
            ("Comb. Fim", "/pit fuel auto", "pit"),
            ("4 Pneus", "/pit tires all", "pit"),
            ("Diant.", "/pit tires lf rf", "pit"),
            ("Sem Pneus", "/pit tires none", "pit"),
            ("Vidro", "/pit ws", "pit"),
            ("Fast Rep.", "/pit fr", "pit"),
            ("× Limpar", "/pit clear", "danger"),
        ):
            b = QPushButton(lbl)
            b.setProperty("qkind", accent)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, a=cmd: self._dispatch_async(a))
            self._quick_buttons.append(b)
            pit_row.addWidget(b)
        cmd_lay.addLayout(pit_row)

        chat_row = QHBoxLayout()
        chat_row.setSpacing(5)
        for lbl, cmd in (
            ("Box (#1)", "/chat 1"),
            ("Saindo (#2)", "/chat 2"),
            ("← Esq (#3)", "/chat 3"),
            ("→ Dir (#4)", "/chat 4"),
            ("Desculpa (#5)", "/chat 5"),
            ("Obrigado (#6)", "/chat 6"),
        ):
            b = QPushButton(lbl)
            b.setProperty("qkind", "chat")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, a=cmd: self._dispatch_async(a))
            self._quick_buttons.append(b)
            chat_row.addWidget(b)
        cmd_lay.addLayout(chat_row)

        lay.addWidget(p_cmd, 42)

        p_inp, inp_lay = self._make_panel("TELEMETRIA DE PEDAIS, RPM & DIREÇÃO (60 HZ)")
        inp_lay.setContentsMargins(8, 6, 8, 8)
        self._embedded_inputs = Bo2InputsWidget(embedded=True)
        inp_lay.addWidget(self._embedded_inputs, 1)
        lay.addWidget(p_inp, 25)

        p_radio, r_lay = self._make_panel("RÁDIO DO ENGENHEIRO (TRANSCRIÇÃO AO VIVO)")
        self._waveform = RadioWaveformWidget()
        r_lay.addWidget(self._waveform, 4)

        self._transcript_labels: list[QLabel] = []
        for _ in range(5):
            lbl = QLabel("")
            lbl.setWordWrap(False)
            r_lay.addWidget(lbl)
            self._transcript_labels.append(lbl)

        in_row = QHBoxLayout()
        in_row.setSpacing(8)
        self._ed_cmd = QLineEdit()
        self._ed_cmd.setObjectName("radioInput")
        self._ed_cmd.setPlaceholderText("Fale 'Apex...' ou 'Engenheiro...' ou digite um comando (ex: apenas abastecer 50)...")
        self._ed_cmd.returnPressed.connect(self._on_input_submit)
        self._btn_send = QPushButton("Enviar")
        self._btn_send.clicked.connect(self._on_input_submit)
        in_row.addWidget(self._ed_cmd, 1)
        in_row.addWidget(self._btn_send)
        r_lay.addLayout(in_row)

        lay.addWidget(p_radio, 33)
        return col

    def _build_right_column(self) -> QWidget:
        col = QWidget()
        lay = QVBoxLayout(col)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        p_gap = QFrame()
        p_gap.setObjectName("panelFrame")
        p_gap.setStyleSheet(
            "QFrame#panelFrame { background-color: #151b23; border: 1px solid #263140; border-radius: 9px; }"
        )
        pg_outer = QVBoxLayout(p_gap)
        pg_outer.setContentsMargins(0, 0, 0, 0)
        pg_outer.setSpacing(0)

        hdr_bar = QFrame()
        hdr_bar.setStyleSheet(
            "background-color: #1b222c; border: none; border-top-left-radius: 8px; "
            "border-top-right-radius: 8px; border-bottom: 1px solid #263140;"
        )
        hdr_lay = QHBoxLayout(hdr_bar)
        hdr_lay.setContentsMargins(10, 4, 8, 4)
        hdr_lay.setSpacing(6)
        self._lbl_grid_hdr = QLabel("GRID & RITMO (BO2)")
        self._lbl_grid_hdr.setStyleSheet("color: #b7c4d4; font-size: 10.5px; font-weight: 800; letter-spacing: 0.8px; border: none;")
        hdr_lay.addWidget(self._lbl_grid_hdr)
        hdr_lay.addStretch()

        self._grid_tab_buttons: list[QPushButton] = []
        for tab_idx, tab_lbl in ((0, "GRID BO2"), (1, "RELATIVE"), (2, "GAPS"), (3, "MAPA")):
            tb = QPushButton(tab_lbl)
            tb.setCursor(Qt.CursorShape.PointingHandCursor)
            tb.clicked.connect(lambda _c=False, i=tab_idx: self._set_grid_tab(i))
            self._grid_tab_buttons.append(tb)
            hdr_lay.addWidget(tb)
        pg_outer.addWidget(hdr_bar)

        self._grid_stack = QStackedWidget()
        self._grid_stack.setStyleSheet("background: transparent; border: none;")

        bo2_st_wrap = QWidget()
        st_lay = QVBoxLayout(bo2_st_wrap)
        st_lay.setContentsMargins(6, 6, 6, 6)
        st_lay.setSpacing(0)
        self._bo2_standings = Bo2StandingsWidget(compact=True, max_rows=10)
        st_lay.addWidget(self._bo2_standings)
        self._grid_stack.addWidget(bo2_st_wrap)

        bo2_rel_wrap = QWidget()
        rel_lay = QVBoxLayout(bo2_rel_wrap)
        rel_lay.setContentsMargins(6, 6, 6, 6)
        rel_lay.setSpacing(0)
        self._bo2_relative = Bo2RelativeWidget(compact=True, cars_each_side=4)
        rel_lay.addWidget(self._bo2_relative)
        self._grid_stack.addWidget(bo2_rel_wrap)

        gaps_wrap = QWidget()
        g_lay = QVBoxLayout(gaps_wrap)
        g_lay.setContentsMargins(12, 10, 12, 10)
        g_lay.setSpacing(6)

        ah_top = QHBoxLayout()
        self._lbl_ahead_name = QLabel("P3  RIVAL FRENTE")
        self._lbl_ahead_gap = QLabel("-1.50s")
        ah_top.addWidget(self._lbl_ahead_name)
        ah_top.addStretch()
        ah_top.addWidget(self._lbl_ahead_gap)
        g_lay.addLayout(ah_top)
        self._lbl_ahead_sub = QLabel("MELHOR: --:--.---")
        g_lay.addWidget(self._lbl_ahead_sub)
        self._bar_ahead = GapBarWidget()
        g_lay.addWidget(self._bar_ahead)

        player_box = QFrame()
        player_box.setObjectName("playerGapCard")
        pb_lay = QVBoxLayout(player_box)
        pb_lay.setContentsMargins(12, 8, 12, 8)
        pb_lay.setSpacing(2)
        self._lbl_player_pos = QLabel("P4  PILOTO")
        self._lbl_player_car = QLabel("CARRO ATUAL")
        pb_lay.addWidget(self._lbl_player_pos)
        pb_lay.addWidget(self._lbl_player_car)
        g_lay.addWidget(player_box)

        bh_top = QHBoxLayout()
        self._lbl_behind_name = QLabel("P5  RIVAL TRÁS")
        self._lbl_behind_gap = QLabel("+1.10s")
        bh_top.addWidget(self._lbl_behind_name)
        bh_top.addStretch()
        bh_top.addWidget(self._lbl_behind_gap)
        g_lay.addLayout(bh_top)
        self._lbl_behind_sub = QLabel("MELHOR: --:--.---")
        g_lay.addWidget(self._lbl_behind_sub)
        self._bar_behind = GapBarWidget()
        g_lay.addWidget(self._bar_behind)

        g_lay.addStretch()
        extra_row = QHBoxLayout()
        self._lbl_extra_1 = QLabel("P6  --")
        self._lbl_extra_2 = QLabel("P7  --")
        extra_row.addWidget(self._lbl_extra_1, 1)
        extra_row.addWidget(self._lbl_extra_2, 1)
        g_lay.addLayout(extra_row)
        self._grid_stack.addWidget(gaps_wrap)

        map_wrap = QWidget()
        mp_lay = QVBoxLayout(map_wrap)
        mp_lay.setContentsMargins(6, 6, 6, 6)
        mp_lay.setSpacing(0)
        self._track_map_widget = TrackMapWidget(compact=True)
        mp_lay.addWidget(self._track_map_widget)
        self._grid_stack.addWidget(map_wrap)

        pg_outer.addWidget(self._grid_stack, 1)
        self._set_grid_tab(0)
        lay.addWidget(p_gap, 44)

        p_fuel, f_lay = self._make_panel("GERENCIAMENTO DE COMBUSTÍVEL")
        f_top = QHBoxLayout()
        f_top.setSpacing(12)

        f_left = QVBoxLayout()
        f_left.setSpacing(3)
        f_left.addWidget(self._small_k("COMBUSTÍVEL:"))
        self._lbl_fuel_l = QLabel("0.0 L")
        f_left.addWidget(self._lbl_fuel_l)
        f_left.addSpacing(4)
        f_left.addWidget(self._small_k("MARGEM:"))
        self._lbl_fuel_margin = QLabel("+0.0 VOLTAS")
        f_left.addWidget(self._lbl_fuel_margin)
        f_left.addSpacing(4)
        f_left.addWidget(self._small_k("CONSUMO MÉDIO:"))
        self._lbl_fuel_avg = QLabel("-- L/V")
        f_left.addWidget(self._lbl_fuel_avg)
        f_left.addStretch()
        f_top.addLayout(f_left, 44)

        f_right = QVBoxLayout()
        f_right.setSpacing(4)
        f_right.addWidget(self._small_k("AUTONOMIA:"))
        self._lbl_fuel_laps = QLabel("-- VOLTAS")
        f_right.addWidget(self._lbl_fuel_laps)
        self._fuel_chart = FuelLineChartWidget()
        f_right.addWidget(self._fuel_chart, 1)
        f_top.addLayout(f_right, 56)

        f_lay.addLayout(f_top)
        lay.addWidget(p_fuel, 30)

        p_inc, i_lay = self._make_panel("REGISTRO DE INCIDENTES / DIREÇÃO DE PROVA")
        i_lay.setSpacing(5)
        self._rc_rows: list[QLabel] = []
        for _ in range(5):
            row_f = QFrame()
            row_f.setStyleSheet("background: #19202a; border: 1px solid #25303e; border-radius: 5px;")
            rl = QHBoxLayout(row_f)
            rl.setContentsMargins(9, 5, 9, 5)
            lbl = QLabel("--")
            rl.addWidget(lbl)
            i_lay.addWidget(row_f, 1)
            self._rc_rows.append(lbl)
        lay.addWidget(p_inc, 26)
        return col

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_responsive_scale(force=False)

    def _apply_responsive_scale(self, force: bool = False) -> None:
        s = max(0.85, min(1.85, min(self.width() / 1366.0, self.height() / 768.0)))
        if not force and abs(s - self._scale) < 0.05:
            return
        self._scale = s
        px = lambda base: max(9, int(round(base * s)))

        self._topbar.setFixedHeight(px(58))
        self._lbl_top_left.setStyleSheet(f"color: #c7d4e3; font-size: {px(11)}px; font-weight: 700; border: none;")
        self._lbl_top_right.setStyleSheet(f"color: #b7c4d4; font-size: {px(10.5)}px; font-weight: 700; border: none;")

        hbtn_css = (
            f"QPushButton {{ background-color: #1c2430; color: #cfdbe8; border: 1px solid #2e3b4c; "
            f"border-radius: 6px; padding: {px(5)}px {px(10)}px; font-size: {px(11.5)}px; font-weight: 700; }}"
            f"QPushButton:disabled {{ background-color: #131820; color: #4e5b6e; border-color: #1f2733; }}"
        )
        self._btn_ov.setStyleSheet(hbtn_css)
        self._btn_telemetry.setStyleSheet(hbtn_css)
        self._btn_cfg.setStyleSheet(hbtn_css)
        self._btn_help.setStyleSheet(
            f"QPushButton {{ background-color: #143247; color: #7dd3fc; border: 1px solid #2b6a94; "
            f"border-radius: 6px; padding: {px(5)}px {px(10)}px; font-size: {px(11.5)}px; font-weight: 800; }}"
            f"QPushButton:hover {{ background-color: #1c4763; border-color: #56c8ff; color: #ffffff; }}"
        )
        self._btn_ver.setStyleSheet(
            f"QPushButton {{ background-color: #14261f; color: #4ade80; border: 1px solid #236342; "
            f"border-radius: 6px; padding: {px(5)}px {px(8)}px; font-size: {px(10.5)}px; font-weight: 800; }}"
            f"QPushButton:hover {{ background-color: #1a352a; border-color: #4ade80; color: #ffffff; }}"
        )
        self._btn_fs.setStyleSheet(hbtn_css)
        self._btn_send.setStyleSheet(hbtn_css)
        self._ui_cache.pop("mic_on", None)

        self._lbl_grid_hdr.setStyleSheet(
            f"color: #b7c4d4; font-size: {px(10.5)}px; font-weight: 800; letter-spacing: 0.8px; border: none;"
        )
        self._style_grid_tabs()

        hdr_css = (
            f"QLabel#panelHeader {{ background-color: #1b222c; color: #b7c4d4; font-size: {px(10.5)}px; font-weight: 800; "
            f"letter-spacing: 0.8px; padding: {px(6)}px {px(11)}px; border: none; "
            f"border-top-left-radius: 8px; border-top-right-radius: 8px; border-bottom: 1px solid #263140; }}"
        )
        for h_lbl in self._panel_headers:
            h_lbl.setStyleSheet(hdr_css)

        for k_lbl in self._small_k_labels:
            k_lbl.setStyleSheet(f"color: #8493a6; font-size: {px(9.5)}px; font-weight: 700; border: none; background: transparent;")

        for d_row in self._diag_rows:
            d_row.apply_scale(s)

        self._lbl_last_lap.setStyleSheet(f"color: #f3f7fc; font-size: {px(22)}px; font-weight: 900;")
        self._lbl_best_lap.setStyleSheet(f"color: #c084fc; font-size: {px(22)}px; font-weight: 900;")
        self._delta_frame.setMinimumHeight(px(48))
        self._lbl_delta_hdr.setStyleSheet(f"color: #9ce6b8; font-size: {px(8.5)}px; font-weight: 800; border: none; background: transparent;")
        self._ui_cache.pop("delta_pos", None)

        for f, lk, lv, vcol in self._sector_pills:
            f.setMaximumHeight(px(34))
            lk.setStyleSheet(f"color: #8b99ab; font-size: {px(9.5)}px; font-weight: 700; border: none; background: transparent;")
            lv.setStyleSheet(f"color: {vcol}; font-size: {px(11)}px; font-weight: 800; border: none; background: transparent;")

        for b in self._quick_buttons:
            kind = b.property("qkind")
            if kind == "pit":
                bg, brd, fg = "#242219", "#5c4c24", "#ffd978"
            elif kind == "danger":
                bg, brd, fg = "#33171c", "#8f2c38", "#ff9aa4"
            else:
                bg, brd, fg = "#1c2432", "#314159", "#cfe2f7"
            b.setStyleSheet(
                f"QPushButton {{ background: {bg}; color: {fg}; border: 1px solid {brd}; border-radius: 6px; "
                f"padding: {px(5)}px {px(8)}px; font-size: {px(10.5)}px; font-weight: 700; }}"
                f"QPushButton:hover {{ border-color: #56c8ff; background: #263344; }}"
                f"QPushButton:disabled {{ background: #131820; color: #4e5b6e; border-color: #1f2733; }}"
            )

        self._ed_cmd.setStyleSheet(
            f"QLineEdit {{ background-color: #10151c; color: #eef3f8; border: 1px solid #293444; "
            f"border-radius: 6px; padding: {px(6)}px {px(10)}px; font-size: {px(11.5)}px; }}"
            f"QLineEdit:disabled {{ background-color: #0f141b; color: #566477; border-color: #1c2430; }}"
        )

        self._lbl_ahead_name.setStyleSheet(f"color: #eef3f8; font-size: {px(12)}px; font-weight: 800;")
        self._lbl_ahead_gap.setStyleSheet(f"color: #2fd675; font-size: {px(14)}px; font-weight: 900;")
        self._lbl_ahead_sub.setStyleSheet(f"color: #8493a6; font-size: {px(9.5)}px; font-weight: 600;")
        self._bar_ahead.setFixedHeight(px(9))

        self._lbl_player_pos.setStyleSheet(f"color: #ffffff; font-size: {px(13)}px; font-weight: 900; border: none; background: transparent;")
        self._lbl_player_car.setStyleSheet(f"color: #8ea9c4; font-size: {px(10)}px; font-weight: 700; border: none; background: transparent;")

        self._lbl_behind_name.setStyleSheet(f"color: #eef3f8; font-size: {px(12)}px; font-weight: 800;")
        self._lbl_behind_gap.setStyleSheet(f"color: #e03c4a; font-size: {px(14)}px; font-weight: 900;")
        self._lbl_behind_sub.setStyleSheet(f"color: #8493a6; font-size: {px(9.5)}px; font-weight: 600;")
        self._bar_behind.setFixedHeight(px(9))

        self._lbl_extra_1.setStyleSheet(f"color: #93a2b5; font-size: {px(10.5)}px; font-weight: 700;")
        self._lbl_extra_2.setStyleSheet(f"color: #93a2b5; font-size: {px(10.5)}px; font-weight: 700;")

        self._lbl_fuel_l.setStyleSheet(f"color: #ffffff; font-size: {px(20)}px; font-weight: 900;")
        self._lbl_fuel_laps.setStyleSheet(f"color: #ffffff; font-size: {px(18)}px; font-weight: 900;")
        self._lbl_fuel_avg.setStyleSheet(f"color: #eef3f8; font-size: {px(16)}px; font-weight: 800;")
        self._ui_cache.pop("fuel_m_col", None)
        self._ui_cache.pop("feed_sig", None)
        self._ui_cache.pop("rc_sig", None)

    def _build_overlay_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #141a22; color: #eef3f8; border: 1px solid #2e3b4c; padding: 6px; font-size: 12px; }"
            "QMenu::item { padding: 6px 14px; border-radius: 4px; }"
            "QMenu::item:selected { background: #1f3347; color: #56c8ff; }"
            "QMenu::separator { height: 1px; background: #263140; margin: 5px 8px; }"
        )
        self._ov_actions: dict[str, QAction] = {}
        for oid, lbl in (
            ("standings", "Standings BO2 (Grid + Bandeiras + ±iR)"),
            ("relative", "Relative BO2 (Cores de volta + SOF)"),
            ("spotter_rejoin", "Spotter Visual + Rejoin Helper (bo2)"),
            ("inputs", "Inputs Telemetry 60 Hz (Pedais + Volante)"),
            ("radar", "Radar de Proximidade (Centro · Forza Style)"),
            ("pit_lane", "Pit Lane Bar (Velocidade + Limite + Reparos)"),
            ("delta_bar", "Delta Bar F1 (Melhor + Ótimo)"),
            ("mini_fuel", "Mini Combustível (Tanque + Margem + Box)"),
            ("track_map", "Mapa da Pista + Pit Exit Ghost"),
        ):
            act = QAction(lbl, self)
            act.setCheckable(True)
            act.toggled.connect(lambda checked, k=oid: self._toggle_overlay(k, checked))
            menu.addAction(act)
            self._ov_actions[oid] = act

        menu.addSeparator()
        self._act_ov_unlock = QAction("🔓 Destravar para arrastar posições", self)
        self._act_ov_unlock.setCheckable(True)
        self._act_ov_unlock.toggled.connect(self._toggle_overlay_lock)
        menu.addAction(self._act_ov_unlock)

        act_reset = QAction("↺ Resetar posições padrão (Monitor 1)", self)
        act_reset.triggered.connect(self._reset_overlay_positions)
        menu.addAction(act_reset)
        return menu

    def _sync_overlay_menu_state(self) -> None:
        cfg = self.overlays.get_config()
        for oid, act in self._ov_actions.items():
            act.blockSignals(True)
            act.setChecked(bool((cfg.get(oid) or {}).get("enabled", False)))
            act.blockSignals(False)
        unlocked = not bool(cfg.get("locked", True))
        self._act_ov_unlock.blockSignals(True)
        self._act_ov_unlock.setChecked(unlocked)
        self._act_ov_unlock.setText(
            "🔒 Travar posições (click-through)" if unlocked else "🔓 Destravar para arrastar posições"
        )
        self._act_ov_unlock.blockSignals(False)
        if self._act_tray_lock is not None:
            self._act_tray_lock.blockSignals(True)
            self._act_tray_lock.setChecked(unlocked)
            self._act_tray_lock.setText(
                "🔒 Travar Overlays (click-through)" if unlocked else "🔓 Destravar Overlays"
            )
            self._act_tray_lock.blockSignals(False)
        active_cnt = sum(1 for oid in self._ov_actions if (cfg.get(oid) or {}).get("enabled", False))
        self._btn_ov.setText(f"Overlays ({active_cnt})" if active_cnt else "Overlays")

    def _init_system_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray_icon = self._app_icon
        if tray_icon.isNull():
            logo_path = get_resource_path("assets", "branding", "apex_ai_logo.png")
            if logo_path.is_file():
                tray_icon = QIcon(str(logo_path))
        tray = QSystemTrayIcon(tray_icon, self)
        tray.setToolTip(f"Apex AI v{__version__} — Engenheiro de Corrida")
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #141a22; color: #eef3f8; border: 1px solid #2e3b4c; padding: 6px; font-size: 12px; }"
            "QMenu::item { padding: 6px 14px; border-radius: 4px; }"
            "QMenu::item:selected { background: #1f3347; color: #56c8ff; }"
            "QMenu::separator { height: 1px; background: #263140; margin: 5px 8px; }"
        )
        act_toggle = QAction("Mostrar / Ocultar Painel", self)
        act_toggle.triggered.connect(self._toggle_window_visibility)
        menu.addAction(act_toggle)

        act_lock = QAction("🔓 Destravar Overlays", self)
        act_lock.setCheckable(True)
        act_lock.toggled.connect(self._toggle_overlay_lock)
        menu.addAction(act_lock)
        self._act_tray_lock = act_lock

        act_cfg = QAction("Configurações...", self)
        act_cfg.triggered.connect(self._show_and_open_settings)
        menu.addAction(act_cfg)

        act_tel = QAction("Minhas Corridas & Telemetria...", self)
        act_tel.triggered.connect(self._show_and_open_analytics)
        menu.addAction(act_tel)

        menu.addSeparator()
        act_quit = QAction("Sair do Apex AI", self)
        act_quit.triggered.connect(self._force_quit_app)
        menu.addAction(act_quit)

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray = tray

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._toggle_window_visibility()

    def _toggle_window_visibility(self) -> None:
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.showNormal()
            self.raise_()
            self.activateWindow()

    def _show_and_open_settings(self) -> None:
        if not self.isVisible():
            self.showNormal()
            self.raise_()
            self.activateWindow()
        self._open_settings()

    def _show_and_open_analytics(self) -> None:
        if not self.isVisible():
            self.showNormal()
            self.raise_()
            self.activateWindow()
        self._open_analytics()

    def _open_analytics(self, _checked: bool = False) -> None:
        if self._analytics_dlg is not None and self._analytics_dlg.isVisible():
            self._analytics_dlg.raise_()
            self._analytics_dlg.activateWindow()
            return
        dlg = PostRaceAnalyticsDialog(self.app, parent=self)
        self._analytics_dlg = dlg
        try:
            dlg.exec()
        finally:
            self._analytics_dlg = None
            dlg.deleteLater()

    def request_external_quit(self) -> None:
        self._external_quit_signal.emit()

    def _force_quit_app(self) -> None:
        self._force_quit = True
        qt_app = QApplication.instance()
        if qt_app is not None:
            qt_app.setQuitOnLastWindowClosed(True)
        self.close()
        if qt_app is not None:
            qt_app.quit()

    def closeEvent(self, event) -> None:
        min_to_tray = bool((self.app.get_public_settings().get("ui") or {}).get("minimize_to_tray", False))
        if (
            min_to_tray
            and not self._force_quit
            and self._tray is not None
            and QSystemTrayIcon.isSystemTrayAvailable()
        ):
            event.ignore()
            self.hide()
            self._tray.show()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                try:
                    self._tray.showMessage(
                        "Apex AI",
                        "Continua rodando na bandeja do Windows (canto inferior direito). Clique no ícone para reabrir ou sair.",
                        QSystemTrayIcon.MessageIcon.Information,
                        3500,
                    )
                except Exception:
                    pass
            return
        self._timer.stop()
        self._fast_inputs_timer.stop()
        if self._tray is not None:
            self._tray.hide()
        if self._crash_manager is not None:
            self._crash_manager.set_ui_handler(None)
        self.app.unregister_overlay_callback(self._on_overlays_config_updated)
        self.overlays.close_all()
        super().closeEvent(event)
        qt_app = QApplication.instance()
        if qt_app is not None:
            qt_app.setQuitOnLastWindowClosed(True)
            qt_app.quit()

    def _toggle_overlay(self, oid: str, checked: bool) -> None:
        self.overlays.set_overlay_enabled(oid, checked)
        self.app.apply_settings_update({"overlays": {oid: {"enabled": checked}}, "_silent": True})
        self._sync_overlay_menu_state()

    def _toggle_overlay_lock(self, unlocked: bool) -> None:
        locked = not unlocked
        self.overlays.set_locked(locked)
        self.app.apply_settings_update({"overlays": {"locked": locked}, "_silent": True})
        self._sync_overlay_menu_state()

    def _reset_overlay_positions(self) -> None:
        cfg = self.overlays.reset_positions()
        self.app.apply_settings_update({"overlays": cfg, "_silent": True})
        self._sync_overlay_menu_state()

    def _on_overlay_moved(self, oid: str, x: int, y: int) -> None:
        self.app.apply_settings_update(
            {"overlays": {oid: {"x": x, "y": y}}, "_silent": True, "_skip_overlay_callbacks": True}
        )

    def _on_overlays_config_updated(self, ov_cfg: dict) -> None:
        # Pode ser chamado de thread de voz/IA -> redireciona com seguranca para a thread Qt
        self._overlays_updated_signal.emit(dict(ov_cfg))

    def _apply_overlays_on_ui_thread(self, ov_cfg: dict) -> None:
        self.overlays.apply_config(ov_cfg)
        self._sync_overlay_menu_state()

    def _set_grid_tab(self, index: int) -> None:
        self._grid_stack.setCurrentIndex(index)
        self._style_grid_tabs()

    def _style_grid_tabs(self) -> None:
        cur = self._grid_stack.currentIndex()
        px = lambda base: max(8, int(round(base * self._scale)))
        for idx, btn in enumerate(self._grid_tab_buttons):
            if idx == cur:
                btn.setStyleSheet(
                    f"background: #13689c; color: #ffffff; border: 1px solid #38bdf8; border-radius: 4px; "
                    f"padding: {px(2)}px {px(7)}px; font-size: {px(8.5)}px; font-weight: 800;"
                )
            else:
                btn.setStyleSheet(
                    f"background: #151b23; color: #8b99ab; border: 1px solid #2a3647; border-radius: 4px; "
                    f"padding: {px(2)}px {px(7)}px; font-size: {px(8.5)}px; font-weight: 700;"
                )

    def _on_crash_report(self, report: CrashReport) -> None:
        self._crash_report_signal.emit(report)

    def _show_crash_dialog_on_ui_thread(self, report: object) -> None:
        if not isinstance(report, CrashReport) or self._showing_crash_dialog:
            return
        self._showing_crash_dialog = True
        try:
            dlg = CrashReportDialog(report, parent=self)
            dlg.exec()
        finally:
            self._showing_crash_dialog = False

    def _maybe_show_discord_welcome(self) -> None:
        if not self.isVisible():
            return
        dlg = DiscordWelcomeDialog(parent=self)
        dlg.exec()
        if dlg.dont_show_again:
            self.app.apply_settings_update({"ui": {"show_discord_card": False}, "_silent": True})

    def _refresh_embedded_inputs(self) -> None:
        state = self.app.latest_state
        if state.connected:
            self._embedded_inputs.push_state(state)
        elif self._ui_cache.get("inputs_active", True):
            self._ui_cache["inputs_active"] = False
            self._embedded_inputs.clear()

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def _toggle_mic(self) -> None:
        if self.app.voice is None:
            return
        if self.app.voice.is_running:
            self.app.voice.stop()
        else:
            self.app.voice.start()
        self.app._sync_ptt_running()

    def _open_settings(self, _checked: bool = False, *, focus_api_key: bool = False) -> None:
        was_configured = self.app.strategist.is_configured
        dlg = SettingsDialog(self.app, parent=self, focus_api_key=focus_api_key)
        dlg.exec()
        if was_configured and not self.app.strategist.is_configured:
            self._offline_banner_dismissed = False
        self._sync_ai_banner()

    def _open_help(self, _checked: bool = False) -> None:
        dlg = HelpGuideDialog(
            self.app,
            on_open_api_settings=lambda: self._open_settings(focus_api_key=True),
            on_check_updates=self._check_updates_manual,
            integrity_status=self._integrity_status,
            parent=self,
        )
        dlg.exec()
        self._sync_ai_banner()

    def _check_updates_async(self) -> None:
        def _worker() -> None:
            res = check_for_updates()
            if res.update_available and res.release is not None:
                self._update_available_signal.emit(res.release)

        threading.Thread(target=_worker, name="UpdateCheck", daemon=True).start()

    def _on_version_pill_clicked(self, _checked: bool = False) -> None:
        self._btn_ver.setEnabled(False)
        self._btn_ver.setText("...")

        def _worker() -> None:
            msg = self._check_updates_manual()
            self.app._add_feed("pit", "UPDATE", msg)
            self._version_pill_done_signal.emit()

        threading.Thread(target=_worker, name="ManualUpdateCheck", daemon=True).start()

    def _restore_version_pill(self) -> None:
        self._btn_ver.setText(f"v{__version__}")
        self._btn_ver.setEnabled(True)

    def _check_updates_manual(self) -> str:
        res = check_for_updates()
        if res.error:
            return f"⚠ {res.error}"
        if res.update_available and res.release is not None:
            self._update_available_signal.emit(res.release)
            return f"Nova versão v{res.release.version} encontrada!"
        return f"✓ Você já está na versão mais recente (v{res.current_version})."

    def _show_update_dialog_on_ui_thread(self, release_obj: object) -> None:
        if not isinstance(release_obj, ReleaseInfo):
            return
        dlg = UpdateDialog(
            release_obj,
            on_ready_to_restart=self._close_for_update,
            parent=self if self.isVisible() else None,
        )
        dlg.exec()

    def _close_for_update(self) -> None:
        self._force_quit = True
        self.close()
        qt_app = QApplication.instance()
        if qt_app is not None:
            qt_app.quit()

    def _on_input_submit(self) -> None:
        txt = self._ed_cmd.text().strip()
        if not txt:
            return
        self._ed_cmd.clear()
        self._dispatch_async(txt)

    def _dispatch_async(self, command: str) -> None:
        if not self.app.latest_state.connected:
            return

        def _worker() -> None:
            if command == "__BOX_THIS_LAP__":
                state = self.app.latest_state
                if not state.connected:
                    return
                liters = self.app.pit.set_fuel_to_finish(state)
                if liters is not None:
                    self.app.auto_fuel.notify_manual_override()
                self.app.pit.change_all_tires()
                self.app.pit.send_chat_macro(1)
                liters_txt = f"{liters:.0f} litros" if liters is not None else "combustível padrão"
                confirm_msg = f"Box nesta volta confirmado! {liters_txt} e troca dos quatro pneus selecionados."
                self.app.audio.enqueue_tts(confirm_msg, key=f"box_confirm_{int(datetime.now().timestamp() * 1000)}", category="ai")
                self.app.add_race_control_event(f"BOX CONFIRMADO · {liters_txt.upper()} + 4 PNEUS")
            else:
                self.app.handle_command(command)

        threading.Thread(target=_worker, name="UIAction", daemon=True).start()

    def _refresh_ui(self) -> None:
        state: RaceState = self.app.latest_state
        stint = RulesEngine.estimate_stint_status(state)
        px = lambda base: max(9, int(round(base * self._scale)))
        is_conn = state.connected

        banner_sig = (
            self.app.strategist.is_configured,
            self.app.strategist.last_api_error,
            self._offline_banner_dismissed,
            self._dismissed_api_error,
        )
        if self._ui_cache.get("ai_banner_sig") != banner_sig:
            self._ui_cache["ai_banner_sig"] = banner_sig
            self._sync_ai_banner()

        if self._ui_cache.get("controls_enabled") != is_conn:
            self._ui_cache["controls_enabled"] = is_conn
            for tile in self._tiles.values():
                tile.setEnabled(is_conn)
            for qb in self._quick_buttons:
                qb.setEnabled(is_conn)
            self._ed_cmd.setEnabled(is_conn)
            self._btn_send.setEnabled(is_conn)
            self._ed_cmd.setPlaceholderText(
                "Fale 'Apex...' ou 'Engenheiro...' ou digite um comando (ex: apenas abastecer 50)..."
                if is_conn
                else "Aguardando sessão no iRacing (IA e comandos em standby para não gastar tokens)..."
            )
            if not is_conn:
                self._delta_frame.setStyleSheet(
                    "QFrame#deltaCard { background-color: #161d26; border: 1.5px solid #2b3748; border-radius: 7px; }"
                )
                self._lbl_delta.setStyleSheet(
                    f"color: #64748b; font-size: {px(20)}px; font-weight: 900; border: none; background: transparent;"
                )
            else:
                self._delta_frame.setStyleSheet("")
                self._ui_cache.pop("delta_pos", None)

        if is_conn:
            self._ui_cache["inputs_active"] = True
            env_labels = {
                "online_official": "ONLINE OFICIAL",
                "online_unofficial": "ONLINE",
                "offline": "OFFLINE",
                "mock": "MOCK DATA",
            }
            src_tag = env_labels.get(state.session_environment, "LIVE DATA" if state.source == "iracing" else "MOCK DATA")
            laps_tot = (
                state.timing.current_lap + state.session_laps_remain
                if state.session_laps_remain is not None
                else state.timing.current_lap
            )
            sof_tag = f"  ·  SOF {format_irating_k(state.sof)}" if state.sof > 0 else ""
            ir_tag = ""
            if state.player_irating_delta is not None:
                sign = "+" if state.player_irating_delta >= 0 else ""
                ir_tag = f" ({sign}{state.player_irating_delta} iR)"
            self._lbl_top_left.setText(
                f"APEX AI  ·  {state.session_type.upper()}  ·  "
                f"VOLTA {state.timing.current_lap}/{max(state.timing.current_lap, laps_tot)}{sof_tag}{ir_tag}  ·  {src_tag}"
            )

            rem_str = "--:--:--"
            if state.session_time_remain_sec is not None:
                tot = int(max(0, state.session_time_remain_sec))
                hh, rem = divmod(tot, 3600)
                mm, ss = divmod(rem, 60)
                rem_str = f"{hh:02d}:{mm:02d}:{ss:02d}"
            wind_part = ""
            if state.weather.wind_vel_kph is not None:
                dirs = ("N", "NE", "L", "SE", "S", "SO", "O", "NO")
                d_txt = ""
                if state.weather.wind_dir_deg is not None:
                    d_txt = f" {dirs[int(((state.weather.wind_dir_deg % 360.0) + 22.5) // 45.0) % 8]}"
                wind_part = f"  ·  V:{state.weather.wind_vel_kph:.0f}{d_txt}"
            self._lbl_top_right.setText(
                f"TEMPO: {rem_str}  ·  PISTA: {state.weather.track_temp_c:.1f}°C  ·  "
                f"AR: {state.weather.air_temp_c:.1f}°C  ·  CHUVA: {state.weather.precipitation_pct:.0f}%{wind_part}"
            )
        else:
            self._lbl_top_left.setText("APEX AI  ·  SIMULADOR DESCONECTADO  ·  AGUARDANDO IRACING")
            self._lbl_top_right.setText("FORA DO JOGO  ·  MONITORANDO SDK...")
            if self._fuel_samples:
                self._fuel_samples.clear()
                self._last_lap_for_fuel = -1
                self._fuel_chart.set_points([])
            self._speed_trace.clear()

        mic_on = bool(self.app.voice and self.app.voice.is_running)
        if self._ui_cache.get("mic_on") != mic_on:
            self._ui_cache["mic_on"] = mic_on
            self._btn_mic.setText("● MIC ON" if mic_on else "○ MIC OFF")
            self._btn_mic.setStyleSheet(
                f"background: #173025; color: #57f296; border: 1px solid #2fd675; border-radius: 6px; padding: {px(5)}px {px(9)}px; font-size: {px(10.5)}px; font-weight: 800;"
                if mic_on
                else f"background: #1c2430; color: #8b99ab; border: 1px solid #2e3b4c; border-radius: 6px; padding: {px(5)}px {px(9)}px; font-size: {px(10.5)}px; font-weight: 700;"
            )

        flags = set(state.active_flags)
        laps_rem = state.fuel.laps_remaining
        pit_win = (
            f"JANELA DE PIT: VOLTAS {state.timing.current_lap + max(1, int(laps_rem - 2))}–{state.timing.current_lap + max(1, int(laps_rem))}"
            if laps_rem is not None
            else f"PISTA: {state.track_name.upper()}"
        )
        crit_fuel = (
            laps_rem is not None
            and laps_rem <= self.app.rules.config.low_fuel_laps_critical
            and not fuel_lasts_to_finish(state)
        )
        if not is_conn:
            self._banner.set_banner(
                "offline",
                "SIMULADOR DESCONECTADO · FORA DO JOGO",
                "AGUARDANDO SESSÃO NO IRACING (CORRIDA, TREINO OU TEST DRIVE)",
            )
        elif not state.is_on_track:
            self._banner.set_banner(
                "blue",
                f"NO SIMULADOR (GARAGEM / REPLAY) · {state.track_name.upper()}",
                "CLIQUE EM DRIVE / RACE PARA IR À PISTA",
            )
        elif state.rejoin_active:
            g_str = f"{state.rejoin_gap_sec:.1f}s" if state.rejoin_gap_sec is not None else "LIVRE"
            if state.rejoin_status == "hold":
                self._banner.set_banner("red", f"REJOIN HOLD · TRÁFEGO EM {g_str} · SEGURE FORA!", pit_win)
            elif state.rejoin_status == "caution":
                self._banner.set_banner("yellow", f"REJOIN CAUTION · CARRO A {g_str} · ATENÇÃO!", pit_win)
            else:
                self._banner.set_banner("green", f"REJOIN CLEAR · PISTA LIVRE ({g_str}) · PODE VOLTAR!", pit_win)
        elif "black" in flags or "repair" in flags or crit_fuel:
            if "repair" in flags:
                msg = "BANDEIRA DE REPARO (MEATBALL) · ENTRE NOS BOXES!"
            elif "black" in flags:
                msg = "BANDEIRA PRETA RECEBIDA · VERIFIQUE PENALIDADE"
            else:
                msg = "COMBUSTÍVEL CRÍTICO · BOX NESTA VOLTA"
            self._banner.set_banner("red", msg, pit_win)
        elif flags & {"yellow", "yellow_waving", "caution", "caution_waving"}:
            self._banner.set_banner("yellow", "BANDEIRA AMARELA · ATENÇÃO NA PISTA · REDUZA RISCO", pit_win)
        elif "blue" in flags:
            self._banner.set_banner("blue", "BANDEIRA AZUL · CARRO MAIS RÁPIDO SE APROXIMANDO", pit_win)
        else:
            self._banner.set_banner("green", f"BANDEIRA VERDE · {state.track_name.upper()}", pit_win)

        inc = state.incidents.my_incident_count
        diag = state.diagnostics
        if not is_conn:
            self._car_diag.set_status(0, False)
            self._d_rep_req.set_data("AGUARDANDO", 0, "#64748b")
            self._d_rep_opt.set_data("--", 0, "#64748b")
            self._d_water.set_data("--°C", 0, "#64748b")
            self._d_oil.set_data("--°C", 0, "#64748b")
            self._d_gear.set_data("-- · 0 km/h", 0, "#64748b")
            self._d_rpm.set_data("0 RPM", 0, "#64748b")
            self._d_abs.set_data("--", 0, "#64748b")
        else:
            has_meatball = "repair" in flags
            has_crit = has_meatball or diag.pit_repair_left_sec > 0 or bool(set(diag.engine_warning_labels) & {"temp_agua_alta", "pressao_oleo", "motor_apagado", "temp_oleo_alta"})
            has_warn = diag.pit_opt_repair_left_sec > 0 or (state.incidents.incident_limit is not None and inc >= state.incidents.incident_limit - 3)
            self._car_diag.set_status(2 if has_crit else (1 if has_warn else 0), state.incidents.brake_abs_active)

            if diag.pit_repair_left_sec > 0:
                self._d_rep_req.set_data(f"{diag.pit_repair_left_sec:.0f}s (BOX!)", 100, "#e03c4a")
            elif has_meatball:
                self._d_rep_req.set_data("MEATBALL (BOX!)", 100, "#e03c4a")
            else:
                self._d_rep_req.set_data("OK (0s)", 100, "#2fd675")

            if diag.pit_opt_repair_left_sec > 0:
                self._d_rep_opt.set_data(f"{diag.pit_opt_repair_left_sec:.0f}s", min(100, diag.pit_opt_repair_left_sec * 2), "#f5b82e")
            else:
                self._d_rep_opt.set_data("OK (0s)", 100, "#2fd675")

            if diag.water_temp_c is not None:
                wt = diag.water_temp_c
                w_col = "#e03c4a" if wt >= 112 else ("#f5b82e" if wt >= 102 else "#2fd675")
                self._d_water.set_data(f"{wt:.1f}°C", min(100.0, (wt / 120.0) * 100.0), w_col)
            else:
                self._d_water.set_data("--°C", 0, "#8493a6")

            if diag.oil_temp_c is not None:
                ot = diag.oil_temp_c
                o_col = "#e03c4a" if ot >= 125 else ("#f5b82e" if ot >= 112 else "#2fd675")
                self._d_oil.set_data(f"{ot:.1f}°C", min(100.0, (ot / 135.0) * 100.0), o_col)
            else:
                self._d_oil.set_data("--°C", 0, "#8493a6")

            gear_txt = f"M{state.gear}" if state.gear > 0 else ("R" if state.gear == -1 else "N")
            self._d_gear.set_data(f"{gear_txt} · {int(state.speed_kph)} km/h", min(100, (state.speed_kph / 280.0) * 100), "#2fd675")

            rpm_pct = min(100.0, max(0.0, (state.rpm / 8500.0) * 100.0))
            if diag.engine_warning_labels:
                self._d_rpm.set_data(f"{int(state.rpm)} · ALERTA", rpm_pct, "#e03c4a")
            else:
                self._d_rpm.set_data(f"{int(state.rpm)} RPM", rpm_pct, "#f5b82e" if rpm_pct < 88 else "#e03c4a")

            bias_txt = f"{diag.brake_bias_pct:.1f}%" if diag.brake_bias_pct is not None else "SEM AJUSTE"
            if state.incidents.brake_abs_active:
                self._d_abs.set_data(f"{bias_txt} · ABS ATIVO!", 100, "#e03c4a")
            else:
                self._d_abs.set_data(f"{bias_txt} · ESTÁVEL", diag.brake_bias_pct or 50.0, "#f07c3e")

            badges: list[str] = []
            if diag.tc_level is not None:
                badges.append(f"TC {diag.tc_level:g}")
            if diag.tc2_level is not None:
                badges.append(f"TC2 {diag.tc2_level:g}")
            if diag.abs_level is not None:
                badges.append(f"ABS {diag.abs_level:g}")
            if diag.ers_battery_pct is not None:
                badges.append(f"ERS {diag.ers_battery_pct:.0f}%")
            if diag.drs_status is not None and diag.drs_status > 0:
                if diag.drs_status == 3:
                    badges.append("DRS ATIVO")
                elif diag.drs_status == 2:
                    badges.append("DRS DISP.")
                else:
                    badges.append("DRS ZONA")
            if diag.p2p_remaining is not None:
                badges.append(f"P2P {diag.p2p_remaining}" + (" ON" if diag.p2p_active else ""))
            badge_txt = "  ·  ".join(badges)
            if self._ui_cache.get("car_badges") != badge_txt:
                self._ui_cache["car_badges"] = badge_txt
                self._lbl_car_badges.setText(badge_txt)
                self._lbl_car_badges.setVisible(bool(badge_txt))
        if not is_conn and self._ui_cache.get("car_badges"):
            self._ui_cache["car_badges"] = ""
            self._lbl_car_badges.setVisible(False)

        t = state.tires
        self._tire_fl.set_tire(t.fl.last_pit_temp_c, t.fl.cold_pressure_bar, t.fl.last_pit_wear_pct, t.compound_label, stint.stint_laps)
        self._tire_fr.set_tire(t.fr.last_pit_temp_c, t.fr.cold_pressure_bar, t.fr.last_pit_wear_pct, t.compound_label, stint.stint_laps)
        self._tire_rl.set_tire(t.rl.last_pit_temp_c, t.rl.cold_pressure_bar, t.rl.last_pit_wear_pct, t.compound_label, stint.stint_laps)
        self._tire_rr.set_tire(t.rr.last_pit_temp_c, t.rr.cold_pressure_bar, t.rr.last_pit_wear_pct, t.compound_label, stint.stint_laps)

        self._lbl_last_lap.setText(format_lap_time(state.timing.last_lap_time_sec))
        self._lbl_best_lap.setText(format_lap_time(state.timing.best_lap_time_sec))
        delta = state.timing.delta_to_best_sec
        if delta is None:
            self._lbl_delta.setText("— 0.000s")
        else:
            is_pos = delta > 0
            if self._ui_cache.get("delta_pos") != is_pos:
                self._ui_cache["delta_pos"] = is_pos
                self._delta_frame.setProperty("positive", "true" if is_pos else "false")
                self._delta_frame.style().unpolish(self._delta_frame)
                self._delta_frame.style().polish(self._delta_frame)
                self._lbl_delta.setStyleSheet(
                    f"color: {'#ff5c6c' if is_pos else '#36e885'}; font-size: {px(20)}px; font-weight: 900; border: none; background: transparent;"
                )
            sign = "+" if is_pos else ""
            self._lbl_delta.setText(f"{sign}{delta:.3f}s")

        if is_conn:
            self._s1_lbl[1].setText(f"{int(state.speed_kph)} km/h")
            self._s2_lbl[1].setText(f"{state.timing.lap_dist_pct * 100:.1f}%")
            self._s3_lbl[1].setText(f"{stint.stint_laps}v ({stint.wear_level})")
            self._speed_trace.push_sample(state.speed_kph, state.incidents.brake_abs_active)
        else:
            self._s1_lbl[1].setText("-- km/h")
            self._s2_lbl[1].setText("--%")
            self._s3_lbl[1].setText("--")

        voice = self.app.voice
        speaking = self.app.audio.is_speaking
        rms = voice.last_rms if (voice and is_conn) else 0.0
        if not is_conn:
            v_status = "ENG AUDIO FEED · STANDBY (AGUARDANDO SESSÃO NO IRACING)"
            speaking = False
        elif voice and voice.is_ptt_active:
            v_status = "ENG AUDIO FEED · ● PTT ATIVO (SOLTE PARA ENVIAR)"
        elif speaking:
            v_status = "ENG AUDIO FEED · FALANDO NO RÁDIO"
        elif voice and voice.is_running:
            if voice.mode == "ptt":
                v_status = f"ENG AUDIO FEED · PTT PRONTO ({format_ptt_binding(self.app.ptt.binding).upper()})"
            elif voice.mode == "both":
                v_status = f"ENG AUDIO FEED · '{voice.wake_words[0].upper()}' + PTT ({format_ptt_binding(self.app.ptt.binding).upper()})"
            else:
                v_status = f"ENG AUDIO FEED · OUVINDO '{voice.wake_words[0].upper()}'"
        else:
            v_status = "ENG AUDIO FEED · MICROFONE PAUSADO"
        self._waveform.push_level(rms=max(rms, 0.35 if (is_conn and voice and voice.is_ptt_active) else rms), speaking=speaking, status_text=v_status)

        feed = self.app.get_recent_feed()[-5:]
        feed_sig = tuple((f["time"], f["kind"], f["text"]) for f in feed)
        if self._ui_cache.get("feed_sig") != feed_sig:
            self._ui_cache["feed_sig"] = feed_sig
            feed_rev = list(reversed(feed))
            for i, lbl in enumerate(self._transcript_labels):
                if i < len(feed_rev):
                    item = feed_rev[i]
                    prefix = "[PILOTO]" if item["kind"] == "pilot" else ("[PIT]" if item["kind"] == "pit" else "[ENG]")
                    col = "#7ee8a8" if item["kind"] == "pilot" else ("#f5c518" if item["kind"] == "pit" else "#dce6f2")
                    lbl.setStyleSheet(f"color: {col}; font-size: {px(11)}px; padding: 1px 2px;")
                    lbl.setText(f"{item['time']} {prefix}: {item['text']}")
                else:
                    lbl.setText("")

        cur_tab = self._grid_stack.currentIndex()
        if cur_tab == 0:
            self._bo2_standings.set_state(state)
        elif cur_tab == 1:
            self._bo2_relative.set_state(state)
        elif cur_tab == 3:
            pts = self.app.get_track_map_points(state.track_name) if is_conn else None
            self._track_map_widget.set_state(state, track_points=pts)

        if not is_conn:
            self._lbl_ahead_name.setText("AGUARDANDO SESSÃO")
            self._lbl_ahead_gap.setText("--")
            self._lbl_ahead_sub.setText("--")
            self._bar_ahead.set_delta(0.0)
            self._lbl_player_pos.setText("FORA DO JOGO")
            self._lbl_player_car.setText("AGUARDANDO IRACING")
            self._lbl_behind_name.setText("--")
            self._lbl_behind_gap.setText("--")
            self._lbl_behind_sub.setText("--")
            self._bar_behind.set_delta(0.0)
            self._lbl_extra_1.setText("P--  --")
            self._lbl_extra_2.setText("P--  --")
        else:
            my_last = state.timing.last_lap_time_sec
            if state.rival_ahead:
                ra = state.rival_ahead
                pit_s = "  [PIT]" if ra.on_pit_road else ""
                self._lbl_ahead_name.setText(f"P{ra.position}  {ra.driver_name.upper()}{pit_s}")
                self._lbl_ahead_gap.setText(f"-{abs(ra.gap_to_player_sec):.2f}s" if ra.gap_to_player_sec is not None else "--")
                if my_last and ra.last_lap_time_sec:
                    diff_a = ra.last_lap_time_sec - my_last  # positivo = voce foi mais rapido (ganhou tempo)
                    tag_a = f"GANHO: +{diff_a:.2f}s/v" if diff_a >= 0 else f"PERDA: {diff_a:.2f}s/v"
                    self._lbl_ahead_sub.setText(f"{tag_a}  ·  MELHOR: {format_lap_time(ra.best_lap_time_sec)}")
                    self._bar_ahead.set_delta(max(-1.0, min(1.0, diff_a / 1.0)))
                else:
                    self._lbl_ahead_sub.setText(f"MELHOR: {format_lap_time(ra.best_lap_time_sec)}")
                    self._bar_ahead.set_delta(0.0)
            else:
                self._lbl_ahead_name.setText("LÍDER DA CORRIDA")
                self._lbl_ahead_gap.setText("--")
                self._lbl_ahead_sub.setText("AR LIMPO À FRENTE")
                self._bar_ahead.set_delta(0.0)

            if state.player_position > 0:
                self._lbl_player_pos.setText(f"P{state.player_position}  VOCÊ (P{state.player_position}/{state.total_cars})")
            else:
                self._lbl_player_pos.setText(f"VOCÊ  ·  {state.session_type.upper()}")
            self._lbl_player_car.setText(f"{state.car_name.upper()}  ·  INC: {inc}x")

            if state.rival_behind:
                rb = state.rival_behind
                pit_s = "  [PIT]" if rb.on_pit_road else ""
                self._lbl_behind_name.setText(f"P{rb.position}  {rb.driver_name.upper()}{pit_s}")
                self._lbl_behind_gap.setText(f"+{abs(rb.gap_to_player_sec):.2f}s" if rb.gap_to_player_sec is not None else "--")
                if my_last and rb.last_lap_time_sec:
                    diff_b = rb.last_lap_time_sec - my_last  # positivo = abrindo vantagem, negativo = rival chegando
                    tag_b = f"ABRINDO: +{diff_b:.2f}s/v" if diff_b >= 0 else f"CHEGANDO: {diff_b:.2f}s/v"
                    self._lbl_behind_sub.setText(f"{tag_b}  ·  MELHOR: {format_lap_time(rb.best_lap_time_sec)}")
                    self._bar_behind.set_delta(max(-1.0, min(1.0, diff_b / 1.0)))
                else:
                    self._lbl_behind_sub.setText(f"MELHOR: {format_lap_time(rb.best_lap_time_sec)}")
                    self._bar_behind.set_delta(0.0)
            else:
                self._lbl_behind_name.setText("SEM CARRO ATRÁS")
                self._lbl_behind_gap.setText("--")
                self._lbl_behind_sub.setText("--")
                self._bar_behind.set_delta(0.0)

            extras = [r for r in state.rivals if r.position > state.player_position + 1][:2]
            self._lbl_extra_1.setText(
                f"P{extras[0].position} {extras[0].driver_name.split()[-1].upper()}  +{abs(extras[0].gap_to_player_sec or 0):.2f}s"
                if len(extras) >= 1
                else "P--  --"
            )
            self._lbl_extra_2.setText(
                f"P{extras[1].position} {extras[1].driver_name.split()[-1].upper()}  +{abs(extras[1].gap_to_player_sec or 0):.2f}s"
                if len(extras) >= 2
                else "P--  --"
            )

        if is_conn:
            self._lbl_fuel_l.setText(f"{state.fuel.level_l:.1f} L")
            self._lbl_fuel_laps.setText(f"{laps_rem:.1f} VOLTAS" if laps_rem is not None else "-- VOLTAS")
            self._lbl_fuel_avg.setText(f"{state.fuel.avg_per_lap_l:.2f} L/V" if state.fuel.avg_per_lap_l else "-- L/V")

            if laps_rem is not None and state.session_laps_remain is not None:
                margin = laps_rem - state.session_laps_remain
                m_sign = "+" if margin >= 0 else ""
                m_col = "#2fd675" if margin >= 0.5 else ("#f5b82e" if margin >= -1.0 else "#e03c4a")
                self._lbl_fuel_margin.setText(f"{m_sign}{margin:.1f} VOLTAS")
                if self._ui_cache.get("fuel_m_col") != m_col:
                    self._ui_cache["fuel_m_col"] = m_col
                    self._lbl_fuel_margin.setStyleSheet(f"color: {m_col}; font-size: {px(13.5)}px; font-weight: 800;")
            else:
                self._lbl_fuel_margin.setText("PLANO A")

            if not self._fuel_samples or abs(self._fuel_samples[-1] - state.fuel.level_l) >= 0.4 or state.timing.current_lap != self._last_lap_for_fuel:
                self._last_lap_for_fuel = state.timing.current_lap
                self._fuel_samples.append(round(state.fuel.level_l, 2))
                self._fuel_chart.set_points(list(self._fuel_samples))
        else:
            self._lbl_fuel_l.setText("-- L")
            self._lbl_fuel_laps.setText("-- VOLTAS")
            self._lbl_fuel_avg.setText("-- L/V")
            self._lbl_fuel_margin.setText("AGUARDANDO")
            if self._ui_cache.get("fuel_m_col") != "#64748b":
                self._ui_cache["fuel_m_col"] = "#64748b"
                self._lbl_fuel_margin.setStyleSheet(f"color: #64748b; font-size: {px(13.5)}px; font-weight: 800;")

        rc_events = self.app.get_race_control_log()[-5:]
        rc_sig = tuple((e["time"], e["text"]) for e in rc_events)
        if self._ui_cache.get("rc_sig") != rc_sig:
            self._ui_cache["rc_sig"] = rc_sig
            rc_rev = list(reversed(rc_events))
            for i, lbl in enumerate(self._rc_rows):
                if i < len(rc_rev):
                    ev = rc_rev[i]
                    lbl.setText(f"{ev['time']} · {ev['text']}")
                    lbl.setStyleSheet(
                        f"color: {'#f5c518' if i == 0 else '#9ba9bc'}; font-size: {px(10)}px; font-weight: 700; border: none; background: transparent;"
                    )
                else:
                    lbl.setText("SEM OCORRÊNCIAS REGISTRADAS")
                    lbl.setStyleSheet(f"color: #5b6778; font-size: {px(10)}px; font-weight: 600; border: none; background: transparent;")


def run_desktop_app(
    app: RaceEngineerApp,
    on_ready=None,
    crash_manager: GlobalCrashManager | None = None,
    single_instance=None,
) -> int:
    """Inicia a janela nativa PySide6 (inicializa Qt6/COM STA antes das threads de audio/telemetria)."""
    qt_app = QApplication.instance() or QApplication(sys.argv)
    gc_guard = QtMainThreadGCGuard(interval_ms=10_000)
    gc_guard.install(qt_app)
    fam = load_app_fonts()
    qt_app.setFont(QFont(fam, 9))
    if on_ready is not None:
        on_ready()
    win = PitWallWindow(app, crash_manager=crash_manager)
    if single_instance is not None:
        single_instance.set_quit_callback(win.request_external_quit)
    if win._tray is not None and QSystemTrayIcon.isSystemTrayAvailable():
        qt_app.setQuitOnLastWindowClosed(False)
    start_tray = bool((app.get_public_settings().get("ui") or {}).get("start_minimized_to_tray", False))
    if start_tray and win._tray is not None and QSystemTrayIcon.isSystemTrayAvailable():
        win.hide()
    else:
        win.show()
        win.raise_()
        win.activateWindow()
    try:
        return qt_app.exec()
    finally:
        if single_instance is not None:
            single_instance.set_quit_callback(None)
        if crash_manager is not None:
            crash_manager.set_ui_handler(None)
        app.stop()
        gc_guard.uninstall()
