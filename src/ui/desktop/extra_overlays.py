from __future__ import annotations

from collections import deque
import math
import re
import time
from typing import Any
import unicodedata

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

from src.telemetry.state import RaceState, RivalInfo, decode_pit_service_plan, format_lap_time, fuel_lasts_to_finish
from src.ui.desktop.assets import make_font


_CONTEXT_CARD_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "grid",
        re.compile(
            r"\b(grid|posicao|posicoes|classificacao|lider|rival|rivais|frente|atras|tras|gap|diferenca|sof|irating|standings|relative)\b"
        ),
    ),
    ("fuel", re.compile(r"(combust|tanque|litro|autonomia|fuel|abastec|reserva)")),
    ("tires", re.compile(r"(pneu|desgaste|pressao|stint|composto|borracha)")),
    ("map", re.compile(r"(mapa|undercut|trafego|onde estou|tracado|pit exit)")),
    ("weather", re.compile(r"(chuva|clima|vento|molhad|temperatura|nuvem)")),
    ("pit", re.compile(r"(box|pit|parada|reparo|fast repair|para-brisa|parabrisa|limpar)")),
)


def detect_apex_context_card(text: str) -> str | None:
    """Detecta qual card dinamico exibir no overlay Apex AI com base na fala/resposta."""
    raw = (text or "").strip().lower()
    if not raw:
        return None
    norm = "".join(ch for ch in unicodedata.normalize("NFKD", raw) if not unicodedata.combining(ch))
    for card_id, pattern in _CONTEXT_CARD_RULES:
        if pattern.search(norm):
            return card_id
    return None


class PitLaneBarWidget(QWidget):
    """Overlay compacto de pit road: velocidade vs limite, limitador, reparos e timer de parada."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(320, 62)
        self._state: RaceState | None = None
        self._preview_mode = False
        self._stop_started_at: float | None = None
        self._last_stop_sec: float = 0.0
        self._last_sig: tuple | None = None

    def set_preview_mode(self, enabled: bool) -> None:
        if self._preview_mode != bool(enabled):
            self._preview_mode = bool(enabled)
            self._last_sig = None
            self.update()

    def set_state(self, state: RaceState) -> None:
        now = time.monotonic()
        if state.pit.in_pit_stall:
            if self._stop_started_at is None:
                self._stop_started_at = now
            self._last_stop_sec = max(0.0, now - self._stop_started_at)
        else:
            self._stop_started_at = None
            if not state.pit.on_pit_road:
                self._last_stop_sec = 0.0
        self._state = state
        if self._preview_mode:
            return
        flash_bucket = int(now * 4) % 2
        sig = (
            round(state.speed_kph, 0),
            state.pit.pit_speed_limit_kph,
            state.pit.pit_limiter_on,
            state.pit.in_pit_stall,
            round(state.diagnostics.pit_repair_left_sec, 0),
            round(state.diagnostics.pit_opt_repair_left_sec, 0),
            round(self._last_stop_sec, 1),
            flash_bucket,
        )
        if sig != self._last_sig:
            self._last_sig = sig
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w, h = float(self.width()), float(self.height())
        sc = max(0.75, min(1.50, w / 460.0))

        if self._preview_mode and (self._state is None or not (self._state.pit.on_pit_road or self._state.pit.in_pit_stall)):
            speed = 58.0
            limit = 60.0
            limiter_on = True
            rep_req = 0.0
            rep_opt = 14.0
            stop_sec = 6.4
            in_stall = False
        elif self._state is not None:
            speed = float(self._state.speed_kph or 0.0)
            limit = float(self._state.pit.pit_speed_limit_kph or 60.0)
            limiter_on = bool(self._state.pit.pit_limiter_on)
            rep_req = float(self._state.diagnostics.pit_repair_left_sec or 0.0)
            rep_opt = float(self._state.diagnostics.pit_opt_repair_left_sec or 0.0)
            stop_sec = self._last_stop_sec
            in_stall = bool(self._state.pit.in_pit_stall)
        else:
            return

        over = speed > limit + 2.0
        warn = (limit - 1.5) <= speed <= (limit + 2.0)
        flash_on = (int(time.monotonic() * 4) % 2) == 0

        if over and flash_on:
            bg = QColor(127, 29, 29, 238)
            brd = QColor("#ef4444")
        else:
            bg = QColor(12, 16, 22, 236)
            brd = QColor("#ef4444" if over else ("#f59e0b" if warn else "#2b3849"))

        panel = QRectF(2.0, 2.0, w - 4.0, h - 4.0)
        p.setBrush(bg)
        p.setPen(QPen(brd, 1.6))
        p.drawRoundedRect(panel, 9.0 * sc, 9.0 * sc)

        pad_x = 12.0 * sc
        top_y = 9.0 * sc
        row_h = 26.0 * sc

        # Velocidade atual vs limite
        spd_font = make_font(pixel_size=max(13, int(round(19.0 * sc))), weight=QFont.Weight.Bold)
        p.setFont(spd_font)
        p.setPen(QColor("#fecaca" if over else "#f8fafc"))
        spd_txt = f"{speed:.0f}"
        spd_w = float(p.fontMetrics().horizontalAdvance(spd_txt))
        p.drawText(QRectF(pad_x, top_y, spd_w + 8.0 * sc, row_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, spd_txt)
        p.setFont(make_font(pixel_size=max(9, int(round(10.5 * sc))), weight=QFont.Weight.Medium))
        p.setPen(QColor("#94a3b8"))
        p.drawText(
            QRectF(pad_x + spd_w + 6.0 * sc, top_y + 2.0 * sc, 90.0 * sc, row_h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            f"/ {limit:.0f} km/h",
        )

        # Badge do limitador
        badge_w = 114.0 * sc
        badge_h = 22.0 * sc
        badge_x = (w - badge_w) * 0.5
        badge_rect = QRectF(badge_x, top_y + 2.0 * sc, badge_w, badge_h)
        p.setPen(Qt.PenStyle.NoPen)
        if limiter_on:
            p.setBrush(QColor("#14532d"))
            p.setPen(QPen(QColor("#22c55e"), 1.0))
            b_fg, b_txt = QColor("#86efac"), "LIMITADOR ON"
        else:
            p.setBrush(QColor("#7f1d1d" if over else "#451a03"))
            p.setPen(QPen(QColor("#ef4444" if over else "#f59e0b"), 1.0))
            b_fg = QColor("#fecaca" if over else "#fde68a")
            b_txt = "LIMITADOR OFF"
        p.drawRoundedRect(badge_rect, 5.0 * sc, 5.0 * sc)
        p.setPen(b_fg)
        p.setFont(make_font(pixel_size=max(8, int(round(9.8 * sc))), weight=QFont.Weight.Bold))
        p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, b_txt)

        # Direita: reparos ou cronometro de parada
        right_rect = QRectF(w - 134.0 * sc - pad_x, top_y, 134.0 * sc, row_h)
        if rep_req > 0:
            r_txt, r_col = f"OBR {rep_req:.0f}s", QColor("#f87171")
        elif rep_opt > 0:
            r_txt, r_col = f"OPC {rep_opt:.0f}s", QColor("#fbbf24")
        elif in_stall or stop_sec > 0.05:
            r_txt, r_col = f"BOX {stop_sec:.1f}s", QColor("#38bdf8")
        else:
            r_txt, r_col = "SEM REPAROS", QColor("#94a3b8")
        p.setPen(r_col)
        p.setFont(make_font(pixel_size=max(9, int(round(11.0 * sc))), weight=QFont.Weight.Bold))
        p.drawText(right_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, r_txt)

        # Barra de progresso velocidade / limite
        bar_y = h - 32.0 * sc
        bar_h = 12.0 * sc
        bar_rect = QRectF(pad_x, bar_y, w - pad_x * 2.0, bar_h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(30, 41, 59, 230))
        p.drawRoundedRect(bar_rect, 6.0 * sc, 6.0 * sc)

        ratio = max(0.0, min(1.0, speed / max(1.0, limit * 1.15)))
        fill_w = bar_rect.width() * ratio
        if fill_w > 1.0:
            fill_rect = QRectF(bar_rect.left(), bar_rect.top(), fill_w, bar_rect.height())
            grad = QLinearGradient(fill_rect.topLeft(), fill_rect.topRight())
            if over:
                grad.setColorAt(0.0, QColor("#f59e0b"))
                grad.setColorAt(1.0, QColor("#ef4444"))
            elif warn:
                grad.setColorAt(0.0, QColor("#22c55e"))
                grad.setColorAt(1.0, QColor("#f59e0b"))
            else:
                grad.setColorAt(0.0, QColor("#0ea5e9"))
                grad.setColorAt(1.0, QColor("#22c55e"))
            p.setBrush(grad)
            p.drawRoundedRect(fill_rect, 6.0 * sc, 6.0 * sc)

        # Marcador vertical exatamente no limite do pit
        lim_x = bar_rect.left() + bar_rect.width() * (1.0 / 1.15)
        p.setPen(QPen(QColor("#f8fafc"), 2.0))
        p.drawLine(int(lim_x), int(bar_rect.top() - 3.0), int(lim_x), int(bar_rect.bottom() + 3.0))

        # Rodape mini
        ftr_y = h - 17.0 * sc
        p.setFont(make_font(pixel_size=max(7, int(round(8.5 * sc))), weight=QFont.Weight.Medium))
        p.setPen(QColor("#94a3b8"))
        sub_left = "PARADO NO BOX" if in_stall else "PIT ROAD"
        if stop_sec > 0.05 and (rep_req > 0 or rep_opt > 0):
            sub_right = f"STOP {stop_sec:.1f}s"
        elif rep_req > 0 and rep_opt > 0:
            sub_right = f"OPC {rep_opt:.0f}s"
        else:
            sub_right = f"LIM {limit:.0f}"
        p.drawText(QRectF(pad_x, ftr_y, w * 0.45, 12.0 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sub_left)
        p.drawText(QRectF(w * 0.55, ftr_y, w * 0.45 - pad_x, 12.0 * sc), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, sub_right)


class DeltaBarWidget(QWidget):
    """Barra horizontal estilo F1 de Delta ao vivo (verde = mais rápido, vermelho = mais lento)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(250, 52)
        self._state: RaceState | None = None
        self._preview_mode = False
        self._last_sig: tuple | None = None

    def set_preview_mode(self, enabled: bool) -> None:
        if self._preview_mode != bool(enabled):
            self._preview_mode = bool(enabled)
            self._last_sig = None
            self.update()

    def set_state(self, state: RaceState) -> None:
        self._state = state
        if self._preview_mode:
            return
        sig = (
            round(state.timing.delta_to_best_sec, 3) if state.timing.delta_to_best_sec is not None else None,
            round(state.timing.delta_to_optimal_sec, 3) if state.timing.delta_to_optimal_sec is not None else None,
        )
        if sig != self._last_sig:
            self._last_sig = sig
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w, h = float(self.width()), float(self.height())
        sc = max(0.75, min(1.50, w / 360.0))

        if self._preview_mode and (self._state is None or self._state.timing.delta_to_best_sec is None):
            d_best: float | None = -0.342
            d_opt: float | None = -0.118
        elif self._state is not None:
            d_best = self._state.timing.delta_to_best_sec
            d_opt = self._state.timing.delta_to_optimal_sec
        else:
            return

        is_fast = d_best is not None and d_best <= 0.0
        is_slow = d_best is not None and d_best > 0.0
        brd = QColor("#22c55e" if is_fast else ("#ef4444" if is_slow else "#2c394b"))

        panel = QRectF(2.0, 2.0, w - 4.0, h - 4.0)
        p.setBrush(QColor(12, 16, 22, 236))
        p.setPen(QPen(brd, 1.5))
        p.drawRoundedRect(panel, 9.0 * sc, 9.0 * sc)

        pad_x = 12.0 * sc
        # Valor central do delta
        val_txt = f"{d_best:+.3f}s" if d_best is not None else "--.---"
        val_col = QColor("#4ade80" if is_fast else ("#f87171" if is_slow else "#94a3b8"))
        p.setPen(val_col)
        p.setFont(make_font(pixel_size=max(14, int(round(21.0 * sc))), weight=QFont.Weight.Bold))
        p.drawText(QRectF(pad_x, 5.0 * sc, w - pad_x * 2.0, 26.0 * sc), Qt.AlignmentFlag.AlignCenter, val_txt)

        # Barra estilo F1 centrada (esquerda = verde / mais rapido, direita = vermelho / mais lento)
        bar_y = 33.0 * sc
        bar_h = 12.0 * sc
        bar_rect = QRectF(pad_x, bar_y, w - pad_x * 2.0, bar_h)
        cx = bar_rect.center().x()
        half_w = bar_rect.width() * 0.5
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(30, 41, 59, 230))
        p.drawRoundedRect(bar_rect, 6.0 * sc, 6.0 * sc)

        if d_best is not None:
            mag = max(0.0, min(1.0, abs(d_best) / 1.5))
            span = half_w * mag
            if d_best <= 0.0:
                fill = QRectF(cx - span, bar_rect.top(), span, bar_rect.height())
                p.setBrush(QColor("#22c55e"))
            else:
                fill = QRectF(cx, bar_rect.top(), span, bar_rect.height())
                p.setBrush(QColor("#ef4444"))
            p.drawRoundedRect(fill, 4.0 * sc, 4.0 * sc)

        p.setPen(QPen(QColor("#f8fafc"), 1.6))
        p.drawLine(int(cx), int(bar_rect.top() - 2.0), int(cx), int(bar_rect.bottom() + 2.0))

        # Rodape: Melhor vs Otimo
        ftr_y = h - 22.0 * sc
        p.setFont(make_font(pixel_size=max(8, int(round(9.8 * sc))), weight=QFont.Weight.Medium))
        p.setPen(QColor("#cbd5e1"))
        best_lbl = f"MELHOR {d_best:+.3f}" if d_best is not None else "MELHOR --"
        opt_lbl = f"ÓTIMO {d_opt:+.3f}" if d_opt is not None else "ÓTIMO --"
        p.drawText(QRectF(pad_x, ftr_y, w * 0.5 - pad_x, 16.0 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, best_lbl)
        p.drawText(QRectF(w * 0.5, ftr_y, w * 0.5 - pad_x, 16.0 * sc), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, opt_lbl)


class MiniFuelWidget(QWidget):
    """Pill compacto de combustível: tanque atual, autonomia, margem e box programado."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(210, 62)
        self._state: RaceState | None = None
        self._preview_mode = False
        self._last_sig: tuple | None = None

    def set_preview_mode(self, enabled: bool) -> None:
        if self._preview_mode != bool(enabled):
            self._preview_mode = bool(enabled)
            self._last_sig = None
            self.update()

    def set_state(self, state: RaceState) -> None:
        self._state = state
        if self._preview_mode:
            return
        sig = (
            round(state.fuel.level_l, 1),
            round(state.fuel.laps_remaining, 1) if state.fuel.laps_remaining is not None else None,
            round(state.fuel.avg_per_lap_l, 2) if state.fuel.avg_per_lap_l is not None else None,
            state.session_laps_remain,
            round(state.pit.pit_sv_fuel_l, 1) if (state.pit.pit_sv_flags & 0x10) else 0.0,
        )
        if sig != self._last_sig:
            self._last_sig = sig
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w, h = float(self.width()), float(self.height())
        sc = max(0.75, min(1.50, w / 300.0))

        if self._preview_mode and (self._state is None or not self._state.connected):
            tank = 18.4
            laps_rem: float | None = 6.5
            sess_rem: int | None = 5
            pit_fuel = 12.0
            avg_l = 2.85
        elif self._state is not None:
            tank = float(self._state.fuel.level_l or 0.0)
            laps_rem = self._state.fuel.laps_remaining
            sess_rem = self._state.session_laps_remain
            pit_fuel = float(self._state.pit.pit_sv_fuel_l or 0.0) if (self._state.pit.pit_sv_flags & 0x10) else 0.0
            avg_l = self._state.fuel.avg_per_lap_l
        else:
            return

        margin: float | None = (laps_rem - sess_rem) if (laps_rem is not None and sess_rem is not None) else None
        if margin is not None:
            m_col = QColor("#4ade80" if margin >= 0.5 else ("#fbbf24" if margin >= -1.0 else "#f87171"))
            brd = QColor("#22c55e" if margin >= 0.5 else ("#f59e0b" if margin >= -1.0 else "#ef4444"))
            m_txt = f"{margin:+.1f}v"
        elif laps_rem is not None and laps_rem <= 1.5 and not (self._state is not None and fuel_lasts_to_finish(self._state)):
            m_col, brd, m_txt = QColor("#f87171"), QColor("#ef4444"), "CRÍTICO"
        else:
            m_col, brd, m_txt = QColor("#94a3b8"), QColor("#2b3849"), "--"

        panel = QRectF(2.0, 2.0, w - 4.0, h - 4.0)
        p.setBrush(QColor(12, 16, 22, 236))
        p.setPen(QPen(brd, 1.5))
        p.drawRoundedRect(panel, 9.0 * sc, 9.0 * sc)

        pad_x = 12.0 * sc
        col_w = (w - pad_x * 2.0) / 3.0
        lbl_f = make_font(pixel_size=max(7, int(round(8.8 * sc))), weight=QFont.Weight.Bold)
        val_f = make_font(pixel_size=max(12, int(round(16.5 * sc))), weight=QFont.Weight.Bold)

        # Coluna 1: Tanque
        p.setFont(lbl_f)
        p.setPen(QColor("#8ba0b8"))
        p.drawText(QRectF(pad_x, 8.0 * sc, col_w, 14.0 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "TANQUE")
        p.setFont(val_f)
        p.setPen(QColor("#f8fafc"))
        p.drawText(QRectF(pad_x, 22.0 * sc, col_w, 24.0 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{tank:.1f} L")

        # Coluna 2: Autonomia
        c2x = pad_x + col_w
        p.setFont(lbl_f)
        p.setPen(QColor("#8ba0b8"))
        p.drawText(QRectF(c2x, 8.0 * sc, col_w, 14.0 * sc), Qt.AlignmentFlag.AlignCenter, "AUTONOMIA")
        p.setFont(val_f)
        p.setPen(QColor("#38bdf8"))
        auto_txt = f"{laps_rem:.1f}v" if laps_rem is not None else "--"
        p.drawText(QRectF(c2x, 22.0 * sc, col_w, 24.0 * sc), Qt.AlignmentFlag.AlignCenter, auto_txt)

        # Coluna 3: Margem
        c3x = pad_x + col_w * 2.0
        p.setFont(lbl_f)
        p.setPen(QColor("#8ba0b8"))
        p.drawText(QRectF(c3x, 8.0 * sc, col_w, 14.0 * sc), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "MARGEM")
        p.setFont(val_f)
        p.setPen(m_col)
        p.drawText(QRectF(c3x, 22.0 * sc, col_w, 24.0 * sc), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, m_txt)

        # Divisor + linha de rodape (box programado e consumo medio)
        p.setPen(QPen(QColor(45, 58, 76, 180), 1.0))
        p.drawLine(int(pad_x), int(h - 26.0 * sc), int(w - pad_x), int(h - 26.0 * sc))
        p.setFont(make_font(pixel_size=max(8, int(round(9.8 * sc))), weight=QFont.Weight.Bold))
        if pit_fuel > 0:
            p.setPen(QColor("#fbbf24"))
            p.drawText(QRectF(pad_x, h - 23.0 * sc, w * 0.56 - pad_x, 18.0 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"BOX: +{pit_fuel:.0f} L")
        else:
            p.setPen(QColor("#64748b"))
            p.drawText(QRectF(pad_x, h - 23.0 * sc, w * 0.56 - pad_x, 18.0 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "BOX: SEM FUEL")
        p.setPen(QColor("#94a3b8"))
        p.setFont(make_font(pixel_size=max(8, int(round(9.5 * sc))), weight=QFont.Weight.Medium))
        avg_txt = f"{avg_l:.2f} L/v" if avg_l else "-- L/v"
        p.drawText(QRectF(w * 0.56, h - 23.0 * sc, w * 0.44 - pad_x, 18.0 * sc), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, avg_txt)


class ApexAIOverlayWidget(QWidget):
    """Overlay nativo flutuante da orbe fluida do Apex AI com transcricao e cards dinamicos opcionais."""

    BASE_HEIGHT_COMPACT = 90
    BASE_HEIGHT_EXPANDED = 196
    _CARD_HEIGHTS: dict[str, int] = {
        "fuel": 176,
        "weather": 182,
        "pit": 182,
        "tires": 188,
        "grid": 212,
        "map": 220,
    }
    CARD_HOLD_SEC = 14.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(320, 82)
        self._state: RaceState | None = None
        self._live: dict[str, Any] = {}
        self._track_points: list[tuple[float, float]] | None = None
        self._preview_mode = False
        self._show_context_cards = False
        self._phase = 0.0
        self._smooth_level = 0.0
        self._cur_rgb: list[float] = [148.0, 163.0, 184.0]
        self._last_feed_sig = ""
        self._last_card_ts = 0.0
        self._active_card: str | None = None

    def set_preview_mode(self, enabled: bool) -> None:
        if self._preview_mode != bool(enabled):
            self._preview_mode = bool(enabled)
            if self._preview_mode and self._show_context_cards and not self._active_card:
                self._active_card = "grid"
            self.update()

    def set_show_context_cards(self, enabled: bool) -> None:
        flag = bool(enabled)
        if self._show_context_cards != flag:
            self._show_context_cards = flag
            if not flag:
                self._active_card = None
            elif self._preview_mode and not self._active_card:
                self._active_card = "grid"
            self.update()

    def needs_track_points(self) -> bool:
        return bool(self._show_context_cards and self._active_card == "map")

    def desired_base_height(self) -> int:
        if self._show_context_cards and self._active_card:
            return self._CARD_HEIGHTS.get(self._active_card, self.BASE_HEIGHT_EXPANDED)
        return self.BASE_HEIGHT_COMPACT

    def set_live_data(
        self,
        state: RaceState,
        live: dict[str, Any] | None = None,
        track_points: list[tuple[float, float]] | None = None,
    ) -> None:
        self._state = state
        self._live = dict(live) if isinstance(live, dict) else {}
        if track_points is not None:
            self._track_points = track_points
        connected = bool(state.connected)
        v_enabled = bool(self._live.get("voice_enabled", False))
        v_status = str(self._live.get("voice_status") or ("listening" if v_enabled else "disabled"))
        is_speaking = connected and bool(self._live.get("is_speaking", False))
        is_thinking = connected and v_status in ("thinking", "processing", "transcribing")
        is_ptt = connected and v_status == "ptt_recording"
        in_rms = float(self._live.get("voice_rms") or 0.0)
        out_rms = float(self._live.get("output_rms") or 0.0)

        if not connected:
            target = 0.06
            phase_step = 0.035
            target_rgb = (148.0, 163.0, 184.0)
        elif is_speaking:
            target = max(0.20, min(1.0, out_rms * 4.8 + 0.16))
            phase_step = 0.095
            target_rgb = (56.0, 189.0, 248.0)
        elif is_thinking:
            target = 0.35
            phase_step = 0.105
            target_rgb = (245.0, 184.0, 46.0)
        elif is_ptt:
            target = max(0.24, min(1.0, in_rms * 6.0))
            phase_step = 0.075
            target_rgb = (16.0, 185.0, 129.0)
        elif v_status != "disabled" and v_enabled:
            target = min(1.0, in_rms * 5.0)
            phase_step = 0.055 if target < 0.1 else 0.075
            target_rgb = (47.0, 214.0, 117.0)
        else:
            target = 0.04
            phase_step = 0.03
            target_rgb = (148.0, 163.0, 184.0)

        self._phase += phase_step
        self._smooth_level += (target - self._smooth_level) * 0.22
        for i in range(3):
            self._cur_rgb[i] += (target_rgb[i] - self._cur_rgb[i]) * 0.16

        if not self._show_context_cards:
            self._active_card = None
        else:
            last_pilot = self._live.get("last_pilot") if isinstance(self._live.get("last_pilot"), dict) else None
            last_reply = self._live.get("last_reply") if isinstance(self._live.get("last_reply"), dict) else None
            last_action = self._live.get("last_action") if isinstance(self._live.get("last_action"), dict) else None
            pilot_txt = str(last_pilot.get("text") or "").strip() if last_pilot else ""
            reply_txt = str(last_reply.get("text") or "").strip() if last_reply else ""
            action_txt = str(last_action.get("text") or "").strip() if last_action else ""
            feed_sig = f"{pilot_txt}|{reply_txt}|{action_txt}"
            now = time.monotonic()

            if feed_sig != self._last_feed_sig:
                self._last_feed_sig = feed_sig
                detected = detect_apex_context_card(f"{pilot_txt} {reply_txt} {action_txt}")
                if detected is not None:
                    self._active_card = detected
                    self._last_card_ts = now
            elif is_speaking and self._active_card is not None:
                self._last_card_ts = now

            if self._preview_mode and not self._active_card:
                self._active_card = "grid"
                self._last_card_ts = now
            elif not self._preview_mode and self._active_card is not None:
                if not is_speaking and (now - self._last_card_ts) > self.CARD_HOLD_SEC:
                    self._active_card = None

        self.update()

    def _draw_fluid_orb(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        area: float,
        sc: float,
        rgb: tuple[int, int, int],
        connected: bool,
    ) -> None:
        r_c, g_c, b_c = rgb
        lvl = self._smooth_level
        phase = self._phase
        unit = max(0.65, area / 76.0)

        # 1. Soft radial halo (3 stops)
        halo_r = (30.0 + lvl * 10.5) * unit
        halo = QRadialGradient(cx, cy, halo_r)
        alpha0 = int(round((72 if not connected else 102) + lvl * 64))
        alpha1 = int(round((24 if not connected else 34) + lvl * 28))
        halo.setColorAt(0.0, QColor(r_c, g_c, b_c, min(255, alpha0)))
        halo.setColorAt(0.55, QColor(r_c, g_c, b_c, min(255, alpha1)))
        halo.setColorAt(1.0, QColor(r_c, g_c, b_c, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(QRectF(cx - halo_r, cy - halo_r, halo_r * 2.0, halo_r * 2.0))

        # 2. 3 undulating organic wave rings (matching FocusModeView / VoiceOrbDock)
        for ring in range(3):
            base_r = (19.0 + ring * 4.5 + lvl * (3.0 + ring * 1.3)) * unit
            ring_path = QPainterPath()
            pts = 56
            amp = ((0.85 if not connected else 0.95) + lvl * (2.2 + ring * 0.6)) * unit
            for i in range(pts + 1):
                ang = (i / pts) * math.pi * 2.0
                wave = math.sin(ang * (3 + ring) + phase * (1.2 + ring * 0.45)) * amp
                rr = base_r + wave
                px = cx + math.cos(ang) * rr
                py = cy + math.sin(ang) * rr
                if i == 0:
                    ring_path.moveTo(QPointF(px, py))
                else:
                    ring_path.lineTo(QPointF(px, py))
            ring_path.closeSubpath()
            ring_alpha = max(25, int(round((115 if connected else 82) - ring * 28)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(r_c, g_c, b_c, ring_alpha), (1.7 if ring == 0 else 1.1) * max(0.75, sc * 0.9)))
            p.drawPath(ring_path)

        # 3. Organic fluid wavy core (matching VoiceOrbDock wavy path + 3-stop gradient)
        breath = math.sin(phase * (0.65 if not connected else 0.85)) * (1.05 if not connected else 0.8) * unit
        core_base = (16.0 + lvl * 4.6) * unit + breath * 0.7
        core_amp = (0.65 if not connected else (0.35 + lvl * 2.6)) * unit
        core_path = QPainterPath()
        c_pts = 48
        for i in range(c_pts + 1):
            ang = (i / c_pts) * math.pi * 2.0
            wave = (
                math.sin(ang * 3.0 + phase * 1.9) * core_amp
                + math.cos(ang * 5.0 - phase * 1.3) * (core_amp * 0.45)
            )
            rr = core_base + wave
            px = cx + math.cos(ang) * rr
            py = cy + math.sin(ang) * rr
            if i == 0:
                core_path.moveTo(QPointF(px, py))
            else:
                core_path.lineTo(QPointF(px, py))
        core_path.closeSubpath()

        core_grad = QRadialGradient(cx - 4.5 * unit, cy - 4.5 * unit, max(1.0, core_base + 3.0 * unit))
        hi_col = QColor(
            min(255, int(r_c + (255 - r_c) * 0.78)),
            min(255, int(g_c + (255 - g_c) * 0.78)),
            min(255, int(b_c + (255 - b_c) * 0.78)),
            245,
        )
        mid_col = QColor(r_c, g_c, b_c, 240)
        lo_col = QColor(max(12, int(r_c * 0.42)), max(18, int(g_c * 0.42)), max(30, int(b_c * 0.56)), 180)
        core_grad.setColorAt(0.0, hi_col)
        core_grad.setColorAt(0.45, mid_col)
        core_grad.setColorAt(1.0, lo_col)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(core_grad)
        p.drawPath(core_path)

    def _draw_context_card(self, p: QPainter, rect: QRectF, sc: float, accent: QColor) -> None:
        card_id = self._active_card
        state = self._state
        if not card_id or state is None:
            return

        titles = {
            "grid": "GRID / RELATIVE",
            "fuel": "COMBUSTÍVEL",
            "tires": "PNEUS",
            "map": "MAPA DA PISTA",
            "weather": "CLIMA & VENTO",
            "pit": "PLANO DE BOX",
        }
        p.setPen(QPen(QColor(148, 163, 184, 55), 1.0))
        p.drawLine(QPointF(rect.left(), rect.top()), QPointF(rect.right(), rect.top()))

        body_top = rect.top() + 5.0 * sc
        p.setFont(make_font(pixel_size=max(7, int(round(8.0 * sc))), weight=QFont.Weight.Bold))
        p.setPen(accent)
        p.drawText(QRectF(rect.left(), body_top, rect.width() * 0.6, 13.0 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, titles.get(card_id, card_id.upper()))

        inner = QRectF(rect.left(), body_top + 15.0 * sc, rect.width(), max(30.0, rect.bottom() - body_top - 15.0 * sc))

        if card_id == "grid":
            sof_txt = f"SOF {state.sof:,}".replace(",", ".") if state.sof > 0 else "SOF --"
            pos_txt = f"P{state.player_position}/{state.total_cars}" if state.total_cars > 0 else "--"
            p.setPen(QColor("#94a3b8"))
            p.drawText(QRectF(rect.left(), body_top, rect.width(), 14.0 * sc), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{pos_txt} · {sof_txt}")

            rows = list(state.relative) if state.relative else list(state.standings)
            if rows:
                p_idx = next((i for i, r in enumerate(rows) if r.is_player), 0)
                start = max(0, min(len(rows) - 5, p_idx - 2))
                display = [
                    (r.position, r.car_number or str(r.car_idx), r.driver_name, r.gap_to_player_sec if r.gap_to_player_sec is not None else r.gap_to_leader_sec, r.is_player)
                    for r in rows[start : start + 5]
                ]
            elif self._preview_mode:
                display = [
                    (2, "71", "J. Vallarta", -1.4, False),
                    (3, "54", "D. Moscato", -0.5, False),
                    (4, "44", "Você", 0.0, True),
                    (5, "03", "D. Eisenbach", 0.8, False),
                    (6, "83", "A. Moreno", 2.1, False),
                ]
            else:
                display = []

            if not display:
                p.setFont(make_font(pixel_size=max(8, int(round(9.5 * sc))), weight=QFont.Weight.Medium))
                p.setPen(QColor("#94a3b8"))
                p.drawText(inner, Qt.AlignmentFlag.AlignCenter, "Sem dados de grid disponíveis.")
                return

            row_h = inner.height() / max(1, len(display))
            for idx, (pos, num, name, gap, is_p) in enumerate(display):
                ry = inner.top() + idx * row_h
                r_rect = QRectF(inner.left(), ry + 1.0, inner.width(), row_h - 2.0)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(56, 189, 248, 42) if is_p else QColor(30, 41, 59, 95))
                p.drawRoundedRect(r_rect, 4.0 * sc, 4.0 * sc)
                p.setFont(make_font(pixel_size=max(8, int(round(9.0 * sc))), weight=QFont.Weight.Bold if is_p else QFont.Weight.Medium))
                p.setPen(QColor("#7dd3fc") if is_p else QColor("#cbd5e1"))
                p.drawText(QRectF(r_rect.left() + 6 * sc, r_rect.top(), 30 * sc, r_rect.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"P{pos}")
                p.setPen(QColor("#94a3b8"))
                p.drawText(QRectF(r_rect.left() + 36 * sc, r_rect.top(), 32 * sc, r_rect.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"#{num}")
                nm_rect = QRectF(r_rect.left() + 70 * sc, r_rect.top(), max(40.0, r_rect.width() - 134 * sc), r_rect.height())
                elided = p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, int(nm_rect.width()))
                p.setPen(QColor("#f8fafc") if is_p else QColor("#e2e8f0"))
                p.drawText(nm_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)
                gap_txt = "VOCÊ" if is_p else (f"{gap:+.1f}s" if gap is not None else "--")
                p.setPen(QColor("#38bdf8") if is_p else (QColor("#86efac") if (gap is not None and gap < 0) else QColor("#fcd34d")))
                p.drawText(QRectF(r_rect.right() - 62 * sc, r_rect.top(), 56 * sc, r_rect.height()), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, gap_txt)
            return

        if card_id == "fuel":
            lvl_l = state.fuel.level_l
            cap_l = max(1.0, state.fuel.max_capacity_l or 100.0)
            laps_rem = state.fuel.laps_remaining
            margin = (laps_rem - state.session_laps_remain) if (laps_rem is not None and state.session_laps_remain is not None and state.session_laps_remain < 500) else None
            avg_txt = f"{state.fuel.avg_per_lap_l:.2f} L/v" if state.fuel.avg_per_lap_l else "-- L/v"
            p.setPen(QColor("#94a3b8"))
            p.drawText(QRectF(rect.left(), body_top, rect.width(), 14.0 * sc), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"Média: {avg_txt}")

            box_w = (inner.width() - 10.0 * sc) / 3.0
            box_h = max(36.0 * sc, inner.height() - 13.0 * sc)
            kpis = [
                ("TANQUE", f"{lvl_l:.1f} L", QColor("#f8fafc")),
                ("AUTONOMIA", f"{laps_rem:.1f} v" if laps_rem is not None else "--", QColor("#38bdf8")),
                (
                    "MARGEM",
                    f"{margin:+.1f} v" if margin is not None else "--",
                    QColor("#4ade80") if (margin is not None and margin >= 0) else QColor("#f87171"),
                ),
            ]
            for i, (lbl, val, col) in enumerate(kpis):
                bx = QRectF(inner.left() + i * (box_w + 5.0 * sc), inner.top(), box_w, box_h)
                p.setPen(QPen(QColor(71, 85, 105, 120), 1.0))
                p.setBrush(QColor(22, 30, 44, 175))
                p.drawRoundedRect(bx, 6.0 * sc, 6.0 * sc)
                p.setFont(make_font(pixel_size=max(7, int(round(7.4 * sc))), weight=QFont.Weight.Bold))
                p.setPen(QColor("#94a3b8"))
                p.drawText(QRectF(bx.left() + 4, bx.top() + 5 * sc, bx.width() - 8, 12 * sc), Qt.AlignmentFlag.AlignCenter, lbl)
                p.setFont(make_font(pixel_size=max(11, int(round(14.5 * sc))), weight=QFont.Weight.Bold))
                p.setPen(col)
                p.drawText(QRectF(bx.left() + 4, bx.top() + 17 * sc, bx.width() - 8, bx.height() - 20 * sc), Qt.AlignmentFlag.AlignCenter, val)

            bar = QRectF(inner.left(), inner.bottom() - 7.0 * sc, inner.width(), 6.0 * sc)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(30, 41, 59, 190))
            p.drawRoundedRect(bar, 3.5 * sc, 3.5 * sc)
            pct = max(0.0, min(1.0, lvl_l / cap_l))
            if pct > 0.01:
                fill_col = QColor("#f87171") if (laps_rem is not None and laps_rem <= 1.5) else (QColor("#fbbf24") if (laps_rem is not None and laps_rem <= 3.0) else QColor("#38bdf8"))
                p.setBrush(fill_col)
                p.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * pct, bar.height()), 3.5 * sc, 3.5 * sc)
            return

        if card_id == "tires":
            comp_txt = "CHUVA" if state.tires.compound_label == "W" else "SECO"
            p.setPen(QColor("#94a3b8"))
            p.drawText(QRectF(rect.left(), body_top, rect.width(), 14.0 * sc), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"Stint {state.pit.stint_laps}v · {comp_txt}")

            cell_w = (inner.width() - 6.0 * sc) / 2.0
            cell_h = (inner.height() - 6.0 * sc) / 2.0
            corners = (
                ("FL", state.tires.fl, 0, 0),
                ("FR", state.tires.fr, 1, 0),
                ("RL", state.tires.rl, 0, 1),
                ("RR", state.tires.rr, 1, 1),
            )
            for lbl, c, gx, gy in corners:
                bx = QRectF(inner.left() + gx * (cell_w + 6.0 * sc), inner.top() + gy * (cell_h + 6.0 * sc), cell_w, cell_h)
                p.setPen(QPen(QColor(71, 85, 105, 120), 1.0))
                p.setBrush(QColor(22, 30, 44, 175))
                p.drawRoundedRect(bx, 6.0 * sc, 6.0 * sc)
                p.setFont(make_font(pixel_size=max(7, int(round(8.2 * sc))), weight=QFont.Weight.Bold))
                p.setPen(QColor("#94a3b8"))
                p.drawText(QRectF(bx.left() + 8 * sc, bx.top() + 3 * sc, 28 * sc, 13 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lbl)
                wear_txt = f"{c.last_pit_wear_pct:.0f}%" if c.last_pit_wear_pct is not None else "--%"
                wear_col = QColor("#4ade80") if (c.last_pit_wear_pct is None or c.last_pit_wear_pct >= 65) else (QColor("#fbbf24") if c.last_pit_wear_pct >= 35 else QColor("#f87171"))
                p.setPen(wear_col)
                p.drawText(QRectF(bx.left(), bx.top() + 3 * sc, bx.width() - 8 * sc, 13 * sc), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, wear_txt)
                pres_txt = f"{c.cold_pressure_bar:.2f} bar" if c.cold_pressure_bar is not None else "-- bar"
                temp_txt = f"{c.last_pit_temp_c:.0f}°C" if c.last_pit_temp_c is not None else "--°C"
                p.setFont(make_font(pixel_size=max(9, int(round(10.2 * sc))), weight=QFont.Weight.Bold))
                p.setPen(QColor("#f8fafc"))
                p.drawText(QRectF(bx.left() + 8 * sc, bx.top() + 16 * sc, bx.width() - 16 * sc, bx.height() - 18 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{pres_txt}  ·  {temp_txt}")
            return

        if card_id == "map":
            proj = state.pit_exit_projection if isinstance(state.pit_exit_projection, dict) else None
            if proj and proj.get("projected_position"):
                p.setPen(QColor("#fbbf24") if proj.get("in_traffic") else QColor("#4ade80"))
                p.drawText(QRectF(rect.left(), body_top, rect.width(), 14.0 * sc), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"Pit → P{proj['projected_position']}")
            p.setPen(QPen(QColor(71, 85, 105, 110), 1.0))
            p.setBrush(QColor(15, 23, 42, 165))
            p.drawRoundedRect(inner, 6.0 * sc, 6.0 * sc)
            pts = list(self._track_points) if self._track_points else []
            if not pts and self._preview_mode:
                from src.telemetry.track_map import build_interlagos_preset
                pts = build_interlagos_preset()
            if len(pts) < 3:
                p.setFont(make_font(pixel_size=max(8, int(round(9.5 * sc))), weight=QFont.Weight.Medium))
                p.setPen(QColor("#94a3b8"))
                p.drawText(inner, Qt.AlignmentFlag.AlignCenter, "Mapeando traçado da pista...")
                return
            xs = [pt[0] for pt in pts]
            ys = [pt[1] for pt in pts]
            min_x, max_x = min(xs), max(xs)
            min_y, max_y = min(ys), max(ys)
            dx = max(1e-5, max_x - min_x)
            dy = max(1e-5, max_y - min_y)
            pad = 12.0 * sc
            fit = min((inner.width() - pad * 2) / dx, (inner.height() - pad * 2) / dy)
            off_x = inner.left() + (inner.width() - dx * fit) * 0.5
            off_y = inner.top() + (inner.height() - dy * fit) * 0.5

            def _map_pt(x: float, y: float) -> QPointF:
                return QPointF(off_x + (x - min_x) * fit, off_y + (max_y - y) * fit)

            tpath = QPainterPath()
            for i, (px, py) in enumerate(pts):
                mp = _map_pt(px, py)
                if i == 0:
                    tpath.moveTo(mp)
                else:
                    tpath.lineTo(mp)
            tpath.closeSubpath()
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(148, 163, 184, 175), 3.0 * sc, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(tpath)

            n_pts = len(pts)
            for rival in state.standings:
                idx = int(round((rival.lap_dist_pct % 1.0) * (n_pts - 1)))
                dot = _map_pt(pts[idx][0], pts[idx][1])
                p.setPen(Qt.PenStyle.NoPen)
                if rival.is_player:
                    p.setBrush(QColor("#38bdf8"))
                    p.drawEllipse(dot, 5.2 * sc, 5.2 * sc)
                else:
                    p.setBrush(QColor("#e2e8f0"))
                    p.drawEllipse(dot, 2.8 * sc, 2.8 * sc)
            if not any(r.is_player for r in state.standings):
                idx = int(round((state.timing.lap_dist_pct % 1.0) * (n_pts - 1)))
                dot = _map_pt(pts[idx][0], pts[idx][1])
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#38bdf8"))
                p.drawEllipse(dot, 5.2 * sc, 5.2 * sc)
            return

        if card_id == "weather":
            p.setPen(QColor("#94a3b8"))
            p.drawText(QRectF(rect.left(), body_top, rect.width(), 14.0 * sc), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, state.weather.track_wetness.label_pt)
            half_w = (inner.width() - 6.0 * sc) / 2.0
            top_h = (inner.height() - 6.0 * sc) * 0.54
            bot_h = (inner.height() - 6.0 * sc) - top_h
            b1 = QRectF(inner.left(), inner.top(), half_w, top_h)
            b2 = QRectF(inner.left() + half_w + 6.0 * sc, inner.top(), half_w, top_h)
            b3 = QRectF(inner.left(), inner.top() + top_h + 6.0 * sc, inner.width(), bot_h)
            for box, lbl, val, col in (
                (b1, "PISTA / AR", f"{state.weather.track_temp_c:.0f}° / {state.weather.air_temp_c:.0f}°C", QColor("#f8fafc")),
                (b2, "CHUVA", f"{state.weather.precipitation_pct:.0f}%", QColor("#38bdf8")),
                (
                    b3,
                    "VENTO",
                    (
                        f"{state.weather.wind_vel_kph:.1f} km/h"
                        + (f"  ·  {state.weather.wind_dir_deg:.0f}°" if state.weather.wind_dir_deg is not None else "")
                    )
                    if state.weather.wind_vel_kph is not None
                    else "--",
                    QColor("#e2e8f0"),
                ),
            ):
                p.setPen(QPen(QColor(71, 85, 105, 120), 1.0))
                p.setBrush(QColor(22, 30, 44, 175))
                p.drawRoundedRect(box, 6.0 * sc, 6.0 * sc)
                p.setFont(make_font(pixel_size=max(7, int(round(7.6 * sc))), weight=QFont.Weight.Bold))
                p.setPen(QColor("#94a3b8"))
                p.drawText(QRectF(box.left() + 8 * sc, box.top() + 3 * sc, box.width() - 16 * sc, 12 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lbl)
                p.setFont(make_font(pixel_size=max(10, int(round(12.2 * sc))), weight=QFont.Weight.Bold))
                p.setPen(col)
                p.drawText(QRectF(box.left() + 8 * sc, box.top() + 14 * sc, box.width() - 16 * sc, box.height() - 16 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, val)
            return

        if card_id == "pit":
            plan = decode_pit_service_plan(state.pit.pit_sv_flags, state.pit.pit_sv_fuel_l, state.pit.pit_sv_tire_compound)
            items = [
                ("COMBUSTÍVEL", f"+{plan['fuel_liters']:.0f} L" if plan["fuel_enabled"] else "OFF", bool(plan["fuel_enabled"])),
                ("PNEUS", str(plan["tires_summary"] or "OFF").upper() if plan["tires"] else "OFF", bool(plan["tires"])),
                ("PARA-BRISA", "LIMPAR" if plan["windshield_tearoff"] else "OFF", bool(plan["windshield_tearoff"])),
                ("FAST REPAIR", "ATIVO" if plan["fast_repair"] else "OFF", bool(plan["fast_repair"])),
            ]
            cw = (inner.width() - 6.0 * sc) / 2.0
            ch = (inner.height() - 6.0 * sc) / 2.0
            for idx, (lbl, val, on) in enumerate(items):
                bx = QRectF(inner.left() + (idx % 2) * (cw + 6.0 * sc), inner.top() + (idx // 2) * (ch + 6.0 * sc), cw, ch)
                p.setPen(QPen(QColor(56, 189, 248, 150) if on else QColor(71, 85, 105, 110), 1.0))
                p.setBrush(QColor(14, 116, 144, 52) if on else QColor(22, 30, 44, 165))
                p.drawRoundedRect(bx, 6.0 * sc, 6.0 * sc)
                p.setFont(make_font(pixel_size=max(7, int(round(7.6 * sc))), weight=QFont.Weight.Bold))
                p.setPen(QColor("#94a3b8"))
                p.drawText(QRectF(bx.left() + 8 * sc, bx.top() + 3 * sc, bx.width() - 16 * sc, 12 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lbl)
                p.setFont(make_font(pixel_size=max(9, int(round(11.0 * sc))), weight=QFont.Weight.Bold))
                p.setPen(QColor("#7dd3fc") if on else QColor("#64748b"))
                p.drawText(QRectF(bx.left() + 8 * sc, bx.top() + 15 * sc, bx.width() - 16 * sc, bx.height() - 17 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, val)
            if state.diagnostics.pit_repair_left_sec > 0 or state.diagnostics.pit_opt_repair_left_sec > 0:
                rep_txt = f"Reparo: {state.diagnostics.pit_repair_left_sec:.0f}s / opc {state.diagnostics.pit_opt_repair_left_sec:.0f}s"
                p.setFont(make_font(pixel_size=max(7, int(round(8.0 * sc))), weight=QFont.Weight.Bold))
                p.setPen(QColor("#f87171"))
                p.drawText(QRectF(rect.left(), body_top, rect.width(), 14.0 * sc), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, rep_txt)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            w, h = float(self.width()), float(self.height())
            if w < 10 or h < 10:
                return
            sc = max(0.75, min(1.45, w / 420.0))

            connected = bool(self._state and self._state.connected)
            live = self._live
            v_enabled = bool(live.get("voice_enabled", False))
            v_status = str(live.get("voice_status") or ("listening" if v_enabled else "disabled"))
            is_speaking = connected and bool(live.get("is_speaking", False))
            is_thinking = connected and v_status in ("thinking", "processing", "transcribing")
            is_ptt = connected and v_status == "ptt_recording"

            if not connected:
                status_txt, accent = "EM ESPERA", QColor("#94a3b8")
                brd_col = QColor("#475569")
            elif is_speaking:
                status_txt, accent = "FALANDO", QColor("#38bdf8")
                brd_col = QColor("#38bdf8")
            elif is_thinking:
                status_txt, accent = "PENSANDO", QColor("#f5b82e")
                brd_col = QColor("#f5b82e")
            elif is_ptt:
                status_txt, accent = "PTT ATIVO", QColor("#10b981")
                brd_col = QColor("#10b981")
            elif v_status != "disabled" and v_enabled:
                status_txt, accent = "ESCUTANDO", QColor("#2fd675")
                brd_col = QColor("#10b981")
            else:
                status_txt, accent = "PAUSADO", QColor("#94a3b8")
                brd_col = QColor("#475569")

            last_pilot = live.get("last_pilot") if isinstance(live.get("last_pilot"), dict) else None
            last_reply = live.get("last_reply") if isinstance(live.get("last_reply"), dict) else None
            last_action = live.get("last_action") if isinstance(live.get("last_action"), dict) else None
            pilot_txt = str(last_pilot.get("text") or "").strip() if last_pilot else ""
            reply_txt = str(last_reply.get("text") or "").strip() if last_reply else ""
            action_txt = str(last_action.get("text") or "").strip() if last_action else ""

            if self._preview_mode and not reply_txt and not pilot_txt:
                status_txt, accent = "FALANDO", QColor("#38bdf8")
                brd_col = QColor("#38bdf8")
                pilot_txt = "como está o grid?" if self._active_card == "grid" else "como está o combustível?"
                reply_txt = (
                    "Você está em P4, 0.5s atrás do P3 e 0.8s à frente do P5."
                    if self._active_card == "grid"
                    else "Você tem 22 litros no tanque, autonomia para cerca de 7 voltas."
                )
                action_txt = "barra de delta ativado"

            panel = QRectF(2.0, 2.0, w - 4.0, h - 4.0)
            p.setBrush(QColor(11, 15, 22, 232))
            p.setPen(QPen(brd_col, 1.5))
            p.drawRoundedRect(panel, 12.0 * sc, 12.0 * sc)

            has_card = bool(self._show_context_cards and self._active_card and h >= 140.0 * sc)
            top_h = min(h, 82.0 * sc) if has_card else h

            # Orbe fluida organica a esquerda (identica ao VoiceOrbDock / FocusModeView)
            orb_area = min(top_h - 10.0 * sc, 66.0 * sc)
            cx = 10.0 * sc + orb_area * 0.5
            cy = top_h * 0.5
            rgb = (
                int(max(0, min(255, round(self._cur_rgb[0])))),
                int(max(0, min(255, round(self._cur_rgb[1])))),
                int(max(0, min(255, round(self._cur_rgb[2])))),
            )
            if self._preview_mode and not connected:
                rgb = (56, 189, 248)
            self._draw_fluid_orb(p, cx, cy, orb_area, sc, rgb, connected or self._preview_mode)

            # Textos a direita
            tx = cx + orb_area * 0.5 + 8.0 * sc
            tw = max(80.0, w - tx - 10.0 * sc)
            top_y = 8.0 * sc

            p.setFont(make_font(pixel_size=max(8, int(round(9.8 * sc))), weight=QFont.Weight.Bold))
            p.setPen(QColor("#e2e8f0"))
            p.drawText(QRectF(tx, top_y, 64.0 * sc, 16.0 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "APEX AI")

            badge_x = tx + 58.0 * sc
            p.setFont(make_font(pixel_size=max(7, int(round(8.2 * sc))), weight=QFont.Weight.Bold))
            st_w = min(tw * 0.42, float(p.fontMetrics().horizontalAdvance(status_txt)) + 12.0 * sc)
            st_rect = QRectF(badge_x, top_y + 1.0 * sc, st_w, 14.0 * sc)
            st_bg = QColor(accent)
            st_bg.setAlpha(42)
            st_brd = QColor(accent)
            st_brd.setAlpha(140)
            p.setBrush(st_bg)
            p.setPen(QPen(st_brd, 1.0))
            p.drawRoundedRect(st_rect, 4.0 * sc, 4.0 * sc)
            p.setPen(accent)
            p.drawText(st_rect, Qt.AlignmentFlag.AlignCenter, status_txt)

            # Compact 5-bar live equalizer on the right of the header
            eq_w = 24.0 * sc
            eq_x = tx + tw - eq_w
            bar_active = is_speaking or is_thinking or is_ptt or (connected and v_enabled and self._smooth_level > 0.08)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(rgb[0], rgb[1], rgb[2], 235 if bar_active else 115))
            for i in range(5):
                wobble = abs(math.sin(self._phase * (1.4 + i * 0.37) + i * 0.9))
                bh = (4.0 + wobble * (9.0 * max(0.35, self._smooth_level))) * sc if bar_active else (3.0 + wobble * 2.0) * sc
                by = top_y + 8.0 * sc - bh * 0.5
                p.drawRoundedRect(QRectF(eq_x + i * 4.8 * sc, by, 2.5 * sc, bh), 1.2 * sc, 1.2 * sc)

            if action_txt:
                act_x = st_rect.right() + 6.0 * sc
                act_w = max(0.0, eq_x - 6.0 * sc - act_x)
                if act_w > 46.0 * sc:
                    p.setFont(make_font(pixel_size=max(7, int(round(7.8 * sc))), weight=QFont.Weight.Bold))
                    act_elided = p.fontMetrics().elidedText(action_txt.upper(), Qt.TextElideMode.ElideRight, int(act_w - 10.0 * sc))
                    a_rect = QRectF(act_x, top_y + 1.0 * sc, act_w, 14.0 * sc)
                    p.setBrush(QColor(245, 158, 11, 36))
                    p.setPen(QPen(QColor(245, 158, 11, 130), 1.0))
                    p.drawRoundedRect(a_rect, 4.0 * sc, 4.0 * sc)
                    p.setPen(QColor("#fbbf24"))
                    p.drawText(a_rect, Qt.AlignmentFlag.AlignCenter, act_elided)

            cur_y = top_y + 18.0 * sc
            if pilot_txt:
                pf = make_font(pixel_size=max(8, int(round(9.2 * sc))), weight=QFont.Weight.Medium)
                pf.setItalic(True)
                p.setFont(pf)
                p.setPen(QColor("#94a3b8"))
                elided_p = p.fontMetrics().elidedText(f"“{pilot_txt}”", Qt.TextElideMode.ElideRight, int(tw))
                p.drawText(QRectF(tx, cur_y, tw, 13.5 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_p)
                cur_y += 14.5 * sc

            if not reply_txt:
                reply_txt = (
                    "Pronto no rádio, piloto. Diga “Apex” ou use o PTT."
                    if connected
                    else "Aguardando sessão do iRacing (modo espera)."
                )
            p.setFont(make_font(pixel_size=max(9, int(round(10.5 * sc))), weight=QFont.Weight.DemiBold))
            p.setPen(QColor("#f8fafc" if connected or self._preview_mode else "#cbd5e1"))
            reply_rect = QRectF(tx, cur_y, tw, max(18.0, top_h - cur_y - 5.0 * sc))
            p.drawText(reply_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, reply_txt)

            if has_card:
                card_rect = QRectF(10.0 * sc, top_h + 1.0 * sc, w - 20.0 * sc, max(40.0, h - top_h - 8.0 * sc))
                self._draw_context_card(p, card_rect, sc, accent)
        finally:
            p.end()


class GapRivalsWidget(QWidget):
    """Overlay compacto estilo SimHub ON TRACK: delta ao vivo e tendencia para o carro a frente e atras."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(260, 74)
        self._state: RaceState | None = None
        self._preview_mode = False
        self._last_sig: tuple | None = None
        self._ahead_hist: deque[tuple[float, float]] = deque(maxlen=24)
        self._behind_hist: deque[tuple[float, float]] = deque(maxlen=24)

    def set_preview_mode(self, enabled: bool) -> None:
        if self._preview_mode != bool(enabled):
            self._preview_mode = bool(enabled)
            self._last_sig = None
            self.update()

    @staticmethod
    def _pick_on_track(state: RaceState | None) -> tuple[RivalInfo | None, RivalInfo | None]:
        if state is None:
            return None, None
        ahead: RivalInfo | None = None
        behind: RivalInfo | None = None
        rel_ahead = [r for r in state.relative if not r.is_player and r.gap_to_player_sec is not None and r.gap_to_player_sec > 0.0]
        rel_behind = [r for r in state.relative if not r.is_player and r.gap_to_player_sec is not None and r.gap_to_player_sec < 0.0]
        if rel_ahead:
            ahead = min(rel_ahead, key=lambda r: float(r.gap_to_player_sec or 999.0))
        elif state.rival_ahead is not None:
            ahead = state.rival_ahead
        if rel_behind:
            behind = max(rel_behind, key=lambda r: float(r.gap_to_player_sec or -999.0))
        elif state.rival_behind is not None:
            behind = state.rival_behind
        return ahead, behind

    @staticmethod
    def _record_trend(hist: deque[tuple[float, float]], now: float, gap_abs: float | None) -> float | None:
        if gap_abs is None:
            hist.clear()
            return None
        hist.append((now, gap_abs))
        while hist and (now - hist[0][0]) > 4.0:
            hist.popleft()
        if len(hist) >= 2 and (now - hist[0][0]) >= 0.8:
            return gap_abs - hist[0][1]
        return None

    def set_state(self, state: RaceState) -> None:
        self._state = state
        if self._preview_mode:
            return
        now = time.monotonic()
        ahead, behind = self._pick_on_track(state)
        ag = abs(float(ahead.gap_to_player_sec)) if (ahead and ahead.gap_to_player_sec is not None) else None
        bg = abs(float(behind.gap_to_player_sec)) if (behind and behind.gap_to_player_sec is not None) else None
        tr_a = self._record_trend(self._ahead_hist, now, ag)
        tr_b = self._record_trend(self._behind_hist, now, bg)
        sig = (
            ahead.car_idx if ahead else None,
            round(ag, 2) if ag is not None else None,
            round(tr_a, 2) if tr_a is not None else None,
            behind.car_idx if behind else None,
            round(bg, 2) if bg is not None else None,
            round(tr_b, 2) if tr_b is not None else None,
        )
        if sig != self._last_sig:
            self._last_sig = sig
            self.update()

    @staticmethod
    def _contrast(col: QColor) -> QColor:
        lum = 0.299 * col.red() + 0.587 * col.green() + 0.114 * col.blue()
        return QColor("#090b0f") if lum > 135 else QColor("#f8fafc")

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w, h = float(self.width()), float(self.height())
        sc = max(0.75, min(1.50, w / 340.0))

        ahead, behind = self._pick_on_track(self._state)
        use_sample = self._preview_mode and ahead is None and behind is None
        if use_sample:
            cards = [
                ("À FRENTE", "P2 #7", "M2", "#38bdf8", "Yuji Sato", "+0.68s", True, "▲ -0.14s · 1:33.5", QColor("#4ade80")),
                ("ATRÁS", "P4 #12", "GT3", "#f59e0b", "D. Eisenbach", "-1.42s", False, "▼ +0.09s · 1:34.1", QColor("#f87171")),
            ]
        else:
            def _make_card(label: str, r: RivalInfo | None, sign: str, base_col: QColor, hist: deque[tuple[float, float]]):
                if r is None:
                    return (label, "--", "", "#475569", "Sem tráfego", "—", False, "—", QColor("#64748b"))
                gap_abs = abs(float(r.gap_to_player_sec)) if r.gap_to_player_sec is not None else None
                is_close = gap_abs is not None and gap_abs < 1.0
                gap_txt = f"{sign}{gap_abs:.2f}s" if gap_abs is not None else "—"
                pos_n = r.class_position or r.position
                badge_txt = f"P{pos_n} #{r.car_number}" if r.car_number else f"P{pos_n}"
                trend_txt = ""
                if len(hist) >= 2 and (hist[-1][0] - hist[0][0]) >= 0.8:
                    diff = hist[-1][1] - hist[0][1]
                    if diff <= -0.05:
                        trend_txt = f"▲ {diff:.2f}s"
                    elif diff >= 0.05:
                        trend_txt = f"▼ +{diff:.2f}s"
                lap_txt = format_lap_time(r.last_lap_time_sec) if r.last_lap_time_sec else "-:--.---"
                meta = f"{trend_txt} · {lap_txt}" if trend_txt else f"Últ {lap_txt}"
                col = QColor("#fbbf24") if is_close else base_col
                return (label, badge_txt, r.car_class_name, r.car_class_color or "#38bdf8", r.driver_name, gap_txt, is_close, meta, col)

            cards = [
                _make_card("À FRENTE", ahead, "+", QColor("#4ade80"), self._ahead_hist),
                _make_card("ATRÁS", behind, "-", QColor("#f87171"), self._behind_hist),
            ]

        any_close = any(c[6] for c in cards)
        panel = QRectF(2.0, 2.0, w - 4.0, h - 4.0)
        p.setBrush(QColor(10, 13, 18, 246))
        p.setPen(QPen(QColor("#f59e0b" if any_close else "#243142"), 1.5))
        p.drawRoundedRect(panel, 8.0 * sc, 8.0 * sc)

        hdr_h = 16.0 * sc
        p.setFont(make_font(pixel_size=max(7, int(round(8.2 * sc))), weight=QFont.Weight.Bold))
        p.setPen(QColor("#94a3b8"))
        p.drawText(QRectF(8 * sc, 3.0 * sc, w - 16 * sc, hdr_h), Qt.AlignmentFlag.AlignCenter, "NA PISTA  ·  FRENTE & TRÁS")

        pad = 7.0 * sc
        gap_x = 6.0 * sc
        card_w = (w - pad * 2.0 - gap_x) * 0.5
        card_y = hdr_h + 3.0 * sc
        card_h = max(36.0, h - card_y - pad)

        for idx, (lbl, badge_txt, _cls, cls_hex, name, gap_txt, is_close, meta, val_col) in enumerate(cards):
            cx = pad + idx * (card_w + gap_x)
            cr = QRectF(cx, card_y, card_w, card_h)
            p.setBrush(QColor(18, 23, 31, 246))
            p.setPen(QPen(QColor("#f59e0b" if is_close else "#2d3b4f"), 1.1))
            p.drawRoundedRect(cr, 6.0 * sc, 6.0 * sc)

            p.setFont(make_font(pixel_size=max(7, int(round(7.6 * sc))), weight=QFont.Weight.Bold))
            p.setPen(QColor("#94a3b8"))
            p.drawText(QRectF(cx + 6 * sc, card_y + 3 * sc, card_w * 0.45, 13 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lbl)

            if badge_txt and badge_txt != "--":
                cc = QColor(cls_hex)
                if not cc.isValid():
                    cc = QColor("#38bdf8")
                bw = min(card_w * 0.46, 52.0 * sc)
                br = QRectF(cx + card_w - bw - 5 * sc, card_y + 3 * sc, bw, 13 * sc)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(cc)
                p.drawRoundedRect(br, 3.0, 3.0)
                p.setPen(self._contrast(cc))
                p.setFont(make_font(pixel_size=max(7, int(round(7.6 * sc))), weight=QFont.Weight.Bold))
                p.drawText(br, Qt.AlignmentFlag.AlignCenter, badge_txt)

            p.setPen(val_col)
            p.setFont(make_font(pixel_size=max(13, int(round(19.0 * sc))), weight=QFont.Weight.Bold))
            p.drawText(QRectF(cx + 6 * sc, card_y + 16 * sc, card_w - 12 * sc, 24 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, gap_txt)

            p.setPen(QColor("#f1f5f9"))
            p.setFont(make_font(pixel_size=max(8, int(round(9.4 * sc))), weight=QFont.Weight.DemiBold))
            el_name = p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, int(card_w - 12 * sc))
            p.drawText(QRectF(cx + 6 * sc, card_y + 40 * sc, card_w - 12 * sc, 13 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_name)

            p.setPen(QColor("#94a3b8"))
            p.setFont(make_font(pixel_size=max(7, int(round(7.8 * sc))), weight=QFont.Weight.Medium))
            el_meta = p.fontMetrics().elidedText(meta, Qt.TextElideMode.ElideRight, int(card_w - 12 * sc))
            p.drawText(QRectF(cx + 6 * sc, card_y + card_h - 15 * sc, card_w - 12 * sc, 12 * sc), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el_meta)
