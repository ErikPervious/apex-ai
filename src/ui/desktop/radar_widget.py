from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from src.telemetry.state import RaceState


@dataclass(frozen=True, slots=True)
class RadarCarBlip:
    """Representacao visual de um carro proximo ao redor do piloto."""

    side: Literal["left", "right", "center"]
    lane_idx: int  # 1 = mais proximo, 2 = segundo carro ao lado
    gap_sec: float  # positivo = a frente, negativo = atras, 0 = lado a lado
    severity: Literal["far", "near", "danger"]  # branco | ambar | vermelho


def compute_radar_blips(state: RaceState) -> tuple[list[RadarCarBlip], bool, bool, bool, bool]:
    """Calcula carros proximos e cones laterais a partir de CarLeftRight e Relative (SDK oficial).

    Retorna: (blips, warn_left, warn_right, danger_left, danger_right).
    """
    lr = int(state.car_left_right or 0)
    warn_left = lr in (2, 4, 5)
    warn_right = lr in (3, 4, 6)
    danger_left = lr in (4, 5)
    danger_right = lr in (4, 6)

    blips: list[RadarCarBlip] = []

    # 1) Carros lado a lado confirmados pelo spotter oficial da SDK (prioridade maxima!)
    if lr == 2:
        blips.append(RadarCarBlip(side="left", lane_idx=1, gap_sec=0.0, severity="danger"))
    elif lr == 3:
        blips.append(RadarCarBlip(side="right", lane_idx=1, gap_sec=0.0, severity="danger"))
    elif lr == 4:
        blips.append(RadarCarBlip(side="left", lane_idx=1, gap_sec=0.0, severity="danger"))
        blips.append(RadarCarBlip(side="right", lane_idx=1, gap_sec=0.0, severity="danger"))
    elif lr == 5:
        blips.append(RadarCarBlip(side="left", lane_idx=1, gap_sec=0.0, severity="danger"))
        blips.append(RadarCarBlip(side="left", lane_idx=2, gap_sec=-0.06, severity="danger"))
    elif lr == 6:
        blips.append(RadarCarBlip(side="right", lane_idx=1, gap_sec=0.0, severity="danger"))
        blips.append(RadarCarBlip(side="right", lane_idx=2, gap_sec=-0.06, severity="danger"))

    # 2) Carros se aproximando pela frente ou traseira dentro de +-1.2s (via Relative)
    # A SDK nao fornece offset lateral X dos outros carros fora do CarLeftRight;
    # quando nao ha spotter lateral ativo, distribuimos discretamente a frente/atras.
    nearby = [
        r
        for r in state.relative
        if not r.is_player
        and not r.on_pit_road
        and not r.is_towing
        and r.gap_to_player_sec is not None
        and abs(r.gap_to_player_sec) <= 1.2
    ]
    nearby.sort(key=lambda r: abs(r.gap_to_player_sec or 0.0))

    # Se CarLeftRight ja colocou carros lado a lado, evitamos duplicar o carro mais proximo
    # mesmo em curvas lentas (onde |gap_to_player_sec| pode chegar a ~0.35s).
    skip_overlap = 0
    if lr in (2, 3):
        skip_overlap = 1
    elif lr in (4, 5, 6):
        skip_overlap = 2

    occupied_left = warn_left
    occupied_right = warn_right

    for idx, rival in enumerate(nearby[:4]):
        gap = float(rival.gap_to_player_sec or 0.0)
        agap = abs(gap)
        if skip_overlap > 0 and agap < 0.35:
            skip_overlap -= 1
            continue
        if agap < 0.20:
            sev: Literal["far", "near", "danger"] = "danger"
        elif agap <= 0.50:
            sev = "near"
        else:
            sev = "far"

        if agap < 0.22 or agap >= 0.45:
            side: Literal["left", "right", "center"] = "center"
        else:
            # Escolhe lado livre se CarLeftRight ja ocupou uma lateral (nao acende cone falso!).
            if occupied_left and not occupied_right:
                side = "right"
            elif occupied_right and not occupied_left:
                side = "left"
            else:
                side = "left" if idx % 2 == 0 else "right"

        blips.append(RadarCarBlip(side=side, lane_idx=1, gap_sec=gap, severity=sev))

    return blips, warn_left, warn_right, danger_left, danger_right


class ForzaRadarWidget(QWidget):
    """Radar de proximidade transparente estilo Forza Motorsport para o centro do Monitor 1."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(180, 180)
        self._state: RaceState | None = None
        self._preview_mode = False
        self._opacity = 0.80
        self._last_sig: tuple | None = None

    def set_preview_mode(self, enabled: bool) -> None:
        if self._preview_mode != enabled:
            self._preview_mode = bool(enabled)
            self._last_sig = None
            self.update()

    def set_radar_opacity(self, opacity: float) -> None:
        clamped = max(0.25, min(1.0, float(opacity)))
        if abs(self._opacity - clamped) >= 0.01:
            self._opacity = clamped
            self.update()

    def set_state(self, state: RaceState) -> None:
        self._state = state
        if self._preview_mode:
            return
        if not state.connected or not state.is_on_track:
            sig: tuple = ("hidden",)
        else:
            blips, wl, wr, dl, dr = compute_radar_blips(state)
            sig = (
                tuple((b.side, b.lane_idx, round(b.gap_sec, 2), b.severity) for b in blips),
                wl,
                wr,
                dl,
                dr,
            )
        if sig != self._last_sig:
            self._last_sig = sig
            self.update()

    def has_active_traffic(self) -> bool:
        if self._preview_mode:
            return True
        st = self._state
        if st is None or not st.connected or not st.is_on_track:
            return False
        blips, wl, wr, _, _ = compute_radar_blips(st)
        return bool(blips or wl or wr)

    @staticmethod
    def _draw_car_icon(
        p: QPainter,
        cx: float,
        cy: float,
        cw: float,
        ch: float,
        body_color: QColor,
        border_color: QColor,
        *,
        is_player: bool = False,
    ) -> None:
        rect = QRectF(cx - cw / 2.0, cy - ch / 2.0, cw, ch)
        radius = cw * 0.28

        # Sombra externa suave para leitura em pistas claras (ex.: concreto/sol) e escuras
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 110))
        p.drawRoundedRect(rect.translated(0.0, 1.8), radius, radius)

        # Corpo principal
        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        grad.setColorAt(0.0, body_color.lighter(118))
        grad.setColorAt(1.0, body_color.darker(115))
        p.setBrush(grad)
        p.setPen(QPen(border_color, 2.2 if is_player else 1.9))
        p.drawRoundedRect(rect, radius, radius)

        # Detalhe de para-brisa / teto discreto para dar sensacao real de carro top-down
        ws_rect = QRectF(
            cx - cw * 0.32,
            cy - ch * 0.26,
            cw * 0.64,
            ch * 0.22,
        )
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(12, 22, 36, 130) if not is_player else QColor(224, 242, 254, 145))
        p.drawRoundedRect(ws_rect, cw * 0.10, cw * 0.10)

        # Lanternas traseiras / farois frontais sutis
        if is_player:
            p.setBrush(QColor(186, 230, 253, 210))
            p.drawRoundedRect(QRectF(cx - cw * 0.34, rect.top() + 2.0, cw * 0.20, 3.0), 1.2, 1.2)
            p.drawRoundedRect(QRectF(cx + cw * 0.14, rect.top() + 2.0, cw * 0.20, 3.0), 1.2, 1.2)

    @staticmethod
    def _draw_side_diamond_cone(
        p: QPainter,
        cx: float,
        cy: float,
        inner_offset: float,
        outer_reach: float,
        half_height: float,
        side: Literal["left", "right"],
        danger: bool,
    ) -> None:
        """Desenha o cone/diamante lateral translucido inspirado no radar do Forza Motorsport."""
        sign = -1.0 if side == "left" else 1.0
        base_x = cx + sign * inner_offset
        mid_x = base_x + sign * (outer_reach * 0.56)
        tip_x = base_x + sign * outer_reach

        poly = QPolygonF(
            [
                QPointF(base_x, cy - half_height * 0.28),
                QPointF(mid_x, cy - half_height),
                QPointF(tip_x, cy),
                QPointF(mid_x, cy + half_height),
                QPointF(base_x, cy + half_height * 0.28),
            ]
        )

        path = QPainterPath()
        path.addPolygon(poly)
        path.closeSubpath()

        grad = QLinearGradient(QPointF(base_x, cy), QPointF(tip_x, cy))
        if danger:
            grad.setColorAt(0.0, QColor(239, 68, 68, 175))
            grad.setColorAt(0.55, QColor(244, 63, 94, 118))
            grad.setColorAt(1.0, QColor(239, 68, 68, 18))
        else:
            grad.setColorAt(0.0, QColor(245, 158, 11, 155))
            grad.setColorAt(0.55, QColor(239, 68, 68, 86))
            grad.setColorAt(1.0, QColor(245, 158, 11, 14))

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawPath(path)

    def paintEvent(self, _event) -> None:
        if self._preview_mode:
            blips = [
                RadarCarBlip(side="left", lane_idx=1, gap_sec=0.06, severity="danger"),
                RadarCarBlip(side="right", lane_idx=1, gap_sec=0.14, severity="near"),
            ]
            wl, wr, dl, dr = True, True, True, False
        else:
            st = self._state
            if st is None or not st.connected or not st.is_on_track:
                return
            blips, wl, wr, dl, dr = compute_radar_blips(st)
            if not (blips or wl or wr):
                return

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setOpacity(self._opacity)

        w, h = float(self.width()), float(self.height())
        cx, cy = w / 2.0, h / 2.0
        scale = min(w, h) / 260.0

        car_w = 34.0 * scale
        car_h = 66.0 * scale
        cone_inner = car_w * 0.56
        cone_reach = 88.0 * scale
        cone_hh = 92.0 * scale

        # 1) Cones laterais estilo Forza Motorsport (atras dos carros)
        if wl:
            self._draw_side_diamond_cone(p, cx, cy, cone_inner, cone_reach, cone_hh, "left", danger=dl)
        if wr:
            self._draw_side_diamond_cone(p, cx, cy, cone_inner, cone_reach, cone_hh, "right", danger=dr)

        # 2) Anel sutil de distancia quando ha aproximacao longitudinal
        if any(b.side == "center" or abs(b.gap_sec) >= 0.25 for b in blips):
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(226, 232, 240, 48), 1.2, Qt.PenStyle.DashLine))
            ring_r = 96.0 * scale
            p.drawEllipse(QPointF(cx, cy), ring_r, ring_r)

        # 3) Carros proximos (branco -> ambar -> vermelho)
        max_y_travel = h * 0.34
        center_front_slots = 0
        center_rear_slots = 0
        for b in blips:
            # gap > 0 = a frente (sobe -> -y); gap < 0 = atras (desce -> +y)
            norm_y = max(-1.0, min(1.0, b.gap_sec / 1.2))
            by = cy - norm_y * max_y_travel
            if b.side == "left":
                bx = cx - (car_w * 1.18 + (b.lane_idx - 1) * car_w * 1.12)
            elif b.side == "right":
                bx = cx + (car_w * 1.18 + (b.lane_idx - 1) * car_w * 1.12)
            else:
                bx = cx
                if abs(by - cy) < car_h * 1.05:
                    if b.gap_sec >= 0:
                        by = cy - car_h * (1.12 + 0.35 * center_front_slots)
                        center_front_slots += 1
                    else:
                        by = cy + car_h * (1.12 + 0.35 * center_rear_slots)
                        center_rear_slots += 1

            if b.severity == "danger":
                body = QColor("#ef4444")
                brd = QColor("#450a0a")
            elif b.severity == "near":
                body = QColor("#f59e0b")
                brd = QColor("#451a03")
            else:
                body = QColor("#f8fafc")
                brd = QColor("#1e293b")

            self._draw_car_icon(p, bx, by, car_w * 0.96, car_h * 0.96, body, brd, is_player=False)

        # 4) Carro do piloto centralizado (azul eletrico/ciano estilo Forza)
        self._draw_car_icon(
            p,
            cx,
            cy,
            car_w,
            car_h,
            body_color=QColor("#0ea5e9"),
            border_color=QColor("#082f49"),
            is_player=True,
        )
