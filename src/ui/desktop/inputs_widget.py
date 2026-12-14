from __future__ import annotations

from collections import deque
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from src.telemetry.state import RaceState
from src.ui.desktop.assets import make_font


class InputsTelemetryWidget(QWidget):
    """Real-time 60 Hz pedal trace, capsule bars, RPM arc and steering gauge."""

    def __init__(self, embedded: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._embedded = embedded
        self._samples: deque[tuple[float, float, float, float, bool]] = deque(maxlen=180)
        self._gear: int = 0
        self._speed_kph: float = 0.0
        self._rpm: float = 0.0
        self._rpm_shift: float = 7600.0
        self._rpm_redline: float = 8200.0
        self._steer_rad: float = 0.0
        self._throttle: float = 0.0
        self._brake: float = 0.0
        self._clutch: float = 0.0
        self._abs_active: bool = False
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(360 if embedded else 500, 88 if embedded else 108)

    def clear(self) -> None:
        self._samples.clear()
        self._gear = 0
        self._speed_kph = 0.0
        self._rpm = 0.0
        self._steer_rad = 0.0
        self._throttle = 0.0
        self._brake = 0.0
        self._clutch = 0.0
        self._abs_active = False
        self.update()

    def push_state(self, state: RaceState) -> None:
        self._throttle = state.inputs.throttle
        self._brake = state.inputs.brake
        self._clutch = state.inputs.clutch
        self._steer_rad = state.inputs.steering_rad
        self._gear = state.gear
        self._speed_kph = state.speed_kph
        self._rpm = state.rpm
        self._rpm_shift = state.rpm_shift or 7600.0
        self._rpm_redline = state.rpm_redline or 8200.0
        self._abs_active = state.incidents.brake_abs_active
        self._samples.append(
            (self._throttle, self._brake, self._clutch, self._steer_rad, self._abs_active)
        )
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w, h = float(self.width()), float(self.height())
        s = max(0.82, min(1.45, h / 108.0))

        outer = QRectF(0.75, 0.75, w - 1.5, h - 1.5)
        bg_grad = QLinearGradient(outer.topLeft(), outer.bottomLeft())
        bg_grad.setColorAt(0.0, QColor(20, 27, 38, 255 if self._embedded else 240))
        bg_grad.setColorAt(1.0, QColor(11, 15, 22, 255 if self._embedded else 242))
        p.setBrush(bg_grad)
        p.setPen(QPen(QColor(255, 255, 255, 28), 1.1))
        p.drawRoundedRect(outer, 11.0, 11.0)

        pad = 10.0 * s
        trace_rect = QRectF(pad, pad + 8 * s, w * 0.49, h - pad * 2.0 - 8 * s)
        bars_x = trace_rect.right() + 12.0 * s
        bars_w = w * 0.145
        rpm_x = bars_x + bars_w + 10.0 * s
        rpm_w = w * 0.175
        steer_x = rpm_x + rpm_w + 6.0 * s
        steer_w = max(46.0, w - steer_x - pad)

        self._draw_trace(p, trace_rect, s)
        self._draw_pedal_bars(p, bars_x, bars_w, pad, h, s)
        self._draw_rpm_gear(p, rpm_x, rpm_w, h, s)
        self._draw_steering(p, steer_x, steer_w, h, s)

    def _draw_trace(self, p: QPainter, rect: QRectF, s: float) -> None:
        p.setPen(QPen(QColor(255, 255, 255, 14), 1.0))
        p.setBrush(QColor(9, 13, 20, 185))
        p.drawRoundedRect(rect.adjusted(-2, -4, 2, 2), 7.0, 7.0)

        leg_y = rect.top() - 13.0 * s
        p.setFont(make_font(pixel_size=max(9, int(9.8 * s)), weight=QFont.Weight.Medium))
        for lx_off, txt, col in (
            (2.0, "● ACEL", "#22c55e"),
            (54.0 * s, "● FREIO", "#f43f5e"),
            (108.0 * s, "● EMBR", "#38bdf8"),
        ):
            p.setPen(QColor(col))
            p.drawText(QRectF(rect.left() + lx_off, leg_y, 56 * s, 12 * s), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, txt)

        if self._abs_active:
            abs_pill = QRectF(rect.right() - 40 * s, leg_y - 1, 40 * s, 13 * s)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#f59e0b"))
            p.drawRoundedRect(abs_pill, 4.0, 4.0)
            p.setPen(QColor("#0a0a0c"))
            p.setFont(make_font(pixel_size=max(9, int(9.5 * s)), weight=QFont.Weight.Bold))
            p.drawText(abs_pill, Qt.AlignmentFlag.AlignCenter, "ABS")

        p.setPen(QPen(QColor(255, 255, 255, 18), 1.0, Qt.PenStyle.DashLine))
        for frac in (0.25, 0.50, 0.75):
            gy = rect.top() + frac * rect.height()
            p.drawLine(QPointF(rect.left() + 2, gy), QPointF(rect.right() - 2, gy))

        if len(self._samples) < 2:
            return

        n = len(self._samples)
        step = rect.width() / max(1, (self._samples.maxlen or 180) - 1)
        x_start = rect.right() - (n - 1) * step

        def _make_curve(selector) -> tuple[QPainterPath, QPainterPath]:
            line, area = QPainterPath(), QPainterPath()
            for i, smp in enumerate(self._samples):
                val = max(0.0, min(1.0, selector(smp)))
                px = x_start + i * step
                py = rect.bottom() - val * rect.height()
                if i == 0:
                    line.moveTo(px, py)
                    area.moveTo(px, rect.bottom())
                    area.lineTo(px, py)
                else:
                    line.lineTo(px, py)
                    area.lineTo(px, py)
            area.lineTo(x_start + (n - 1) * step, rect.bottom())
            area.lineTo(x_start, rect.bottom())
            area.closeSubpath()
            return line, area

        st_line, _ = _make_curve(lambda smp: 0.5 + max(-0.48, min(0.48, smp[3] / 3.14)))
        p.setPen(QPen(QColor(148, 163, 184, 85), 1.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(st_line)

        th_line, th_area = _make_curve(lambda smp: smp[0])
        th_grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
        th_grad.setColorAt(0.0, QColor(34, 197, 94, 72))
        th_grad.setColorAt(1.0, QColor(34, 197, 94, 4))
        p.fillPath(th_area, th_grad)
        p.setPen(QPen(QColor("#22c55e"), 2.2))
        p.drawPath(th_line)

        _, br_area = _make_curve(lambda smp: smp[1])
        br_grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
        br_grad.setColorAt(0.0, QColor(244, 63, 94, 78))
        br_grad.setColorAt(1.0, QColor(244, 63, 94, 4))
        p.fillPath(br_area, br_grad)
        for i in range(1, n):
            x0 = x_start + (i - 1) * step
            y0 = rect.bottom() - self._samples[i - 1][1] * rect.height()
            x1 = x_start + i * step
            y1 = rect.bottom() - self._samples[i][1] * rect.height()
            p.setPen(QPen(QColor("#facc15") if self._samples[i][4] else QColor("#f43f5e"), 2.3))
            p.drawLine(QPointF(x0, y0), QPointF(x1, y1))

        cl_line, _ = _make_curve(lambda smp: smp[2])
        p.setPen(QPen(QColor("#38bdf8"), 1.8))
        p.drawPath(cl_line)

    def _draw_pedal_bars(self, p: QPainter, x: float, width: float, pad: float, h: float, s: float) -> None:
        gap_b = 7.0 * s
        bw = max(9.0, (width - 2 * gap_b) / 3.0)
        b_top = pad + 12.0 * s
        b_bot = h - pad - 12.0 * s
        b_h = max(24.0, b_bot - b_top)

        specs = (
            ("C", self._clutch, QColor("#38bdf8"), QColor("#0c2438")),
            ("B", self._brake, QColor("#facc15" if self._abs_active else "#f43f5e"), QColor("#36131c")),
            ("T", self._throttle, QColor("#22c55e"), QColor("#0e2b1d")),
        )
        for idx, (tag, val, col, trough) in enumerate(specs):
            bx = x + idx * (bw + gap_b)
            pct = int(round(max(0.0, min(1.0, val)) * 100))
            rad = bw * 0.45

            p.setPen(QColor("#f1f5f9") if pct > 0 else QColor("#64748b"))
            p.setFont(make_font(pixel_size=max(10, int(10.5 * s)), weight=QFont.Weight.Medium))
            p.drawText(QRectF(bx - 5, pad - 3, bw + 10, 14 * s), Qt.AlignmentFlag.AlignCenter, f"{pct}")

            p.setPen(QPen(QColor(255, 255, 255, 22), 0.9))
            p.setBrush(trough)
            p.drawRoundedRect(QRectF(bx, b_top, bw, b_h), rad, rad)

            if pct > 0:
                fh = max(bw * 0.7, b_h * (pct / 100.0))
                fill_r = QRectF(bx + 0.8, b_top + b_h - fh, bw - 1.6, fh)
                fg_g = QLinearGradient(fill_r.topLeft(), fill_r.bottomLeft())
                fg_g.setColorAt(0.0, col.lighter(118))
                fg_g.setColorAt(1.0, col.darker(115))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(fg_g)
                p.drawRoundedRect(fill_r, rad, rad)

            p.setPen(QColor("#94a3b8"))
            p.setFont(make_font(pixel_size=max(9, int(10.0 * s)), weight=QFont.Weight.Medium))
            p.drawText(QRectF(bx - 3, b_bot + 1, bw + 6, 13 * s), Qt.AlignmentFlag.AlignCenter, tag)

    def _draw_rpm_gear(self, p: QPainter, x: float, width: float, h: float, s: float) -> None:
        rcx, rcy = x + width * 0.5, h * 0.52
        rr = min(width * 0.46, h * 0.42)
        arc_rect = QRectF(rcx - rr, rcy - rr, rr * 2, rr * 2)
        arc_w = max(4.5, 5.8 * s)

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 22), arc_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(arc_rect, 210 * 16, -240 * 16)

        rpm_ratio = max(0.0, min(1.0, self._rpm / max(1000.0, self._rpm_redline)))
        rpm_col = QColor("#ef4444") if rpm_ratio >= 0.92 else (QColor("#f59e0b") if rpm_ratio >= 0.80 else QColor("#38bdf8"))
        if rpm_ratio > 0.02:
            p.setPen(QPen(rpm_col, arc_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(arc_rect, 210 * 16, -int(round(240.0 * rpm_ratio * 16)))

        gear_txt = str(self._gear) if self._gear > 0 else ("R" if self._gear == -1 else "N")
        p.setPen(QColor("#ffffff") if rpm_ratio < 0.94 else QColor("#ff6b6b"))
        p.setFont(make_font(pixel_size=max(22, int(30 * s)), weight=QFont.Weight.Bold))
        p.drawText(QRectF(rcx - rr, rcy - rr * 0.72, rr * 2, rr * 0.95), Qt.AlignmentFlag.AlignCenter, gear_txt)

        p.setPen(QColor("#e2e8f0"))
        p.setFont(make_font(pixel_size=max(12, int(14 * s)), weight=QFont.Weight.Medium))
        p.drawText(QRectF(rcx - rr, rcy + rr * 0.16, rr * 2, rr * 0.50), Qt.AlignmentFlag.AlignCenter, f"{int(round(self._speed_kph))}")

        p.setPen(QColor("#64748b"))
        p.setFont(make_font(pixel_size=max(8, int(9.5 * s)), weight=QFont.Weight.Medium))
        p.drawText(QRectF(rcx - rr, rcy + rr * 0.56, rr * 2, rr * 0.36), Qt.AlignmentFlag.AlignCenter, "KM/H")

    def _draw_steering(self, p: QPainter, x: float, width: float, h: float, s: float) -> None:
        scx, scy = x + width * 0.5, h * 0.46
        sr = min(width * 0.43, h * 0.35)
        steer_deg = -math.degrees(self._steer_rad)
        st_rect = QRectF(scx - sr, scy - sr, sr * 2, sr * 2)

        p.setPen(QPen(QColor(255, 255, 255, 24), max(3.5, 4.2 * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(QColor(15, 21, 31, 210))
        p.drawEllipse(st_rect)

        clamped_deg = max(-160.0, min(160.0, steer_deg))
        if abs(clamped_deg) > 1.5:
            p.setPen(QPen(QColor("#38bdf8"), max(3.5, 4.2 * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(st_rect, 90 * 16, -int(round(clamped_deg * 16)))

        p.save()
        p.translate(scx, scy)
        p.rotate(steer_deg)
        p.setPen(QPen(QColor("#cbd5e1"), max(2.2, 2.6 * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(-sr * 0.72, 0), QPointF(sr * 0.72, 0))
        p.drawLine(QPointF(0, 0), QPointF(0, sr * 0.68))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#38bdf8"))
        p.drawEllipse(QPointF(0, 0), sr * 0.20, sr * 0.20)
        p.setBrush(QColor("#f59e0b"))
        p.drawRoundedRect(QRectF(-2.6 * s, -sr - 2.2 * s, 5.2 * s, 6.2 * s), 2.0, 2.0)
        p.restore()

        p.setPen(QColor("#94a3b8"))
        p.setFont(make_font(pixel_size=max(10, int(11.0 * s)), weight=QFont.Weight.Medium))
        p.drawText(QRectF(x, scy + sr + 3 * s, width, 16 * s), Qt.AlignmentFlag.AlignCenter, f"{steer_deg:+.0f}°")


Bo2InputsWidget = InputsTelemetryWidget
