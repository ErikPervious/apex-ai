from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from src.telemetry.state import RaceState
from src.telemetry.track_map import build_interlagos_preset
from src.ui.desktop.assets import make_font

_PREVIEW_POINTS = build_interlagos_preset()


def _sample_track_point(points: list[tuple[float, float]], pct: float) -> tuple[float, float]:
    n = len(points)
    if n == 0:
        return (0.5, 0.5)
    idx_f = (pct % 1.0) * n
    i0 = int(idx_f) % n
    i1 = (i0 + 1) % n
    frac = idx_f - int(idx_f)
    x = points[i0][0] + frac * (points[i1][0] - points[i0][0])
    y = points[i0][1] + frac * (points[i1][1] - points[i0][1])
    return (x, y)


def _format_projection_gap(proj: dict[str, Any]) -> str:
    ga = proj.get("gap_ahead_sec")
    gb = proj.get("gap_behind_sec")
    status = str(proj.get("traffic_status", ""))
    if status == "TRÁFEGO":
        cand: list[tuple[float, str]] = []
        if ga is not None:
            cand.append((float(ga), f" +{float(ga):.1f}s"))
        if gb is not None:
            cand.append((float(gb), f" -{float(gb):.1f}s"))
        if cand:
            cand.sort(key=lambda x: x[0])
            return cand[0][1] if cand[0][0] < 50.0 else ""
        return ""
    if ga is not None and float(ga) < 50.0:
        return f" +{float(ga):.1f}s"
    return ""


class TrackMapWidget(QWidget):
    """Mapa vetorial da pista ao vivo com carros por classe e Pit Exit Ghost."""

    def __init__(self, *, compact: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._compact = compact
        self._state: RaceState | None = None
        self._points: list[tuple[float, float]] = []
        self._projection: dict[str, Any] | None = None
        self._preview_mode = False
        self._last_sig: tuple | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(200, 150)

    def set_preview_mode(self, enabled: bool) -> None:
        if self._preview_mode != bool(enabled):
            self._preview_mode = bool(enabled)
            self._last_sig = None
            self.update()

    def set_state(
        self,
        state: RaceState,
        track_points: list[tuple[float, float]] | None = None,
        projection: dict[str, Any] | None = None,
    ) -> None:
        self._state = state
        self._points = list(track_points) if track_points else []
        self._projection = projection if projection is not None else state.pit_exit_projection
        pts_sig = (
            (len(self._points), self._points[0], self._points[len(self._points) // 2])
            if self._points
            else None
        )
        sig = (
            state.connected,
            state.is_on_track,
            state.track_name,
            round(state.timing.lap_dist_pct, 3),
            pts_sig,
            tuple(
                (r.car_idx, round(r.lap_dist_pct, 3), r.on_pit_road)
                for r in state.relative[:20]
            ),
            (
                round(float(self._projection["exit_lap_dist_pct"]), 3),
                self._projection.get("projected_position"),
                self._projection.get("traffic_status"),
                self._projection.get("gap_ahead_sec"),
                self._projection.get("gap_behind_sec"),
            )
            if isinstance(self._projection, dict)
            else None,
            self._preview_mode,
        )
        if sig != self._last_sig:
            self._last_sig = sig
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w, h = float(self.width()), float(self.height())
        sc = max(0.75, min(1.5, min(w / 320.0, h / 250.0)))

        p.setPen(QPen(QColor("#243142"), 1.2))
        p.setBrush(QColor(14, 19, 27, 232))
        p.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), 8.0 * sc, 8.0 * sc)

        st = self._state
        live = bool(st is not None and st.connected)
        if not live and not self._preview_mode:
            p.setPen(QColor("#7d8fa4"))
            p.setFont(make_font(pixel_size=max(10, int(round(11.5 * sc))), weight=QFont.Weight.Medium))
            p.drawText(QRectF(12, 12, w - 24, h - 24), Qt.AlignmentFlag.AlignCenter, "Aguardando sessão para desenhar o mapa...")
            return

        if live and not self._points and not self._preview_mode:
            p.setPen(QColor("#94a3b8"))
            p.setFont(make_font(pixel_size=max(10, int(round(11.0 * sc))), weight=QFont.Weight.Medium))
            msg = f"{st.track_name}\n\nGravando traçado da pista\n(complete 1 volta limpa)..." if st else "Gravando traçado..."
            p.drawText(QRectF(16, 16, w - 32, h - 32), Qt.AlignmentFlag.AlignCenter, msg)
            return

        pts = self._points if self._points else _PREVIEW_POINTS

        pill_h = 26.0 * sc
        pad = 16.0 * sc
        map_size = max(60.0, min(w - pad * 2.0, h - pad * 1.5 - pill_h - 6.0 * sc))
        ox = (w - map_size) * 0.5
        oy = pad * 0.7 + ((h - pill_h - pad * 1.6) - map_size) * 0.5

        def _map(pt: tuple[float, float]) -> QPointF:
            return QPointF(ox + pt[0] * map_size, oy + pt[1] * map_size)

        poly = QPolygonF([_map(pt) for pt in pts])

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(15, 23, 42, 220), max(8.0, 10.5 * sc), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolygon(poly)
        p.setPen(QPen(QColor("#475569"), max(4.5, 6.2 * sc), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolygon(poly)
        p.setPen(QPen(QColor("#94a3b8"), max(1.4, 1.8 * sc), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolygon(poly)

        s0 = _map(pts[0])
        s1 = _map(pts[1 % len(pts)])
        dx, dy = s1.x() - s0.x(), s1.y() - s0.y()
        dlen = max(1e-6, (dx * dx + dy * dy) ** 0.5)
        nx, ny = -dy / dlen, dx / dlen
        tick = 7.5 * sc
        p.setPen(QPen(QColor("#f8fafc"), 2.6 * sc))
        p.drawLine(QPointF(s0.x() - nx * tick, s0.y() - ny * tick), QPointF(s0.x() + nx * tick, s0.y() + ny * tick))

        proj = self._projection
        if self._preview_mode and proj is None:
            proj = {
                "exit_lap_dist_pct": 0.29,
                "projected_position": 6,
                "gap_ahead_sec": 2.4,
                "gap_behind_sec": None,
                "traffic_status": "AR LIMPO",
                "pit_loss_sec": 24.0,
            }

        if isinstance(proj, dict) and proj.get("exit_lap_dist_pct") is not None:
            g_pt = _map(_sample_track_point(pts, float(proj["exit_lap_dist_pct"])))
            is_clean = str(proj.get("traffic_status", "")) == "AR LIMPO"
            g_col = QColor("#22c55e" if is_clean else "#f59e0b")
            gr = 8.5 * sc
            p.setBrush(QColor(g_col.red(), g_col.green(), g_col.blue(), 42))
            p.setPen(QPen(g_col, 1.8 * sc, Qt.PenStyle.DashLine))
            p.drawEllipse(g_pt, gr, gr)
            tag_rect = QRectF(g_pt.x() - 18.0 * sc, g_pt.y() - gr - 15.0 * sc, 36.0 * sc, 13.0 * sc)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(15, 23, 42, 225))
            p.drawRoundedRect(tag_rect, 3.0, 3.0)
            p.setPen(g_col)
            p.setFont(make_font(pixel_size=max(7, int(round(8.0 * sc))), weight=QFont.Weight.Bold))
            p.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, "BOX")

        rivals = st.relative if (live and st is not None) else []
        if self._preview_mode and not rivals:
            for pct, col_hex, in_pit in (
                (0.12, "#f59e0b", False),
                (0.24, "#38bdf8", False),
                (0.41, "#38bdf8", True),
                (0.68, "#22c55e", False),
                (0.84, "#a855f7", False),
            ):
                rp = _map(_sample_track_point(pts, pct))
                rc = QColor(col_hex)
                rc.setAlpha(105 if in_pit else 235)
                p.setBrush(rc)
                p.setPen(QPen(QColor("#0f172a"), 1.2))
                p.drawEllipse(rp, 4.6 * sc, 4.6 * sc)
        else:
            for r in rivals:
                if r.is_player or r.is_towing or r.lap_dist_pct < 0:
                    continue
                rp = _map(_sample_track_point(pts, r.lap_dist_pct))
                rc = QColor(r.car_class_color or "#f8fafc")
                if rc.lightness() < 80:
                    rc = QColor("#e2e8f0")
                rc.setAlpha(105 if r.on_pit_road else 235)
                p.setBrush(rc)
                p.setPen(QPen(QColor("#0f172a"), 1.2))
                p.drawEllipse(rp, 4.4 * sc, 4.4 * sc)

        p_pct = st.timing.lap_dist_pct if (live and st is not None) else 0.56
        pp = _map(_sample_track_point(pts, p_pct))
        p.setBrush(QColor(56, 189, 248, 70))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(pp, 10.0 * sc, 10.0 * sc)
        p.setBrush(QColor("#38bdf8"))
        p.setPen(QPen(QColor("#ffffff"), 2.0))
        p.drawEllipse(pp, 5.8 * sc, 5.8 * sc)

        pill_rect = QRectF(10.0 * sc, h - pill_h - 6.0 * sc, w - 20.0 * sc, pill_h)
        if isinstance(proj, dict):
            is_clean = str(proj.get("traffic_status", "")) == "AR LIMPO"
            pos = int(proj.get("projected_position") or 0)
            gap_txt = _format_projection_gap(proj)
            summary = f"BOX → P{pos}  ·  {proj.get('traffic_status', 'AR LIMPO')}{gap_txt}"
            p.setBrush(QColor(16, 40, 28, 232) if is_clean else QColor(56, 36, 12, 232))
            p.setPen(QPen(QColor("#22c55e" if is_clean else "#f59e0b"), 1.3))
            p.drawRoundedRect(pill_rect, 6.0 * sc, 6.0 * sc)
            p.setPen(QColor("#86efac" if is_clean else "#fde68a"))
        else:
            summary = (st.track_name if (live and st is not None) else "INTERLAGOS").upper()
            p.setBrush(QColor(22, 30, 42, 225))
            p.setPen(QPen(QColor("#334155"), 1.0))
            p.drawRoundedRect(pill_rect, 6.0 * sc, 6.0 * sc)
            p.setPen(QColor("#cbd5e1"))
        p.setFont(make_font(pixel_size=max(8, int(round(10.2 * sc))), weight=QFont.Weight.Bold))
        p.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, summary)
