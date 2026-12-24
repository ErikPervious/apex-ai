from __future__ import annotations

from datetime import datetime
import statistics
import threading
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
try:
    from shiboken6 import isValid as _qt_is_valid
except ImportError:  # pragma: no cover
    def _qt_is_valid(_obj: object) -> bool:
        return True

from src.telemetry.session_store import SessionStore
from src.telemetry.state import format_lap_time
from src.ui.desktop.assets import FONT_FAMILY, make_font

if TYPE_CHECKING:
    from src.main import RaceEngineerApp


class LapTimesChartWidget(QWidget):
    """Grafico QPainter de tempos volta a volta com linha de PB e marcadores de volta suja."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._laps: list[dict[str, Any]] = []
        self._best_sec: float | None = None
        self.setMinimumHeight(185)

    def set_laps(self, laps: list[dict[str, Any]], best_sec: float | None = None) -> None:
        self._laps = list(laps)
        self._best_sec = best_sec
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w, h = float(self.width()), float(self.height())

        p.setBrush(QColor("#111722"))
        p.setPen(QPen(QColor("#233042"), 1.0))
        p.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), 8.0, 8.0)

        p.setPen(QColor("#94a3b8"))
        p.setFont(make_font(pixel_size=10, weight=QFont.Weight.Bold))
        p.drawText(QRectF(14, 10, w - 28, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "EVOLUÇÃO VOLTA A VOLTA")

        valid = [l for l in self._laps if isinstance(l, dict) and l.get("lap_time_sec") and float(l["lap_time_sec"]) > 15.0]
        if len(valid) < 1:
            p.setPen(QColor("#64748b"))
            p.setFont(make_font(pixel_size=11, weight=QFont.Weight.Medium))
            p.drawText(QRectF(12, 28, w - 24, h - 38), Qt.AlignmentFlag.AlignCenter, "Sem voltas cronometradas nesta sessão.")
            return

        times = [float(l["lap_time_sec"]) for l in valid]
        core = list(times)
        if len(core) >= 3:
            med = statistics.median(core)
            filtered = [t for t in core if med * 0.65 <= t <= med * 1.35]
            if filtered:
                core = filtered
        ref_min = min(core)
        ref_max = min(max(core), ref_min + 12.0) if (max(core) - ref_min) > 12.0 else max(core)
        if abs(ref_max - ref_min) < 0.5:
            ref_min -= 0.5
            ref_max += 0.5
        pad_t, pad_b, pad_l, pad_r = 36.0, 26.0, 62.0, 18.0
        cw = max(40.0, w - pad_l - pad_r)
        ch = max(40.0, h - pad_t - pad_b)

        p.setFont(make_font(pixel_size=9, weight=QFont.Weight.Medium))
        for step in range(4):
            frac = step / 3.0
            y = pad_t + ch * frac
            val = ref_max - frac * (ref_max - ref_min)
            p.setPen(QPen(QColor("#1e293b"), 1.0))
            p.drawLine(QPointF(pad_l, y), QPointF(w - pad_r, y))
            p.setPen(QColor("#64748b"))
            p.drawText(QRectF(6, y - 8, pad_l - 12, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, format_lap_time(val)[:8])

        def _xy(idx: int, sec: float) -> QPointF:
            x = pad_l + (cw * (idx / max(1, len(valid) - 1))) if len(valid) > 1 else (pad_l + cw * 0.5)
            clamped = max(ref_min, min(ref_max, sec))
            y = pad_t + ch * (1.0 - (clamped - ref_min) / max(1e-6, ref_max - ref_min))
            return QPointF(x, y)

        if self._best_sec is not None and ref_min <= self._best_sec <= ref_max:
            pb_y = _xy(0, self._best_sec).y()
            p.setPen(QPen(QColor("#c084fc"), 1.2, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(pad_l, pb_y), QPointF(w - pad_r, pb_y))

        path = QPainterPath()
        pts: list[tuple[QPointF, dict[str, Any]]] = []
        for idx, l in enumerate(valid):
            pt = _xy(idx, float(l["lap_time_sec"]))
            pts.append((pt, l))
            if idx == 0:
                path.moveTo(pt)
            else:
                path.lineTo(pt)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#38bdf8"), 2.2))
        p.drawPath(path)

        for idx, (pt, l) in enumerate(pts):
            is_clean = bool(l.get("clean")) and not bool(l.get("in_pit"))
            is_pb = is_clean and self._best_sec is not None and abs(float(l["lap_time_sec"]) - self._best_sec) < 0.005
            col = QColor("#c084fc") if is_pb else (QColor("#22c55e") if is_clean else QColor("#f59e0b"))
            p.setBrush(col)
            p.setPen(QPen(QColor("#0c1016"), 1.4))
            p.drawEllipse(pt, 4.5 if is_pb else 3.6, 4.5 if is_pb else 3.6)

            raw_ln = l.get("lap")
            lap_int = int(raw_ln) if isinstance(raw_ln, (int, float)) else (idx + 1)
            if len(valid) <= 14 or lap_int % 2 == 0:
                p.setPen(QColor("#64748b"))
                p.setFont(make_font(pixel_size=8, weight=QFont.Weight.Medium))
                p.drawText(QRectF(pt.x() - 12, h - pad_b + 5, 24, 14), Qt.AlignmentFlag.AlignCenter, f"V{lap_int}")


class CornerPotentialChartWidget(QWidget):
    """Barras horizontais com o potencial de ganho de tempo (s) por curva."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._corners: list[dict[str, Any]] = []
        self.setMinimumHeight(185)

    def set_corners(self, corners: list[dict[str, Any]]) -> None:
        self._corners = sorted(
            [c for c in corners if isinstance(c, dict) and c.get("potential_gain_sec") is not None],
            key=lambda c: float(c.get("potential_gain_sec") or 0.0),
            reverse=True,
        )[:7]
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w, h = float(self.width()), float(self.height())

        p.setBrush(QColor("#111722"))
        p.setPen(QPen(QColor("#233042"), 1.0))
        p.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), 8.0, 8.0)

        p.setPen(QColor("#94a3b8"))
        p.setFont(make_font(pixel_size=10, weight=QFont.Weight.Bold))
        p.drawText(QRectF(14, 10, w - 28, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "POTENCIAL DE GANHO POR CURVA")

        if not self._corners:
            p.setPen(QColor("#64748b"))
            p.setFont(make_font(pixel_size=11, weight=QFont.Weight.Medium))
            p.drawText(QRectF(12, 28, w - 24, h - 38), Qt.AlignmentFlag.AlignCenter, "Sem zonas de curva suficientes.")
            return

        max_gain = max((float(c.get("potential_gain_sec") or 0.0) for c in self._corners), default=0.1)
        max_gain = max(0.15, max_gain)
        top_y = 34.0
        row_h = min(23.0, (h - top_y - 12.0) / max(1, len(self._corners)))
        bar_x = 50.0
        bar_max_w = max(40.0, w - bar_x - 62.0)

        for idx, c in enumerate(self._corners):
            gain = max(0.0, float(c.get("potential_gain_sec") or 0.0))
            y = top_y + idx * row_h
            p.setPen(QColor("#e2e8f0"))
            p.setFont(make_font(pixel_size=10, weight=QFont.Weight.Bold))
            p.drawText(QRectF(12, y, 34, row_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"C{c.get('corner_id')}")

            track_r = QRectF(bar_x, y + row_h * 0.25, bar_max_w, max(7.0, row_h * 0.48))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#1e293b"))
            p.drawRoundedRect(track_r, 4.0, 4.0)

            frac = min(1.0, gain / max_gain)
            fill_col = QColor("#ef4444" if gain >= 0.40 else ("#f59e0b" if gain >= 0.18 else "#22c55e"))
            fill_r = QRectF(bar_x, track_r.top(), max(4.0, bar_max_w * frac), track_r.height())
            p.setBrush(fill_col)
            p.drawRoundedRect(fill_r, 4.0, 4.0)

            p.setPen(fill_col.lighter(120))
            p.setFont(make_font(pixel_size=9.5, weight=QFont.Weight.Bold))
            p.drawText(QRectF(bar_x + bar_max_w + 6, y, 48, row_h), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"+{gain:.2f}s")


class PostRaceAnalyticsDialog(QDialog):
    """Tela pos-corrida 'Minhas Corridas & Telemetria' com graficos QPainter e Debriefing IA."""

    _debrief_ready = Signal(int, str)

    def __init__(self, app: RaceEngineerApp, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.app = app
        self._store: SessionStore = app.session_store
        self._env_filter: str = "all"
        self._catalog: list[dict[str, Any]] = []
        self._sessions: list[dict[str, Any]] = []
        self._current_session_data: dict[str, Any] = {}
        self._current_profile_data: dict[str, Any] | None = None
        self._last_debrief_text: str = ""
        self._generating = False
        self._debrief_seq = 0
        self._closed = False
        self._debrief_ready.connect(self._on_debrief_ready)

        self.setWindowTitle("Minhas Corridas & Telemetria — Apex AI")
        self.resize(1280, 800)
        self.setMinimumSize(1020, 680)
        self.setStyleSheet(
            f"""
            QDialog {{ background: #0c1016; color: #eef3f8; font-family: '{FONT_FAMILY}'; }}
            QFrame#sidebar {{ background: #11161f; border: 1px solid #202c3d; border-radius: 10px; }}
            QFrame#card {{ background: #141a23; border: 1px solid #233042; border-radius: 9px; }}
            QComboBox {{ background: #18202c; color: #eef3f8; border: 1px solid #2c3a4f; border-radius: 6px; padding: 6px 8px; font-size: 11.5px; }}
            QListWidget {{ background: #0f141c; color: #dce6f2; border: 1px solid #202c3d; border-radius: 7px; padding: 4px; outline: none; }}
            QListWidget::item {{ padding: 8px 9px; border-radius: 6px; margin-bottom: 3px; border: 1px solid transparent; }}
            QListWidget::item:selected {{ background: #172b3f; border: 1px solid #38bdf8; color: #ffffff; }}
            QListWidget::item:hover:!selected {{ background: #17202c; }}
            QPushButton {{ background: #1c2635; color: #dce6f2; border: 1px solid #2f4057; border-radius: 6px; padding: 6px 12px; font-size: 11px; font-weight: 700; }}
            QPushButton:hover {{ background: #263449; border-color: #38bdf8; }}
            QPushButton#primary {{ background: #0f5f8f; border-color: #38bdf8; color: #ffffff; }}
            QPushButton#primary:hover {{ background: #1577b2; }}
            QTableWidget {{ background: #111722; color: #e2e8f0; border: 1px solid #233042; border-radius: 7px; gridline-color: #1f2a3a; font-size: 11px; }}
            QHeaderView::section {{ background: #18212e; color: #94a3b8; border: none; border-bottom: 1px solid #253347; padding: 5px 6px; font-size: 9.5px; font-weight: 800; }}
            QScrollBar:vertical {{ background: #0e131b; width: 8px; border-radius: 4px; margin: 2px; }}
            QScrollBar::handle:vertical {{ background: #2a394f; border-radius: 4px; min-height: 24px; }}
            QScrollBar::handle:vertical:hover {{ background: #3b5170; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
            QScrollBar:horizontal {{ background: #0e131b; height: 8px; border-radius: 4px; margin: 2px; }}
            QScrollBar::handle:horizontal {{ background: #2a394f; border-radius: 4px; min-width: 24px; }}
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; }}
            """
        )

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(12)

        sb = QFrame()
        sb.setObjectName("sidebar")
        sb.setFixedWidth(268)
        sb_lay = QVBoxLayout(sb)
        sb_lay.setContentsMargins(12, 12, 12, 12)
        sb_lay.setSpacing(8)

        lbl_t = QLabel("MINHAS CORRIDAS")
        lbl_t.setStyleSheet("color: #56c8ff; font-size: 12px; font-weight: 800; letter-spacing: 0.9px; border: none;")
        sb_lay.addWidget(lbl_t)

        self._cb_combo = QComboBox()
        self._cb_combo.currentIndexChanged.connect(self._on_combo_changed)
        sb_lay.addWidget(self._cb_combo)

        filt_row = QHBoxLayout()
        filt_row.setSpacing(4)
        self._filter_btns: dict[str, QPushButton] = {}
        for key, lbl in (("all", "Todas"), ("online_official", "Online"), ("offline", "Offline")):
            btn = QPushButton(lbl)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, k=key: self._set_env_filter(k))
            self._filter_btns[key] = btn
            filt_row.addWidget(btn)
        sb_lay.addLayout(filt_row)

        self._list_sessions = QListWidget()
        self._list_sessions.currentRowChanged.connect(self._on_session_selected)
        sb_lay.addWidget(self._list_sessions, 1)

        root.addWidget(sb)

        main = QVBoxLayout()
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(10)

        hdr = QFrame()
        hdr.setObjectName("card")
        h_lay = QHBoxLayout(hdr)
        h_lay.setContentsMargins(14, 10, 14, 10)
        h_left = QVBoxLayout()
        h_left.setSpacing(2)
        self._lbl_title = QLabel("Selecione uma sessão")
        self._lbl_title.setStyleSheet("color: #f8fafc; font-size: 16px; font-weight: 800; border: none;")
        self._lbl_subtitle = QLabel("Histórico salvo localmente em data/sessions/")
        self._lbl_subtitle.setStyleSheet("color: #8ea0b5; font-size: 11px; border: none;")
        h_left.addWidget(self._lbl_title)
        h_left.addWidget(self._lbl_subtitle)
        h_lay.addLayout(h_left, 1)

        self._lbl_env_badge = QLabel("—")
        self._lbl_env_badge.setStyleSheet(
            "background: #1c2635; color: #cbd5e1; border: 1px solid #314259; border-radius: 6px; padding: 4px 10px; font-size: 10px; font-weight: 800;"
        )
        h_lay.addWidget(self._lbl_env_badge)
        main.addWidget(hdr)

        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(9)
        self._kpi_vals: dict[str, QLabel] = {}
        self._kpi_subs: dict[str, QLabel] = {}
        for k, title, col in (
            ("pb", "MELHOR VOLTA (PB)", "#c084fc"),
            ("avg", "RITMO MÉDIO LIMPO", "#38bdf8"),
            ("sigma", "CONSISTÊNCIA (σ)", "#4ade80"),
            ("inc", "INCIDENTES", "#fbbf24"),
            ("press", "ONLINE vs OFFLINE", "#f472b6"),
        ):
            card = QFrame()
            card.setObjectName("card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 9, 12, 9)
            cl.setSpacing(2)
            lt = QLabel(title)
            lt.setStyleSheet("color: #7d90a7; font-size: 9px; font-weight: 800; letter-spacing: 0.6px; border: none;")
            lv = QLabel("--")
            lv.setStyleSheet(f"color: {col}; font-size: 18px; font-weight: 800; border: none;")
            ls = QLabel("—")
            ls.setStyleSheet("color: #8ea0b5; font-size: 9.5px; border: none;")
            cl.addWidget(lt)
            cl.addWidget(lv)
            cl.addWidget(ls)
            self._kpi_vals[k] = lv
            self._kpi_subs[k] = ls
            kpi_row.addWidget(card, 1)
        main.addLayout(kpi_row)

        charts_row = QHBoxLayout()
        charts_row.setSpacing(10)
        self._chart_laps = LapTimesChartWidget()
        self._chart_corners = CornerPotentialChartWidget()
        charts_row.addWidget(self._chart_laps, 58)
        charts_row.addWidget(self._chart_corners, 42)
        main.addLayout(charts_row, 38)

        self._tbl_corners = QTableWidget(0, 7)
        self._tbl_corners.setHorizontalHeaderLabels(["CURVA", "PASS.", "ENTRADA", "APEX", "SAÍDA", "MELHOR", "POTENCIAL"])
        hdr_v = self._tbl_corners.horizontalHeader()
        hdr_v.setMinimumSectionSize(56)
        hdr_v.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._tbl_corners.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._tbl_corners.verticalHeader().setVisible(False)
        self._tbl_corners.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tbl_corners.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._tbl_corners.setAlternatingRowColors(False)
        main.addWidget(self._tbl_corners, 30)

        deb_card = QFrame()
        deb_card.setObjectName("card")
        deb_card.setMinimumHeight(138)
        dl = QVBoxLayout(deb_card)
        dl.setContentsMargins(13, 10, 13, 10)
        dl.setSpacing(6)
        dh = QHBoxLayout()
        lbl_deb_h = QLabel("DEBRIEFING DO ENGENHEIRO IA")
        lbl_deb_h.setStyleSheet("color: #56c8ff; font-size: 10.5px; font-weight: 800; letter-spacing: 0.7px; border: none;")
        dh.addWidget(lbl_deb_h)
        dh.addStretch()
        self._btn_gen_deb = QPushButton("Gerar Debriefing IA")
        self._btn_gen_deb.setObjectName("primary")
        self._btn_gen_deb.clicked.connect(self._generate_debrief_async)
        dh.addWidget(self._btn_gen_deb)
        self._btn_speak_deb = QPushButton("Ouvir Debriefing")
        self._btn_speak_deb.clicked.connect(self._speak_debrief)
        self._btn_speak_deb.setEnabled(False)
        dh.addWidget(self._btn_speak_deb)
        dl.addLayout(dh)

        self._lbl_debrief = QLabel("Clique em 'Gerar Debriefing IA' para receber 4 pontos objetivos sobre ritmo, consistência e curvas.")
        self._lbl_debrief.setWordWrap(True)
        self._lbl_debrief.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._lbl_debrief.setStyleSheet("color: #dce6f2; font-size: 11.5px; border: none; background: transparent; padding: 2px;")
        deb_scroll = QScrollArea()
        deb_scroll.setWidgetResizable(True)
        deb_scroll.setMinimumHeight(88)
        deb_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        deb_scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        deb_scroll.setWidget(self._lbl_debrief)
        dl.addWidget(deb_scroll, 1)
        main.addWidget(deb_card, 20)

        root.addLayout(main, 1)

        self._style_filter_buttons()
        self.reload_catalog()

    def closeEvent(self, event) -> None:
        self._closed = True
        self._debrief_seq += 1
        super().closeEvent(event)

    def _style_filter_buttons(self) -> None:
        for k, btn in self._filter_btns.items():
            if k == self._env_filter:
                btn.setStyleSheet("background: #13689c; color: #ffffff; border: 1px solid #38bdf8; border-radius: 5px; padding: 4px 6px; font-size: 10.5px; font-weight: 800;")
            else:
                btn.setStyleSheet("background: #17202c; color: #8ea0b5; border: 1px solid #283548; border-radius: 5px; padding: 4px 6px; font-size: 10.5px; font-weight: 700;")

    def _set_env_filter(self, key: str) -> None:
        self._env_filter = key
        self._style_filter_buttons()
        self._populate_sessions()

    def _reset_session_view(self, title: str, subtitle: str) -> None:
        self._debrief_seq += 1
        self._generating = False
        self._current_session_data = {}
        self._last_debrief_text = ""
        self._lbl_title.setText(title)
        self._lbl_subtitle.setText(subtitle)
        self._lbl_env_badge.setText("—")
        self._lbl_env_badge.setStyleSheet(
            "background: #1c2635; color: #cbd5e1; border: 1px solid #314259; border-radius: 6px; padding: 4px 10px; font-size: 10px; font-weight: 800;"
        )
        for k in self._kpi_vals:
            self._kpi_vals[k].setText("--")
            self._kpi_subs[k].setText("—")
        self._chart_laps.set_laps([])
        self._chart_corners.set_corners([])
        self._tbl_corners.setRowCount(0)
        self._btn_gen_deb.setText("Gerar Debriefing IA")
        self._btn_gen_deb.setEnabled(False)
        self._btn_speak_deb.setEnabled(False)
        self._lbl_debrief.setText("Nenhuma sessão selecionada.")

    def reload_catalog(self) -> None:
        self._catalog = self._store.list_car_track_catalog()
        self._cb_combo.blockSignals(True)
        self._cb_combo.clear()
        for item in self._catalog:
            self._cb_combo.addItem(f"{item['track']} · {item['car']} ({item['sessions_count']})", item)
        self._cb_combo.blockSignals(False)
        if self._catalog:
            self._cb_combo.setCurrentIndex(0)
            self._populate_sessions()
        else:
            self._list_sessions.clear()
            self._reset_session_view(
                "Nenhuma corrida salva ainda",
                "Complete voltas no iRacing para registrar telemetria automática por carro e pista.",
            )

    def _on_combo_changed(self, _idx: int) -> None:
        self._populate_sessions()

    def _populate_sessions(self) -> None:
        item = self._cb_combo.currentData()
        self._list_sessions.blockSignals(True)
        self._list_sessions.clear()
        if not isinstance(item, dict):
            self._list_sessions.blockSignals(False)
            self._reset_session_view(
                "Nenhuma corrida salva ainda",
                "Complete voltas no iRacing para registrar telemetria automática por carro e pista.",
            )
            return
        self._current_profile_data = item.get("profile")
        self._sessions = self._store.list_sessions(item["car_slug"], item["track_slug"], self._env_filter)
        for s in self._sessions:
            dt_raw = str(s.get("date") or "")
            try:
                dt_lbl = datetime.fromisoformat(dt_raw).strftime("%d/%m %H:%M")
            except ValueError:
                dt_lbl = dt_raw[:16]
            env_tag = "OFICIAL" if s.get("environment") == "online_official" else ("ONLINE" if s.get("environment") == "online_unofficial" else "OFFLINE")
            pb_lbl = format_lap_time(s.get("best_lap_sec"))
            inc_lbl = f"{int(s.get('incidents') or 0)}x"
            text = f"{dt_lbl} · {s.get('session_type', 'Race')}\n{env_tag} · PB {pb_lbl} · {s.get('clean_laps', 0)}v · {inc_lbl}"
            self._list_sessions.addItem(QListWidgetItem(text))
        if self._sessions:
            self._list_sessions.setCurrentRow(0)
            self._list_sessions.blockSignals(False)
            self._on_session_selected(0)
        else:
            self._list_sessions.blockSignals(False)
            self._reset_session_view(
                "Sem sessões neste filtro",
                "Altere o filtro (Todas / Online / Offline) ou complete uma sessão nesse modo.",
            )

    def _on_session_selected(self, row: int) -> None:
        if row < 0 or row >= len(self._sessions):
            return
        s_meta = self._sessions[row]
        data = self._store.load_session_telemetry(s_meta.get("telemetry_path"))
        if not data:
            data = {
                "car": (self._current_profile_data or {}).get("car", "—"),
                "track": (self._current_profile_data or {}).get("track", "—"),
                "session_type": s_meta.get("session_type", "Race"),
                "environment": s_meta.get("environment", "offline"),
                "incidents": s_meta.get("incidents", 0),
                "final_position": s_meta.get("final_position", 0),
                "total_cars": s_meta.get("total_cars", 0),
                "laps": [],
                "corner_summary": [],
            }
        self._current_session_data = data
        self._apply_session_view(data, s_meta)

    def _tts_available(self) -> bool:
        tts = getattr(self.app.audio, "tts_client", None)
        return bool(tts is not None and getattr(tts, "is_configured", True))

    def _apply_session_view(self, data: dict[str, Any], s_meta: dict[str, Any]) -> None:
        kpis = SessionStore.compute_session_kpis(data, self._current_profile_data)
        self._lbl_title.setText(f"{data.get('track', '—')}  ·  {data.get('car', '—')}")
        dt_lbl = str(s_meta.get("date") or "")[:16].replace("T", " ")
        pos_txt = (
            f"  ·  P{kpis['final_position']}/{kpis['total_cars']}"
            if kpis["final_position"] > 0 and kpis["total_cars"] > 0
            else ""
        )
        self._lbl_subtitle.setText(f"{data.get('session_type', 'Race')}  ·  {dt_lbl}{pos_txt}  ·  {kpis['clean_laps']}/{kpis['total_laps']} voltas limpas")

        env = str(data.get("environment") or "offline")
        if env == "online_official":
            self._lbl_env_badge.setText("OFICIAL ONLINE")
            self._lbl_env_badge.setStyleSheet("background: #143322; color: #4ade80; border: 1px solid #22c55e; border-radius: 6px; padding: 4px 10px; font-size: 10px; font-weight: 800;")
        elif env == "online_unofficial":
            self._lbl_env_badge.setText("ONLINE NÃO-OFICIAL")
            self._lbl_env_badge.setStyleSheet("background: #162a3d; color: #38bdf8; border: 1px solid #0284c7; border-radius: 6px; padding: 4px 10px; font-size: 10px; font-weight: 800;")
        else:
            self._lbl_env_badge.setText("OFFLINE / TREINO")
            self._lbl_env_badge.setStyleSheet("background: #272216; color: #fbbf24; border: 1px solid #d97706; border-radius: 6px; padding: 4px 10px; font-size: 10px; font-weight: 800;")

        self._kpi_vals["pb"].setText(format_lap_time(kpis["best_lap_sec"]))
        self._kpi_subs["pb"].setText(f"Potencial: -{kpis['potential_gain_total_sec']:.2f}s" if kpis["potential_gain_total_sec"] > 0 else "Sem perda isolada")
        self._kpi_vals["avg"].setText(format_lap_time(kpis["avg_clean_lap_sec"]))
        self._kpi_subs["avg"].setText(f"{kpis['clean_laps']} voltas válidas")
        sigma = kpis["consistency_sigma_sec"]
        self._kpi_vals["sigma"].setText(f"±{sigma:.3f}s" if sigma is not None else "--")
        self._kpi_subs["sigma"].setText("Estável" if (sigma is not None and sigma <= 0.6) else ("Oscilando" if (sigma is not None and sigma > 1.2) else "Média"))
        self._kpi_vals["inc"].setText(f"{kpis['incidents']}x")
        self._kpi_subs["inc"].setText("Corrida limpa" if kpis["incidents"] == 0 else "Atenção ao SR")
        p_d = kpis["pressure_delta_sec"]
        self._kpi_vals["press"].setText(f"{p_d:+.2f}s" if p_d is not None else "—")
        self._kpi_subs["press"].setText("PB online vs offline" if p_d is not None else "Rode online e offline")

        self._chart_laps.set_laps(data.get("laps") or [], kpis["best_lap_sec"])
        corners = data.get("corner_summary") or []
        self._chart_corners.set_corners(corners)

        self._tbl_corners.setRowCount(len(corners))
        for row_i, c in enumerate(corners):
            entry_v = (c.get("best_entry") or {}).get("entry_kph")
            apex_v = (c.get("best_apex") or {}).get("apex_kph")
            exit_v = (c.get("best_exit") or {}).get("exit_kph")
            gain = float(c.get("potential_gain_sec") or 0.0)
            vals = [
                f"C{c.get('corner_id')}",
                str(c.get("passes") or 0),
                f"{entry_v:.0f} km/h" if entry_v is not None else "--",
                f"{apex_v:.0f} km/h" if apex_v is not None else "--",
                f"{exit_v:.0f} km/h" if exit_v is not None else "--",
                f"{float(c['best_time_sec']):.3f}s" if c.get("best_time_sec") else "--",
                f"+{gain:.3f}s",
            ]
            for col_i, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col_i == 6:
                    it.setForeground(QColor("#f87171" if gain >= 0.40 else ("#fbbf24" if gain >= 0.18 else "#4ade80")))
                self._tbl_corners.setItem(row_i, col_i, it)

        self._debrief_seq += 1
        self._generating = False
        self._btn_gen_deb.setText("Gerar Debriefing IA")
        self._btn_gen_deb.setEnabled(True)
        self._last_debrief_text = ""
        self._btn_speak_deb.setEnabled(False)
        if not self.app.strategist.is_configured:
            deb_txt = self.app.strategist.generate_post_race_debrief(data, self._current_profile_data)
            self._lbl_debrief.setText(deb_txt)
            self._last_debrief_text = deb_txt
            self._btn_speak_deb.setEnabled(bool(deb_txt) and self._tts_available())
        else:
            self._lbl_debrief.setText("Clique em 'Gerar Debriefing IA' para análise Gemini personalizada desta corrida.")

    def _generate_debrief_async(self) -> None:
        if self._generating or not self._current_session_data:
            return
        self._debrief_seq += 1
        req_seq = self._debrief_seq
        self._generating = True
        self._btn_gen_deb.setEnabled(False)
        self._btn_gen_deb.setText("Gerando...")
        data_copy = dict(self._current_session_data)
        prof_copy = dict(self._current_profile_data) if isinstance(self._current_profile_data, dict) else None

        def _worker() -> None:
            try:
                text = self.app.strategist.generate_post_race_debrief(data_copy, prof_copy)
            except Exception as exc:
                text = f"• Não foi possível gerar o debriefing agora: {exc}"
            if not self._closed and _qt_is_valid(self):
                try:
                    self._debrief_ready.emit(req_seq, text)
                except RuntimeError:
                    pass

        threading.Thread(target=_worker, name="PostRaceDebrief", daemon=True).start()

    def _on_debrief_ready(self, seq: int, text: str) -> None:
        if self._closed or seq != self._debrief_seq:
            return
        self._generating = False
        self._btn_gen_deb.setEnabled(True)
        self._btn_gen_deb.setText("Gerar Debriefing IA")
        self._last_debrief_text = text
        self._lbl_debrief.setText(text)
        self._btn_speak_deb.setEnabled(bool(text.strip()) and self._tts_available())

    def _speak_debrief(self) -> None:
        if not self._tts_available():
            return
        txt = self._last_debrief_text.replace("•", "").strip()
        if txt:
            self.app.audio.enqueue_tts(txt, key="post_race_debrief", category="ai", cooldown_sec=2.0)
