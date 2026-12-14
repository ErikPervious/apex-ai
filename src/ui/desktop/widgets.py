from __future__ import annotations

from collections import deque
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from src.ui.desktop.assets import FONT_FAMILY, make_font


class HazardBannerWidget(QWidget):
    """Banner central responsivo com listras diagonais estilo Direcao de Prova."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._mode = "green"
        self._main_text = "BANDEIRA VERDE · PISTA LIVRE · RITMO NORMAL"
        self._sub_text = "JANELA DE PIT: CALCULANDO..."

    def set_banner(self, mode: str, main_text: str, sub_text: str) -> None:
        if mode != self._mode or main_text != self._main_text or sub_text != self._sub_text:
            self._mode = mode
            self._main_text = main_text
            self._sub_text = sub_text
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        s = max(0.85, min(2.0, h / 48.0))
        sub_h = max(12.0, 13.0 * s)
        outer = QRectF(1, 1, w - 2, max(20.0, h - sub_h * 0.72))

        if self._mode == "yellow":
            stripe_fg, stripe_bg = QColor("#f5c518"), QColor("#15181e")
            fill_col, text_col = QColor("#f5c518"), QColor("#111418")
            sub_bg, sub_fg = QColor("#f5c518"), QColor("#111418")
        elif self._mode == "red":
            stripe_fg, stripe_bg = QColor("#e63946"), QColor("#15181e")
            fill_col, text_col = QColor("#d92b3a"), QColor("#ffffff")
            sub_bg, sub_fg = QColor("#d92b3a"), QColor("#ffffff")
        elif self._mode == "blue":
            stripe_fg, stripe_bg = QColor("#29b6f6"), QColor("#15181e")
            fill_col, text_col = QColor("#13334c"), QColor("#7dd3fc")
            sub_bg, sub_fg = QColor("#1d4f73"), QColor("#e0f2fe")
        elif self._mode == "offline":
            stripe_fg, stripe_bg = QColor("#334155"), QColor("#121720")
            fill_col, text_col = QColor("#161e29"), QColor("#cbd5e1")
            sub_bg, sub_fg = QColor("#243040"), QColor("#94a3b8")
        else:
            stripe_fg, stripe_bg = QColor("#25b864"), QColor("#151c22")
            fill_col, text_col = QColor("#162c22"), QColor("#57f296")
            sub_bg, sub_fg = QColor("#1f3d2f"), QColor("#b9f6ca")

        clip = QPainterPath()
        clip.addRoundedRect(outer, 6 * s, 6 * s)
        p.save()
        p.setClipPath(clip)
        p.fillRect(outer, stripe_bg)
        stripe_w = max(8, int(10 * s))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(stripe_fg)
        for x in range(-int(h), int(w) + int(h), stripe_w * 2):
            poly = QPolygonF([
                QPointF(x, outer.bottom()),
                QPointF(x + stripe_w, outer.bottom()),
                QPointF(x + stripe_w + h, outer.top()),
                QPointF(x + h, outer.top()),
            ])
            p.drawPolygon(poly)
        p.restore()

        pad_x = max(5.0, 6.0 * s)
        pad_y = max(4.0, 4.5 * s)
        inner = outer.adjusted(pad_x, pad_y, -pad_x, -pad_y)
        p.setBrush(fill_col)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(inner, 4, 4)

        prefix = "▲  " if self._mode in ("yellow", "red") else ("○  " if self._mode == "offline" else "●  ")
        full_main = prefix + self._main_text
        px_main = max(11, int(12 * s))
        font_main = make_font(pixel_size=px_main, weight=QFont.Weight.Bold)
        p.setFont(font_main)
        avail_w = max(40, int(inner.width() - 14))
        if p.fontMetrics().horizontalAdvance(full_main) > avail_w and px_main > 10:
            font_main = make_font(pixel_size=max(10, px_main - 2), weight=QFont.Weight.Bold)
            p.setFont(font_main)
        main_txt = p.fontMetrics().elidedText(full_main, Qt.TextElideMode.ElideRight, avail_w)
        p.setPen(text_col)
        p.drawText(inner, Qt.AlignmentFlag.AlignCenter, main_txt)

        sub_font = make_font(pixel_size=max(9, int(9.5 * s)), weight=QFont.Weight.Bold)
        p.setFont(sub_font)
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(self._sub_text) + int(24 * s)
        sub_rect = QRectF((w - tw) / 2, outer.bottom() - sub_h * 0.28, tw, sub_h)
        p.setBrush(sub_bg)
        p.setPen(QPen(QColor("#11151b"), 1.2))
        p.drawRoundedRect(sub_rect, 4, 4)
        p.setPen(sub_fg)
        p.drawText(sub_rect, Qt.AlignmentFlag.AlignCenter, self._sub_text)


class CarDiagramWidget(QWidget):
    """Diagrama vetorial top-down do carro escalando automaticamente com o painel."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(88, 140)
        self._damage_level = 0
        self._abs_active = False

    def set_status(self, damage_level: int, abs_active: bool) -> None:
        if damage_level != self._damage_level or abs_active != self._abs_active:
            self._damage_level = damage_level
            self._abs_active = abs_active
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        scale = min((w - 10) / 84.0, (h - 14) / 146.0)
        p.translate(w / 2.0, h / 2.0)
        p.scale(scale, scale)

        body_col = QColor("#8e9ba8")
        dark_col = QColor("#2a323d")
        tire_col = QColor("#394350")
        outline = QPen(QColor("#cfd8e3"), 1.2)
        accent_col = QColor("#2fd675") if self._damage_level == 0 else (QColor("#f5b82e") if self._damage_level == 1 else QColor("#e03c4a"))

        wheel_rects = [
            QRectF(-34, -46, 13, 25),
            QRectF(21, -46, 13, 25),
            QRectF(-36, 20, 15, 29),
            QRectF(21, 20, 15, 29),
        ]
        p.setBrush(tire_col)
        for idx, wr in enumerate(wheel_rects):
            p.setPen(QPen(QColor("#ff4d5a") if (self._abs_active and idx < 2) else QColor("#6b7888"), 1.6 if (self._abs_active and idx < 2) else 1.2))
            p.drawRoundedRect(wr, 3, 3)

        p.setPen(QPen(QColor("#5b6675"), 2.0))
        p.drawLine(QPointF(-21, -34), QPointF(-7, -30))
        p.drawLine(QPointF(21, -34), QPointF(7, -30))
        p.drawLine(QPointF(-21, 34), QPointF(-10, 34))
        p.drawLine(QPointF(21, 34), QPointF(10, 34))

        p.setPen(QPen(accent_col, 1.3))
        p.setBrush(body_col)
        fw = QPolygonF([
            QPointF(-28, -58), QPointF(0, -68), QPointF(28, -58),
            QPointF(26, -50), QPointF(0, -56), QPointF(-26, -50),
        ])
        p.drawPolygon(fw)

        p.setPen(outline)
        p.setBrush(QColor("#788696"))
        chassis = QPainterPath()
        chassis.moveTo(0, -65)
        chassis.lineTo(7, -36)
        chassis.lineTo(18, -14)
        chassis.lineTo(20, 18)
        chassis.lineTo(11, 48)
        chassis.lineTo(-11, 48)
        chassis.lineTo(-20, 18)
        chassis.lineTo(-18, -14)
        chassis.lineTo(-7, -36)
        chassis.closeSubpath()
        p.drawPath(chassis)

        p.setBrush(dark_col)
        p.setPen(QPen(QColor("#aebbc9"), 1.1))
        p.drawEllipse(QRectF(-7, -16, 14, 24))
        p.setPen(QPen(QColor("#dce4ee"), 1.8))
        p.drawArc(QRectF(-6, -15, 12, 16), 0, 180 * 16)

        p.setPen(QPen(accent_col, 1.3))
        p.setBrush(body_col)
        p.drawRoundedRect(QRectF(-22, 54, 44, 13), 2, 2)


class DiagBarRow(QWidget):
    """Linha de diagnostico escalavel: rotulo + valor colorido + barra horizontal."""

    def __init__(self, label: str, value_text: str, pct: float = 100.0, color: str = "#2fd675", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pct = pct
        self._color = color
        self._font_px = 10

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 1, 0, 2)
        lay.setSpacing(3)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        self._lbl = QLabel(label)
        self._val = QLabel(value_text)
        top.addWidget(self._lbl)
        top.addSpacing(6)
        top.addWidget(self._val)
        top.addStretch()
        lay.addLayout(top)

        self._bar = _MiniBar(pct, color)
        lay.addWidget(self._bar)
        self.apply_scale(1.0)

    def apply_scale(self, scale: float) -> None:
        self._font_px = max(9, int(round(10 * scale)))
        self._lbl.setStyleSheet(f"color: #93a1b2; font-size: {self._font_px}px; font-weight: 700; letter-spacing: 0.4px;")
        self._val.setStyleSheet(f"color: {self._color}; font-size: {self._font_px}px; font-weight: 800;")
        self._bar.setFixedHeight(max(5, int(round(6 * scale))))

    def set_data(self, value_text: str, pct: float, color: str) -> None:
        if self._val.text() != value_text:
            self._val.setText(value_text)
        if color != self._color:
            self._color = color
            self._val.setStyleSheet(f"color: {color}; font-size: {self._font_px}px; font-weight: 800;")
        if abs(pct - self._pct) >= 0.5 or color != self._bar._color.name():
            self._pct = pct
            self._bar.set_value(pct, color)


class _MiniBar(QWidget):
    def __init__(self, pct: float = 100.0, color: str = "#2fd675") -> None:
        super().__init__()
        self.setFixedHeight(6)
        self._pct = max(0.0, min(100.0, pct))
        self._color = QColor(color)

    def set_value(self, pct: float, color: str) -> None:
        self._pct = max(0.0, min(100.0, pct))
        self._color = QColor(color)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height())
        rad = r.height() / 2.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#242d39"))
        p.drawRoundedRect(r, rad, rad)
        fw = r.width() * (self._pct / 100.0)
        if fw > 1:
            p.setBrush(self._color)
            p.drawRoundedRect(QRectF(0, 0, fw, r.height()), rad, rad)


class TireCornerWidget(QWidget):
    """Widget de um pneu (FL/FR/RL/RR) exibindo apenas dados reais da SDK (pressao fria + ultimo box)."""

    def __init__(self, corner: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._corner = corner
        self._temp_c: float | None = None
        self._pressure: float | None = None
        self._life_pct: float | None = None
        self._stint_laps: int = 0
        self._compound = "D"
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(60)

    def set_tire(
        self,
        temp_c: float | None,
        pressure_bar: float | None,
        life_pct: float | None,
        compound: str = "D",
        stint_laps: int = 0,
    ) -> None:
        if (
            temp_c != self._temp_c
            or pressure_bar != self._pressure
            or life_pct != self._life_pct
            or compound != self._compound
            or stint_laps != self._stint_laps
        ):
            self._temp_c = temp_c
            self._pressure = pressure_bar
            self._life_pct = max(0.0, min(100.0, life_pct)) if life_pct is not None else None
            self._compound = compound
            self._stint_laps = stint_laps
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        s = max(0.85, min(2.0, min(w / 145.0, h / 66.0)))

        if self._life_pct is not None:
            life_col = QColor("#2fd675") if self._life_pct >= 60 else (QColor("#f5b82e") if self._life_pct >= 30 else QColor("#e03c4a"))
            bar_pct = self._life_pct
            foot_txt = f"{int(round(self._life_pct))}% (BOX)"
        else:
            life_col = QColor("#56c8ff")
            bar_pct = 100.0
            foot_txt = f"STINT {self._stint_laps}V"

        comp_col = QColor("#38bdf8") if self._compound == "W" else QColor("#f5c518")

        rad = max(15.0, min(h * 0.36, 20.0 * s))
        cx = rad + 6.0 * s
        cy = h / 2.0

        p.setPen(QPen(QColor("#525f70"), max(3.5, 4.5 * s)))
        p.setBrush(QColor("#141921"))
        p.drawEllipse(QPointF(cx, cy), rad, rad)
        p.setPen(QPen(comp_col, max(1.5, 2.0 * s)))
        inner_r = rad * 0.80
        p.drawArc(QRectF(cx - inner_r, cy - inner_r, inner_r * 2, inner_r * 2), 30 * 16, 120 * 16)
        p.drawArc(QRectF(cx - inner_r, cy - inner_r, inner_r * 2, inner_r * 2), 210 * 16, 120 * 16)
        p.setPen(QPen(QColor("#8a97a8"), max(1.1, 1.3 * s)))
        spoke_r = rad * 0.58
        for deg in range(0, 360, 60):
            r_rad = math.radians(deg)
            p.drawLine(QPointF(cx, cy), QPointF(cx + math.cos(r_rad) * spoke_r, cy + math.sin(r_rad) * spoke_r))
        p.setBrush(QColor("#c7d2df"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), rad * 0.2, rad * 0.2)

        tx = cx + rad + 10.0 * s
        block_h = 54.0 * s
        top_y = max(4.0, (h - block_h) / 2.0)

        f_title = make_font(pixel_size=max(11, int(12.5 * s)), weight=QFont.Weight.Bold)
        p.setFont(f_title)
        p.setPen(QColor("#eef3f8"))
        badge_sz = max(16.0, 18.0 * s)
        temp_str = f"{int(round(self._temp_c))}°C" if self._temp_c is not None else "--°C"
        p.drawText(QRectF(tx, top_y, w - tx - badge_sz - 6, 16 * s), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{self._corner}: {temp_str}")

        badge = QRectF(w - badge_sz - 4, top_y, badge_sz, badge_sz)
        p.setPen(QPen(comp_col, max(1.3, 1.5 * s)))
        p.setBrush(QColor("#1a2029"))
        p.drawEllipse(badge)
        f_b = make_font(pixel_size=max(9, int(10 * s)), weight=QFont.Weight.Bold)
        p.setFont(f_b)
        p.setPen(comp_col)
        p.drawText(badge, Qt.AlignmentFlag.AlignCenter, self._compound)

        f_sub = make_font(pixel_size=max(10, int(10.5 * s)))
        p.setFont(f_sub)
        p.setPen(QColor("#92a0b3"))
        press_str = f"{self._pressure:.2f} BAR (FRIO)" if self._pressure is not None else "-- BAR"
        p.drawText(QRectF(tx, top_y + 16 * s, w - tx - 4, 14 * s), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, press_str)

        bar_h = max(5.0, 6.0 * s)
        bar_y = top_y + 33 * s
        bar_rect = QRectF(tx, bar_y, max(20.0, w - tx - 6), bar_h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#252e3a"))
        p.drawRoundedRect(bar_rect, bar_h / 2.0, bar_h / 2.0)
        p.setBrush(life_col if self._life_pct is not None else QColor("#2c4960"))
        p.drawRoundedRect(QRectF(tx, bar_y, bar_rect.width() * (bar_pct / 100.0), bar_h), bar_h / 2.0, bar_h / 2.0)

        f_pct = make_font(pixel_size=max(9.5, int(10.5 * s)), weight=QFont.Weight.Bold)
        p.setFont(f_pct)
        p.setPen(life_col)
        p.drawText(QRectF(tx, bar_y + bar_h + 2 * s, max(60.0, w - tx - 6), 14 * s), Qt.AlignmentFlag.AlignLeft, foot_txt)


class TactileTileButton(QPushButton):
    """Botao tatil 4x3 totalmente responsivo: icone, titulo e badges escalam com o tamanho do botao."""

    def __init__(
        self,
        title: str,
        icon_name: str,
        corner_mark: str = "→",
        subtitle: str = "",
        danger: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._title = title
        self._icon_name = icon_name
        self._corner_mark = corner_mark
        self._subtitle = subtitle
        self._danger = danger
        self._hovered = False
        self._pressed = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(42)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        self._pressed = True
        self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        enabled = self.isEnabled()
        if not enabled:
            p.setOpacity(0.38)
        hovered = self._hovered and enabled
        pressed = self._pressed and enabled
        r = QRectF(1.2, 1.2, self.width() - 2.4, self.height() - 2.4)
        compact_horizontal = r.width() > r.height() * 1.65
        s = max(0.85, min(1.8, r.height() / (54.0 if compact_horizontal else 84.0)))

        if self._danger:
            bg_top = QColor("#5d1f28" if hovered else "#471820")
            bg_bot = QColor("#3c131a" if hovered else "#2d1016")
            border_col = QColor("#ff5263" if hovered else "#d93b4b")
            fg_col = QColor("#ffd6da")
        else:
            bg_top = QColor("#293646" if hovered else "#1d2531")
            bg_bot = QColor("#1d2633" if hovered else "#161c25")
            border_col = QColor("#56c8ff" if hovered else "#2d394a")
            fg_col = QColor("#cfe0f2")

        if pressed:
            bg_top = bg_top.darker(115)
            bg_bot = bg_bot.darker(115)

        grad = QLinearGradient(r.topLeft(), r.bottomLeft())
        grad.setColorAt(0.0, bg_top)
        grad.setColorAt(1.0, bg_bot)

        p.setBrush(grad)
        p.setPen(QPen(border_col, 1.5 if (self._danger or hovered) else 1.1))
        p.drawRoundedRect(r, 8.0, 8.0)

        if compact_horizontal:
            icon_box_w = min(r.height() * 0.92, 46.0 * s)
            icx = r.left() + icon_box_w * 0.56
            icy = r.center().y()
            p.save()
            p.translate(icx, icy)
            icon_scale = max(0.68, min(1.35, r.height() / 56.0))
            p.scale(icon_scale, icon_scale)
            self._draw_icon(p, 0.0, 0.0, fg_col)
            p.restore()

            tx = r.left() + icon_box_w + 4.0
            tw = max(36.0, r.right() - tx - 10.0)
            title_px = max(10, min(16, int(r.height() * 0.24)))
            p.setFont(make_font(pixel_size=title_px, weight=QFont.Weight.Bold))
            p.setPen(QColor("#ffffff") if self._danger else QColor("#eaf1f9"))
            if self._subtitle:
                p.drawText(QRectF(tx, r.top() + r.height() * 0.14, tw, r.height() * 0.44), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._title)
                p.setFont(make_font(pixel_size=max(9, int(title_px * 0.78)), weight=QFont.Weight.DemiBold))
                p.setPen(QColor("#ff9aa4") if self._danger else QColor("#7e92a8"))
                p.drawText(QRectF(tx, r.top() + r.height() * 0.54, tw, r.height() * 0.34), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._subtitle)
            else:
                elided = p.fontMetrics().elidedText(self._title, Qt.TextElideMode.ElideRight, int(tw))
                p.drawText(QRectF(tx, r.top(), tw, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
            return

        dim = min(r.width(), r.height())
        if self._corner_mark and not self._danger:
            p.setFont(make_font(pixel_size=max(10, int(11 * s)), weight=QFont.Weight.Bold))
            p.setPen(QColor("#7e8fa3"))
            p.drawText(QRectF(r.right() - 26 * s, r.top() + 5 * s, 20 * s, 16 * s), Qt.AlignmentFlag.AlignRight, self._corner_mark)

        cx = r.center().x()
        cy = r.top() + r.height() * 0.38
        p.save()
        p.translate(cx, cy)
        icon_scale = max(0.82, min(1.8, dim / 82.0))
        p.scale(icon_scale, icon_scale)
        self._draw_icon(p, 0.0, 0.0, fg_col)
        p.restore()

        title_px = max(10, min(18, int(dim * 0.13)))
        p.setFont(make_font(pixel_size=title_px, weight=QFont.Weight.Bold))
        p.setPen(QColor("#ffffff") if self._danger else QColor("#e6eef7"))

        sub_px = max(9, min(13, int(dim * 0.095)))
        if self._subtitle:
            title_y = r.bottom() - (title_px + sub_px + 12 * min(1.3, s))
            p.drawText(QRectF(r.left() + 6, title_y, r.width() - 12, title_px + 5), Qt.AlignmentFlag.AlignCenter, self._title)
            p.setFont(make_font(pixel_size=sub_px, weight=QFont.Weight.Bold))
            p.setPen(QColor("#ff9aa4") if self._danger else QColor("#8ea0b5"))
            p.drawText(QRectF(r.left() + 6, title_y + title_px + 3, r.width() - 12, sub_px + 3), Qt.AlignmentFlag.AlignCenter, self._subtitle)
        else:
            title_y = r.bottom() - (title_px + 10 * min(1.3, s))
            p.drawText(QRectF(r.left() + 6, title_y, r.width() - 12, title_px + 5), Qt.AlignmentFlag.AlignCenter, self._title)

    def _draw_icon(self, p: QPainter, cx: float, cy: float, col: QColor) -> None:
        pen = QPen(col, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)

        name = self._icon_name
        if name == "flag":
            p.drawLine(QPointF(cx - 12, cy - 13), QPointF(cx - 12, cy + 14))
            cell = 5.5
            for row in range(3):
                for col_i in range(4):
                    if (row + col_i) % 2 == 0:
                        p.fillRect(QRectF(cx - 10 + col_i * cell, cy - 13 + row * cell, cell, cell), col)
            p.drawRect(QRectF(cx - 10, cy - 13, cell * 4, cell * 3))
        elif name == "wrench":
            p.drawLine(QPointF(cx - 11, cy + 11), QPointF(cx + 6, cy - 6))
            p.drawArc(QRectF(cx + 2, cy - 15, 13, 13), 45 * 16, 270 * 16)
            p.drawEllipse(QPointF(cx - 11, cy + 11), 3, 3)
        elif name == "wing":
            p.drawLine(QPointF(cx - 16, cy - 9), QPointF(cx - 16, cy + 9))
            p.drawLine(QPointF(cx + 16, cy - 9), QPointF(cx + 16, cy + 9))
            p.drawLine(QPointF(cx - 16, cy - 3), QPointF(cx - 3, cy - 3))
            p.drawLine(QPointF(cx + 3, cy - 3), QPointF(cx + 16, cy - 3))
            p.drawLine(QPointF(cx - 16, cy + 5), QPointF(cx + 16, cy + 5))
            p.drawPolyline(QPolygonF([QPointF(cx + 2, cy - 11), QPointF(cx - 3, cy - 1), QPointF(cx + 3, cy + 1), QPointF(cx - 2, cy + 10)]))
        elif name == "rivals":
            p.drawEllipse(QPointF(cx + 3, cy + 2), 11, 11)
            p.drawLine(QPointF(cx + 3, cy - 9), QPointF(cx + 3, cy - 13))
            p.drawLine(QPointF(cx, cy - 13), QPointF(cx + 6, cy - 13))
            p.drawLine(QPointF(cx + 3, cy + 2), QPointF(cx + 8, cy - 3))
            p.drawPolyline(QPolygonF([QPointF(cx - 16, cy - 4), QPointF(cx - 12, cy), QPointF(cx - 16, cy + 4)]))
            p.drawPolyline(QPolygonF([QPointF(cx - 11, cy - 4), QPointF(cx - 7, cy), QPointF(cx - 11, cy + 4)]))
        elif name == "strategy":
            p.drawEllipse(QPointF(cx + 3, cy + 1), 11, 11)
            p.drawLine(QPointF(cx + 3, cy - 10), QPointF(cx + 3, cy - 14))
            p.drawLine(QPointF(cx + 3, cy + 1), QPointF(cx + 8, cy - 3))
            p.drawEllipse(QRectF(cx - 16, cy + 2, 11, 5))
            p.drawArc(QRectF(cx - 16, cy + 7, 11, 5), 180 * 16, 180 * 16)
        elif name == "tire":
            p.drawEllipse(QPointF(cx, cy), 14, 14)
            p.drawEllipse(QPointF(cx, cy), 8, 8)
            p.drawEllipse(QPointF(cx, cy), 2.5, 2.5)
        elif name == "fuel":
            p.drawRoundedRect(QRectF(cx - 11, cy - 13, 16, 25), 2, 2)
            p.fillRect(QRectF(cx - 8, cy - 9, 10, 7), col)
            p.drawLine(QPointF(cx + 5, cy - 6), QPointF(cx + 11, cy - 1))
            p.drawLine(QPointF(cx + 11, cy - 1), QPointF(cx + 11, cy + 9))
            p.drawLine(QPointF(cx - 13, cy + 12), QPointF(cx + 7, cy + 12))
        elif name == "weather":
            p.drawArc(QRectF(cx - 13, cy - 11, 14, 14), 60 * 16, 195 * 16)
            p.drawArc(QRectF(cx - 5, cy - 15, 16, 16), 0, 175 * 16)
            p.drawArc(QRectF(cx + 3, cy - 9, 11, 12), -90 * 16, 165 * 16)
            p.drawLine(QPointF(cx - 10, cy + 3), QPointF(cx + 9, cy + 3))
            for dx in (-7, 0, 7):
                p.drawLine(QPointF(cx + dx, cy + 7), QPointF(cx + dx - 2, cy + 12))
        elif name == "track":
            path = QPainterPath()
            path.moveTo(cx - 10, cy + 13)
            path.cubicTo(cx - 14, cy + 2, cx + 14, cy + 4, cx + 8, cy - 4)
            path.cubicTo(cx + 4, cy - 9, cx - 8, cy - 8, cx - 2, cy - 14)
            p.drawPath(path)
        elif name == "brake":
            p.drawEllipse(QPointF(cx, cy), 13, 13)
            p.drawEllipse(QPointF(cx, cy), 5, 5)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(cx + 6, cy - 11, 7, 13), 2, 2)
        elif name == "ers":
            p.drawRoundedRect(QRectF(cx - 15, cy - 9, 27, 18), 3, 3)
            p.fillRect(QRectF(cx + 12, cy - 4, 3, 8), col)
            p.drawPolyline(QPolygonF([QPointF(cx, cy - 6), QPointF(cx - 4, cy + 1), QPointF(cx + 1, cy + 1), QPointF(cx - 2, cy + 7)]))
        elif name == "pit_red":
            p.fillRect(QRectF(cx - 18, cy - 16, 36, 11), QColor("#ef4444"))
            p.setPen(QColor("#ffffff"))
            f_pl = make_font(pixel_size=8, weight=QFont.Weight.Bold)
            p.setFont(f_pl)
            p.drawText(QRectF(cx - 18, cy - 16, 36, 11), Qt.AlignmentFlag.AlignCenter, "PIT LANE")
            p.setPen(QPen(QColor("#ff9aa4"), 1.8))
            p.drawRoundedRect(QRectF(cx - 11, cy + 1, 22, 9), 3, 3)
            p.drawLine(QPointF(cx - 7, cy + 1), QPointF(cx - 4, cy - 4))
            p.drawLine(QPointF(cx + 7, cy + 1), QPointF(cx + 4, cy - 4))
            p.drawLine(QPointF(cx - 4, cy - 4), QPointF(cx + 4, cy - 4))


class RadioWaveformWidget(QWidget):
    """Forma de onda simetrica em tempo real responsiva (ENG AUDIO FEED - LIVE)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(64)
        self._bars: deque[float] = deque([0.06] * 110, maxlen=110)
        self._status_label = "ENG AUDIO FEED · LIVE"
        self._active_color = QColor("#9cb1c7")

    def push_level(self, rms: float, speaking: bool = False, status_text: str = "") -> None:
        if speaking:
            t = time.monotonic() * 24.0
            amp = 0.14 + 0.84 * abs(math.sin(t) * math.cos(t * 0.37) * math.sin(t * 0.71 + 0.8))
            self._active_color = QColor("#7dd3fc")
        else:
            amp = min(0.95, max(0.05, rms * 18.0))
            self._active_color = QColor("#52e08d") if amp > 0.22 else QColor("#8799ad")

        self._bars.append(amp)
        if status_text:
            self._status_label = status_text
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        s = max(0.85, min(2.0, r.height() / 76.0))

        p.setBrush(QColor("#11161e"))
        p.setPen(QPen(QColor("#273240"), 1))
        p.drawRoundedRect(r, 6, 6)

        hdr_h = 18 * s
        mid_y = r.top() + hdr_h + (r.height() - hdr_h - 6) / 2.0
        p.setPen(QPen(QColor(255, 255, 255, 16), 1))
        p.drawLine(QPointF(r.left() + 8, mid_y), QPointF(r.right() - 8, mid_y))
        for gx in range(int(r.left()) + 50, int(r.right()), int(54 * s)):
            p.drawLine(QPointF(gx, r.top() + hdr_h), QPointF(gx, r.bottom() - 6))

        f_lbl = make_font(pixel_size=max(9, int(10 * s)), weight=QFont.Weight.Bold)
        p.setFont(f_lbl)
        p.setPen(QColor("#8394a8"))
        p.drawText(QRectF(10, 4, r.width() - 20, hdr_h), Qt.AlignmentFlag.AlignLeft, self._status_label)

        bars = list(self._bars)
        usable_w = r.width() - 20
        step = usable_w / max(1, len(bars))
        max_h = max(8.0, (r.height() - hdr_h - 12) / 2.0)

        p.setPen(QPen(self._active_color, max(1.6, 2.0 * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for i, val in enumerate(bars):
            x = r.left() + 10 + i * step
            hh = max(2.0, val * max_h)
            p.drawLine(QPointF(x, mid_y - hh), QPointF(x, mid_y + hh))


class GapBarWidget(QWidget):
    """Barra centralizada de ganho/perda de gap escalavel."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(9)
        self._value = 0.0

    def set_delta(self, norm_val: float) -> None:
        self._value = max(-1.0, min(1.0, norm_val))
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        rad = max(2.5, (h - 3) / 2.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#252e3a"))
        p.drawRoundedRect(QRectF(0, 1.5, w, h - 3), rad, rad)

        cx = w / 2.0
        span = (w / 2.0) * abs(self._value)
        if self._value >= 0:
            p.setBrush(QColor("#2fd675"))
            p.drawRoundedRect(QRectF(cx, 1.5, max(4.0, span), h - 3), rad, rad)
        else:
            p.setBrush(QColor("#e03c4a"))
            p.drawRoundedRect(QRectF(cx - max(4.0, span), 1.5, max(4.0, span), h - 3), rad, rad)

        p.setPen(QPen(QColor("#dce4ee"), 1.6))
        p.drawLine(QPointF(cx, 0), QPointF(cx, h))


class FuelLineChartWidget(QWidget):
    """Grafico de linha de combustivel responsivo com area ciano e nos destacados."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(76)
        self._points: list[float] = []

    def set_points(self, values: list[float]) -> None:
        new_pts = values[-6:] if values else []
        if new_pts != self._points:
            self._points = new_pts
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        s = max(0.85, min(2.0, h / 95.0))
        left, right, top, bottom = 26.0 * s, 10.0 * s, 10.0 * s, 18.0 * s
        pw = max(10.0, w - left - right)
        ph = max(10.0, h - top - bottom)

        max_v = max(30.0, max(self._points) * 1.15) if self._points else 30.0

        f_ax = make_font(pixel_size=max(9, int(10 * s)))
        p.setFont(f_ax)
        for step_i in range(4):
            y = top + (ph / 3.0) * step_i
            p.setPen(QPen(QColor(255, 255, 255, 22), 1))
            p.drawLine(QPointF(left, y), QPointF(w - right, y))
            val = int(round(max_v * (1.0 - step_i / 3.0)))
            p.setPen(QColor("#788699"))
            p.drawText(QRectF(0, y - 7 * s, left - 5, 14 * s), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(val))

        pts = self._points
        if not pts:
            return
        if len(pts) < 2:
            pts = [pts[0], pts[0]]

        coords: list[QPointF] = []
        for idx, val in enumerate(pts):
            x = left + (idx / max(1, len(pts) - 1)) * pw
            y = top + ph * (1.0 - max(0.0, min(1.0, val / max_v)))
            coords.append(QPointF(x, y))
            p.setPen(QColor("#788699"))
            p.drawText(QRectF(x - 10 * s, h - bottom + 2, 20 * s, bottom - 2), Qt.AlignmentFlag.AlignCenter, str(idx + 1))

        area = QPainterPath()
        area.moveTo(coords[0].x(), top + ph)
        for c in coords:
            area.lineTo(c)
        area.lineTo(coords[-1].x(), top + ph)
        area.closeSubpath()
        grad = QLinearGradient(0, top, 0, top + ph)
        grad.setColorAt(0.0, QColor(56, 189, 248, 95))
        grad.setColorAt(1.0, QColor(56, 189, 248, 8))
        p.fillPath(area, grad)

        p.setPen(QPen(QColor("#56c8ff"), max(2.0, 2.4 * s)))
        for i in range(len(coords) - 1):
            p.drawLine(coords[i], coords[i + 1])

        p.setBrush(QColor("#8ee0ff"))
        p.setPen(QPen(QColor("#142230"), 1.4))
        node_r = max(3.2, 4.0 * s)
        for c in coords:
            p.drawEllipse(c, node_r, node_r)


class SpeedTraceWidget(QWidget):
    """Mini-tracado ao vivo de velocidade + pontos vermelhos de ABS (aproveita espaco em telas altas)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(32)
        self._samples: deque[tuple[float, bool]] = deque(maxlen=90)

    def push_sample(self, speed_kph: float, abs_active: bool) -> None:
        self._samples.append((speed_kph, abs_active))
        self.update()

    def clear(self) -> None:
        if self._samples:
            self._samples.clear()
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        p.setBrush(QColor("#10151c"))
        p.setPen(QPen(QColor("#25303e"), 1))
        p.drawRoundedRect(r, 6, 6)

        pts = list(self._samples)
        if len(pts) < 2:
            return

        max_v = max(260.0, max(v for v, _ in pts))
        pad = 6.0
        coords: list[tuple[QPointF, bool]] = []
        for idx, (v, is_abs) in enumerate(pts):
            x = r.left() + pad + (idx / (len(pts) - 1)) * (r.width() - pad * 2)
            y = r.bottom() - pad - (v / max_v) * (r.height() - pad * 2)
            coords.append((QPointF(x, y), is_abs))

        area = QPainterPath()
        area.moveTo(coords[0][0].x(), r.bottom() - 2)
        for pt, _ in coords:
            area.lineTo(pt)
        area.lineTo(coords[-1][0].x(), r.bottom() - 2)
        area.closeSubpath()
        grad = QLinearGradient(0, r.top(), 0, r.bottom())
        grad.setColorAt(0.0, QColor(56, 189, 248, 70))
        grad.setColorAt(1.0, QColor(56, 189, 248, 0))
        p.fillPath(area, grad)

        p.setPen(QPen(QColor("#4cc9f0"), 1.8))
        for i in range(len(coords) - 1):
            p.drawLine(coords[i][0], coords[i + 1][0])

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ff3b4e"))
        for pt, is_abs in coords:
            if is_abs:
                p.drawEllipse(pt, 2.8, 2.8)
