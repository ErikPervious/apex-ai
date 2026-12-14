from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF

from src.telemetry.irating_calc import format_irating_k
from src.ui.desktop.assets import get_car_logo_pixmap, make_font

LICENSE_PALETTE: dict[str, tuple[str, str, str]] = {
    "P": ("#1b1c20", "#b8bcc6", "#ffffff"),
    "A": ("#0a3c8c", "#2d84ff", "#93c8ff"),
    "B": ("#175c1f", "#38c242", "#9ff5a1"),
    "C": ("#665008", "#e0b516", "#ffe36e"),
    "D": ("#7d340a", "#eb6d1e", "#ffb885"),
    "R": ("#6e1111", "#e03131", "#ff9e9e"),
}

TIRE_COLORS: dict[str, tuple[str, str]] = {
    "S": ("#ef4444", "S"),
    "M": ("#facc15", "M"),
    "H": ("#f3f4f6", "H"),
    "W": ("#38bdf8", "W"),
    "D": ("#ef4444", "S"),
}


def draw_country_flag(p: QPainter, rect: QRectF, iso_code: str) -> None:
    cc = (iso_code or "IR").upper()
    p.save()
    clip = QPainterPath()
    clip.addRoundedRect(rect, 1.5, 1.5)
    p.setClipPath(clip)

    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()

    if cc == "BR":
        p.fillRect(rect, QColor("#009c3b"))
        diamond = QPolygonF([
            QPointF(x + w * 0.5, y + h * 0.12),
            QPointF(x + w * 0.88, y + h * 0.5),
            QPointF(x + w * 0.5, y + h * 0.88),
            QPointF(x + w * 0.12, y + h * 0.5),
        ])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffdf00"))
        p.drawPolygon(diamond)
        r = h * 0.25
        p.setBrush(QColor("#002776"))
        p.drawEllipse(QPointF(x + w * 0.5, y + h * 0.5), r, r)
        p.setPen(QPen(QColor("#ffffff"), max(1.0, h * 0.08)))
        p.drawLine(QPointF(x + w * 0.5 - r * 0.85, y + h * 0.48), QPointF(x + w * 0.5 + r * 0.85, y + h * 0.54))
    elif cc == "US":
        stripes = 7
        sh = h / stripes
        for i in range(stripes):
            p.fillRect(QRectF(x, y + i * sh, w, sh + 0.5), QColor("#b22234" if i % 2 == 0 else "#ffffff"))
        cw, ch = w * 0.44, h * 0.56
        p.fillRect(QRectF(x, y, cw, ch), QColor("#0a3161"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffffff"))
        for r_i in range(3):
            for c_i in range(4):
                p.drawEllipse(QPointF(x + cw * (0.16 + c_i * 0.23), y + ch * (0.22 + r_i * 0.28)), 0.7, 0.7)
    elif cc == "DE":
        p.fillRect(QRectF(x, y, w, h / 3), QColor("#111111"))
        p.fillRect(QRectF(x, y + h / 3, w, h / 3), QColor("#dd0000"))
        p.fillRect(QRectF(x, y + 2 * h / 3, w, h / 3 + 0.5), QColor("#ffce00"))
    elif cc == "ES":
        p.fillRect(QRectF(x, y, w, h * 0.25), QColor("#aa151b"))
        p.fillRect(QRectF(x, y + h * 0.25, w, h * 0.5), QColor("#f1bf00"))
        p.fillRect(QRectF(x, y + h * 0.75, w, h * 0.25 + 0.5), QColor("#aa151b"))
        p.fillRect(QRectF(x + w * 0.24, y + h * 0.38, w * 0.12, h * 0.24), QColor("#aa151b"))
    elif cc == "CA":
        p.fillRect(rect, QColor("#ffffff"))
        p.fillRect(QRectF(x, y, w * 0.27, h), QColor("#d80621"))
        p.fillRect(QRectF(x + w * 0.73, y, w * 0.27 + 0.5, h), QColor("#d80621"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#d80621"))
        leaf = QPolygonF([
            QPointF(x + w * 0.50, y + h * 0.16),
            QPointF(x + w * 0.57, y + h * 0.42),
            QPointF(x + w * 0.67, y + h * 0.42),
            QPointF(x + w * 0.59, y + h * 0.58),
            QPointF(x + w * 0.63, y + h * 0.72),
            QPointF(x + w * 0.52, y + h * 0.68),
            QPointF(x + w * 0.52, y + h * 0.85),
            QPointF(x + w * 0.48, y + h * 0.85),
            QPointF(x + w * 0.48, y + h * 0.68),
            QPointF(x + w * 0.37, y + h * 0.72),
            QPointF(x + w * 0.41, y + h * 0.58),
            QPointF(x + w * 0.33, y + h * 0.42),
            QPointF(x + w * 0.43, y + h * 0.42),
        ])
        p.drawPolygon(leaf)
    elif cc == "GB":
        p.fillRect(rect, QColor("#012169"))
        p.setPen(QPen(QColor("#ffffff"), max(2.2, h * 0.22)))
        p.drawLine(QPointF(x, y), QPointF(x + w, y + h))
        p.drawLine(QPointF(x + w, y), QPointF(x, y + h))
        p.setPen(QPen(QColor("#c8102e"), max(1.0, h * 0.1)))
        p.drawLine(QPointF(x, y), QPointF(x + w, y + h))
        p.drawLine(QPointF(x + w, y), QPointF(x, y + h))
        p.fillRect(QRectF(x, y + h * 0.36, w, h * 0.28), QColor("#ffffff"))
        p.fillRect(QRectF(x + w * 0.40, y, w * 0.20, h), QColor("#ffffff"))
        p.fillRect(QRectF(x, y + h * 0.42, w, h * 0.16), QColor("#c8102e"))
        p.fillRect(QRectF(x + w * 0.44, y, w * 0.12, h), QColor("#c8102e"))
    elif cc == "FR":
        p.fillRect(QRectF(x, y, w / 3, h), QColor("#002395"))
        p.fillRect(QRectF(x + w / 3, y, w / 3, h), QColor("#ffffff"))
        p.fillRect(QRectF(x + 2 * w / 3, y, w / 3 + 0.5, h), QColor("#ed2939"))
    elif cc == "IT":
        p.fillRect(QRectF(x, y, w / 3, h), QColor("#009246"))
        p.fillRect(QRectF(x + w / 3, y, w / 3, h), QColor("#ffffff"))
        p.fillRect(QRectF(x + 2 * w / 3, y, w / 3 + 0.5, h), QColor("#ce2b37"))
    elif cc == "JP":
        p.fillRect(rect, QColor("#ffffff"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#bc002d"))
        p.drawEllipse(QPointF(x + w * 0.5, y + h * 0.5), h * 0.28, h * 0.28)
    elif cc == "NL":
        p.fillRect(QRectF(x, y, w, h / 3), QColor("#ae1c28"))
        p.fillRect(QRectF(x, y + h / 3, w, h / 3), QColor("#ffffff"))
        p.fillRect(QRectF(x, y + 2 * h / 3, w, h / 3 + 0.5), QColor("#21468b"))
    elif cc == "BE":
        p.fillRect(QRectF(x, y, w / 3, h), QColor("#111111"))
        p.fillRect(QRectF(x + w / 3, y, w / 3, h), QColor("#fae042"))
        p.fillRect(QRectF(x + 2 * w / 3, y, w / 3 + 0.5, h), QColor("#ed2939"))
    elif cc == "PT":
        p.fillRect(QRectF(x, y, w * 0.4, h), QColor("#006600"))
        p.fillRect(QRectF(x + w * 0.4, y, w * 0.6 + 0.5, h), QColor("#ff0000"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffcc00"))
        p.drawEllipse(QPointF(x + w * 0.4, y + h * 0.5), h * 0.2, h * 0.2)
    elif cc == "AR":
        p.fillRect(QRectF(x, y, w, h / 3), QColor("#74acdf"))
        p.fillRect(QRectF(x, y + h / 3, w, h / 3), QColor("#ffffff"))
        p.fillRect(QRectF(x, y + 2 * h / 3, w, h / 3 + 0.5), QColor("#74acdf"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#f6b40e"))
        p.drawEllipse(QPointF(x + w * 0.5, y + h * 0.5), h * 0.14, h * 0.14)
    elif cc == "MX":
        p.fillRect(QRectF(x, y, w / 3, h), QColor("#006847"))
        p.fillRect(QRectF(x + w / 3, y, w / 3, h), QColor("#ffffff"))
        p.fillRect(QRectF(x + 2 * w / 3, y, w / 3 + 0.5, h), QColor("#ce1126"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#8c5828"))
        p.drawEllipse(QPointF(x + w * 0.5, y + h * 0.5), h * 0.13, h * 0.13)
    elif cc == "CH":
        p.fillRect(rect, QColor("#d52b1e"))
        p.fillRect(QRectF(x + w * 0.42, y + h * 0.20, w * 0.16, h * 0.60), QColor("#ffffff"))
        p.fillRect(QRectF(x + w * 0.28, y + h * 0.39, w * 0.44, h * 0.22), QColor("#ffffff"))
    elif cc == "AT":
        p.fillRect(QRectF(x, y, w, h / 3), QColor("#ed2939"))
        p.fillRect(QRectF(x, y + h / 3, w, h / 3), QColor("#ffffff"))
        p.fillRect(QRectF(x, y + 2 * h / 3, w, h / 3 + 0.5), QColor("#ed2939"))
    elif cc == "PL":
        p.fillRect(QRectF(x, y, w, h * 0.5), QColor("#ffffff"))
        p.fillRect(QRectF(x, y + h * 0.5, w, h * 0.5 + 0.5), QColor("#dc143c"))
    elif cc == "IE":
        p.fillRect(QRectF(x, y, w / 3, h), QColor("#169b62"))
        p.fillRect(QRectF(x + w / 3, y, w / 3, h), QColor("#ffffff"))
        p.fillRect(QRectF(x + 2 * w / 3, y, w / 3 + 0.5, h), QColor("#ff883e"))
    elif cc == "SE":
        p.fillRect(rect, QColor("#006aa7"))
        p.fillRect(QRectF(x, y + h * 0.40, w, h * 0.20), QColor("#fecc00"))
        p.fillRect(QRectF(x + w * 0.28, y, w * 0.14, h), QColor("#fecc00"))
    elif cc == "FI":
        p.fillRect(rect, QColor("#ffffff"))
        p.fillRect(QRectF(x, y + h * 0.38, w, h * 0.24), QColor("#003580"))
        p.fillRect(QRectF(x + w * 0.26, y, w * 0.16, h), QColor("#003580"))
    elif cc == "DK":
        p.fillRect(rect, QColor("#c60c30"))
        p.fillRect(QRectF(x, y + h * 0.42, w, h * 0.16), QColor("#ffffff"))
        p.fillRect(QRectF(x + w * 0.28, y, w * 0.12, h), QColor("#ffffff"))
    elif cc == "NO":
        p.fillRect(rect, QColor("#ba0c2f"))
        p.fillRect(QRectF(x, y + h * 0.36, w, h * 0.28), QColor("#ffffff"))
        p.fillRect(QRectF(x + w * 0.26, y, w * 0.18, h), QColor("#ffffff"))
        p.fillRect(QRectF(x, y + h * 0.43, w, h * 0.14), QColor("#00205b"))
        p.fillRect(QRectF(x + w * 0.31, y, w * 0.08, h), QColor("#00205b"))
    elif cc in ("AU", "NZ"):
        p.fillRect(rect, QColor("#00008b"))
        p.fillRect(QRectF(x, y, w * 0.46, h * 0.5), QColor("#012169"))
        p.fillRect(QRectF(x, y + h * 0.20, w * 0.46, h * 0.10), QColor("#c8102e"))
        p.fillRect(QRectF(x + w * 0.20, y, w * 0.08, h * 0.5), QColor("#c8102e"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffffff" if cc == "AU" else "#ef4444"))
        for sx, sy in ((0.72, 0.25), (0.82, 0.46), (0.68, 0.55), (0.76, 0.78)):
            p.drawEllipse(QPointF(x + w * sx, y + h * sy), 1.1, 1.1)
    elif cc in ("CO", "VE", "EC"):
        p.fillRect(QRectF(x, y, w, h * 0.48), QColor("#fcd116"))
        p.fillRect(QRectF(x, y + h * 0.48, w, h * 0.26), QColor("#003893"))
        p.fillRect(QRectF(x, y + h * 0.74, w, h * 0.26 + 0.5), QColor("#ce1126"))
    elif cc == "CL":
        p.fillRect(QRectF(x, y, w, h * 0.5), QColor("#ffffff"))
        p.fillRect(QRectF(x, y + h * 0.5, w, h * 0.5 + 0.5), QColor("#d52b1e"))
        p.fillRect(QRectF(x, y, w * 0.34, h * 0.5), QColor("#0039a6"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QPointF(x + w * 0.17, y + h * 0.25), 1.4, 1.4)
    elif cc == "KR":
        p.fillRect(rect, QColor("#ffffff"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#cd2e3a"))
        p.drawPie(QRectF(x + w * 0.32, y + h * 0.22, w * 0.36, h * 0.56), 0, 180 * 16)
        p.setBrush(QColor("#0047a0"))
        p.drawPie(QRectF(x + w * 0.32, y + h * 0.22, w * 0.36, h * 0.56), 180 * 16, 180 * 16)
    else:
        p.fillRect(QRectF(x, y, w * 0.5, h), QColor("#d92626"))
        p.fillRect(QRectF(x + w * 0.5, y, w * 0.5 + 0.5, h), QColor("#1d4ed8"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QPointF(x + w * 0.5, y + h * 0.34), h * 0.18, h * 0.18)
        body = QPolygonF([
            QPointF(x + w * 0.28, y + h * 0.30),
            QPointF(x + w * 0.50, y + h * 0.56),
            QPointF(x + w * 0.72, y + h * 0.30),
            QPointF(x + w * 0.62, y + h * 0.90),
            QPointF(x + w * 0.38, y + h * 0.90),
        ])
        p.drawPolygon(body)

    p.setClipping(False)
    p.setPen(QPen(QColor(0, 0, 0, 130), 0.7))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(rect, 1.5, 1.5)
    p.restore()


def draw_car_logo(p: QPainter, rect: QRectF, car_name: str, car_class_name: str) -> None:
    pix = get_car_logo_pixmap(car_name, car_class_name)
    if pix is None or pix.isNull():
        return
    p.save()
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    pw, ph = float(pix.width()), float(pix.height())
    if pw > 0 and ph > 0:
        scale = min(rect.width() / pw, rect.height() / ph)
        dw, dh = pw * scale, ph * scale
        dx = rect.x() + (rect.width() - dw) * 0.5
        dy = rect.y() + (rect.height() - dh) * 0.5
        p.drawPixmap(QRectF(dx, dy, dw, dh), pix, QRectF(0, 0, pw, ph))
    p.restore()


def draw_license_irating_pill(
    p: QPainter,
    rect: QRectF,
    license_letter: str,
    license_str: str,
    irating: int | None,
    irating_delta: int | None,
    pixel_size: int,
) -> None:
    bg_hex, brd_hex, txt_hex = LICENSE_PALETTE.get(license_letter.upper(), LICENSE_PALETTE["R"])
    p.save()
    p.setBrush(QColor(bg_hex))
    p.setPen(QPen(QColor(brd_hex), 1.25))
    p.drawRoundedRect(rect, 4.5, 4.5)

    ir_txt = format_irating_k(irating)
    delta_txt = f" {'+' if irating_delta >= 0 else ''}{irating_delta}" if irating_delta is not None else ""
    p.setPen(QColor(txt_hex))
    p.setFont(make_font(pixel_size=pixel_size, weight=QFont.Weight.Medium))
    p.drawText(rect.adjusted(2, 0, -2, 0), Qt.AlignmentFlag.AlignCenter, f"{license_str}  {ir_txt}{delta_txt}")
    p.restore()


def draw_tire_badge(p: QPainter, cx: float, cy: float, radius: float, compound: str) -> None:
    ring_hex, letter = TIRE_COLORS.get(compound.upper(), ("#ef4444", "S"))
    p.save()
    p.setBrush(QColor("#111317"))
    p.setPen(QPen(QColor(ring_hex), max(1.5, radius * 0.22)))
    p.drawEllipse(QPointF(cx, cy), radius, radius)
    p.setPen(QColor(ring_hex))
    p.setFont(make_font(pixel_size=max(9, int(radius * 1.35)), weight=QFont.Weight.Bold))
    p.drawText(QRectF(cx - radius, cy - radius, radius * 2, radius * 2), Qt.AlignmentFlag.AlignCenter, letter)
    p.restore()


def draw_meatball_flag(p: QPainter, rect: QRectF) -> None:
    p.save()
    p.setBrush(QColor("#0a0a0c"))
    p.setPen(QPen(QColor("#e5e7eb"), 1.0))
    p.drawRoundedRect(rect, 1.5, 1.5)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#f97316"))
    r = min(rect.width(), rect.height()) * 0.28
    p.drawEllipse(rect.center(), r, r)
    p.restore()


def draw_helmet_icon(p: QPainter, cx: float, cy: float, size: float, color: QColor) -> None:
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    r = size * 0.5
    p.drawEllipse(QPointF(cx, cy), r, r * 0.92)
    p.setBrush(QColor("#09090b"))
    p.drawRect(QRectF(cx + r * 0.05, cy - r * 0.28, r * 0.9, r * 0.42))
    p.restore()
