from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from src.telemetry.irating_calc import format_irating_k
from src.telemetry.state import RaceState, RivalInfo, format_lap_time
from src.ui.desktop.assets import make_font
from src.ui.desktop.flags import (
    draw_car_logo,
    draw_country_flag,
    draw_helmet_icon,
    draw_license_irating_pill,
    draw_meatball_flag,
    draw_tire_badge,
)
from src.ui.desktop.inputs_widget import Bo2InputsWidget, InputsTelemetryWidget

__all__ = [
    "Bo2StandingsWidget",
    "Bo2RelativeWidget",
    "Bo2SpotterRejoinWidget",
    "Bo2InputsWidget",
    "InputsTelemetryWidget",
]


def _fmt_mmss(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return "--:--"
    tot = int(seconds)
    hh, rem = divmod(tot, 3600)
    mm, ss = divmod(rem, 60)
    return f"{hh}:{mm:02d}:{ss:02d}" if hh > 0 else f"{mm:02d}:{ss:02d}"


def _fmt_lap_short(seconds: float | None) -> str:
    if seconds is None or seconds <= 0:
        return "-:--.---"
    return format_lap_time(seconds)


class Bo2StandingsWidget(QWidget):
    """Multi-class leaderboard widget with flags, manufacturer logos, license pills and live ±iR."""

    def __init__(self, compact: bool = False, max_rows: int = 12, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._compact = compact
        self._max_rows = max_rows
        self._state: RaceState | None = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(320 if compact else 420, 175 if compact else 180)

    def set_state(self, state: RaceState) -> None:
        self._state = state
        self.update()

    def set_max_rows(self, max_rows: int) -> None:
        clamped = max(4, min(24, int(max_rows)))
        if clamped != self._max_rows:
            self._max_rows = clamped
            self.update()

    def _select_rows(self, standings: list[RivalInfo], max_rows: int) -> list[RivalInfo | None]:
        if len(standings) <= max_rows:
            return list(standings)
        top = standings[:3]
        player_idx = next((i for i, e in enumerate(standings) if e.is_player), 0)
        if player_idx < 3:
            return list(standings[:max_rows])
        rem_slots = max(1, max_rows - 3)
        start = max(3, player_idx - rem_slots // 2)
        end = start + rem_slots
        if end > len(standings):
            end = len(standings)
            start = max(3, end - rem_slots)
        result: list[RivalInfo | None] = list(top)
        if start > 3:
            result.append(None)
        result.extend(standings[start:end])
        return result

    def _build_multiclass_items(
        self,
        standings: list[RivalInfo],
        max_rows: int,
    ) -> list[RivalInfo | dict[str, object] | None]:
        class_order: list[int] = []
        by_class: dict[int, list[RivalInfo]] = {}
        for entry in standings:
            cid = entry.car_class_id
            if cid not in by_class:
                class_order.append(cid)
                by_class[cid] = []
            by_class[cid].append(entry)

        if len(class_order) <= 1:
            return list(self._select_rows(standings, max_rows))

        # Ordena classes pela melhor posicao geral e seleciona fatia equilibrada garantindo o piloto visivel
        class_order.sort(key=lambda cid: min(e.position or 999 for e in by_class[cid]))
        selected_ids: set[int] = set()
        player = next((e for e in standings if e.is_player), None)
        if player is not None:
            selected_ids.add(player.car_idx)

        # Garante o lider de cada classe
        for cid in class_order:
            if len(selected_ids) < max_rows:
                selected_ids.add(by_class[cid][0].car_idx)

        # Completa priorizando a classe do piloto, depois as demais em ordem
        if player is not None:
            p_cls = by_class.get(player.car_class_id, [])
            p_idx = next((i for i, e in enumerate(p_cls) if e.is_player), 0)
            for dist in range(1, len(p_cls)):
                for cand in (p_idx - dist, p_idx + dist):
                    if 0 <= cand < len(p_cls) and len(selected_ids) < max_rows:
                        selected_ids.add(p_cls[cand].car_idx)
        for cid in class_order:
            for e in by_class[cid]:
                if len(selected_ids) < max_rows:
                    selected_ids.add(e.car_idx)

        items: list[RivalInfo | dict[str, object] | None] = []
        for cid in class_order:
            cls_all = by_class[cid]
            cls_sel = [e for e in cls_all if e.car_idx in selected_ids]
            if not cls_sel:
                continue
            sample = cls_all[0]
            items.append(
                {
                    "kind": "class_header",
                    "name": sample.car_class_name or sample.car_screen_name or f"Class {cid}",
                    "color": sample.car_class_color or "#38bdf8",
                    "count": len(cls_all),
                }
            )
            items.extend(cls_sel)
        return items

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w, h = float(self.width()), float(self.height())
        state = self._state

        narrow = w < 490.0
        scale = max(0.90, min(1.50, w / 640.0)) if not narrow else 0.90
        top_h = round(27.0 * scale) if not narrow else 23.0
        sub_h = round(23.0 * scale) if not narrow else 20.0
        row_h = round(26.5 * scale) if not narrow else 23.0

        if state is None or not state.standings:
            p.fillRect(QRectF(0, 0, w, h), QColor(14, 16, 20, 236))
            p.setPen(QColor("#8b99ab"))
            p.setFont(make_font(pixel_size=13, weight=QFont.Weight.Medium))
            p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, "Aguardando grid da sessão...")
            return

        standings = state.standings
        n_classes = len({e.car_class_id for e in standings})
        is_multiclass = n_classes > 1
        cls_hdr_h = (round(17.5 * scale) if not narrow else 15.0) if is_multiclass else 0.0
        usable_h = max(row_h, h - top_h - sub_h - 4 - (n_classes * cls_hdr_h if is_multiclass else 0.0))
        avail_rows = max(4, int(usable_h // row_h))
        effective_max = min(max(self._max_rows, 14), avail_rows) if self._compact else min(self._max_rows, avail_rows)
        rows = (
            self._build_multiclass_items(standings, effective_max)
            if is_multiclass
            else list(self._select_rows(standings, effective_max))
        )

        top_w = w if narrow else w * 0.76
        p.fillRect(QRectF(0, 0, top_w, top_h), QColor(10, 11, 14, 248))
        p.setPen(QColor("#f8fafc"))
        p.setFont(make_font(pixel_size=max(12, int(round(14.5 * scale))), weight=QFont.Weight.Medium))

        sess_lbl = state.session_type or "Race"
        laps_est = (
            f"{state.timing.current_lap}/~{state.timing.current_lap + state.session_laps_remain}"
            if state.session_laps_remain is not None and state.session_laps_remain > 0
            else f"{state.timing.current_lap}/~"
        )
        p.drawText(QRectF(9, 0, top_w * 0.34, top_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, sess_lbl)
        p.drawText(QRectF(0, 0, top_w, top_h), Qt.AlignmentFlag.AlignCenter, f"Lap {laps_est}")
        p.drawText(QRectF(top_w * 0.65, 0, top_w * 0.35 - 9, top_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, _fmt_mmss(state.session_time_remain_sec))

        y = top_h + 2.0
        p.fillRect(QRectF(0, y, w, sub_h), QColor(12, 14, 18, 248))

        class_name = "MULTICLASS" if is_multiclass else (standings[0].car_class_name or state.car_name or "Class")
        max_cls_chars = 15 if narrow else int(20 * scale)
        if len(class_name) > max_cls_chars:
            class_name = class_name[: max_cls_chars - 1] + "…"
        cls_bg = QColor("#1e293b") if is_multiclass else QColor(standings[0].car_class_color or "#ffffff")
        cls_w = min(w * 0.30, (104.0 if narrow else 132.0 * scale))
        p.fillRect(QRectF(0, y, cls_w, sub_h), cls_bg)
        lum = 0.299 * cls_bg.red() + 0.587 * cls_bg.green() + 0.114 * cls_bg.blue()
        p.setPen(QColor("#0a0a0c" if lum > 130 else "#ffffff"))
        p.setFont(make_font(pixel_size=max(10, int(round(12.0 * scale))), weight=QFont.Weight.Bold))
        p.drawText(QRectF(7, y, cls_w - 8, sub_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, class_name)

        sx = cls_w + 7.0
        sof_box_w = 25.0 * scale
        sof_box = QRectF(sx, y + 3.5, sof_box_w, sub_h - 7.0)
        p.setPen(QPen(QColor("#cfd6e0"), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(sof_box, 2.0, 2.0)
        p.setPen(QColor("#f1f5f9"))
        p.setFont(make_font(pixel_size=max(8, int(round(9.0 * scale))), weight=QFont.Weight.Medium))
        p.drawText(sof_box, Qt.AlignmentFlag.AlignCenter, "SOF")

        p.setFont(make_font(pixel_size=max(10, int(round(12.0 * scale))), weight=QFont.Weight.Medium))
        sof_txt = format_irating_k(state.sof) if state.sof > 0 else "-.-k"
        p.drawText(QRectF(sx + sof_box_w + 5, y, 48 * scale, sub_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, sof_txt)

        hx = sx + sof_box_w + 45.0 * scale
        draw_helmet_icon(p, hx, y + sub_h * 0.5, 10.0 * scale, QColor("#e5e7eb"))
        p.setPen(QColor("#f1f5f9"))
        p.drawText(QRectF(hx + 8 * scale, y, 32 * scale, sub_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, str(len(standings)))

        show_last = w >= 510.0
        show_delta = w >= 620.0

        col_pos_w = round(25.0 * scale) if not narrow else 20.0
        col_chg_w = round(29.0 * scale) if not narrow else 22.0
        col_num_w = round(40.0 * scale) if not narrow else 32.0
        col_flg_w = round(24.0 * scale) if not narrow else 19.0
        col_logo_w = round(24.0 * scale) if not narrow else 20.0
        col_pill_w = round(120.0 * scale) if not narrow else 98.0
        col_gap_w = round(40.0 * scale) if not narrow else 32.0
        col_last_w = round(66.0 * scale) if show_last else 0.0
        col_delta_w = round(40.0 * scale) if show_delta else 0.0
        col_stint_w = round(45.0 * scale) if not narrow else 36.0

        x_stint = w - col_stint_w
        x_delta = x_stint - col_delta_w
        x_last = x_delta - col_last_w
        x_gap = x_last - col_gap_w
        x_pill = x_gap - col_pill_w - 4.0
        x_logo = x_pill - col_logo_w - 4.0

        x_pos = 0.0
        x_chg = x_pos + col_pos_w
        x_num = x_chg + col_chg_w
        x_flg = x_num + col_num_w + 4.0
        x_name = x_flg + col_flg_w + 6.0
        name_w = max(56.0, x_logo - x_name - 4.0)

        p.setPen(QColor("#cbd5e1"))
        p.setFont(make_font(pixel_size=max(9, int(round(10.5 * scale))), weight=QFont.Weight.Medium))
        p.drawText(QRectF(x_gap, y, col_gap_w, sub_h), Qt.AlignmentFlag.AlignCenter, "GAP")
        if show_last:
            p.drawText(QRectF(x_last, y, col_last_w, sub_h), Qt.AlignmentFlag.AlignCenter, "LAST")
        if show_delta:
            p.drawText(QRectF(x_delta, y, col_delta_w, sub_h), Qt.AlignmentFlag.AlignCenter, "DELTA")
        p.drawText(QRectF(x_stint, y, col_stint_w, sub_h), Qt.AlignmentFlag.AlignCenter, "STINT")

        y += sub_h
        best_overall = min((e.best_lap_time_sec for e in standings if e.best_lap_time_sec), default=None)
        player_last = state.timing.last_lap_time_sec

        px_pos = max(11, int(round(13.0 * scale)))
        px_chg = max(10, int(round(11.5 * scale)))
        px_num = max(11, int(round(12.5 * scale)))
        px_name = max(11, int(round(13.2 * scale)))
        px_pill = max(10, int(round(11.2 * scale)))
        px_last = max(10, int(round(12.2 * scale)))

        for idx_row, entry in enumerate(rows):
            if entry is None:
                p.fillRect(QRectF(0, y, w, 3.0), QColor(12, 13, 16, 245))
                y += 3.0
                continue
            if isinstance(entry, dict) and entry.get("kind") == "class_header":
                hdr_h = round(17.5 * scale) if not narrow else 15.0
                if y + hdr_h > h + 1.0:
                    break
                c_col = QColor(str(entry.get("color") or "#38bdf8"))
                p.fillRect(QRectF(0, y, w, hdr_h), QColor(16, 20, 26, 248))
                p.fillRect(QRectF(0, y, 5.0, hdr_h), c_col)
                p.fillRect(QRectF(0, y + hdr_h - 1.0, w, 1.0), QColor(c_col.red(), c_col.green(), c_col.blue(), 135))
                p.setPen(c_col.lighter(128))
                p.setFont(make_font(pixel_size=max(8, int(round(9.8 * scale))), weight=QFont.Weight.Bold))
                c_lbl = f"{str(entry.get('name', '')).upper()}  ·  {entry.get('count', 0)} CARROS"
                p.drawText(QRectF(10, y, w - 20, hdr_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, c_lbl)
                y += hdr_h
                continue
            if y + row_h > h + 1.0:
                break

            bg = (
                QColor(150, 114, 22, 242)
                if entry.is_player
                else (QColor(36, 39, 44, 240) if idx_row % 2 == 0 else QColor(30, 33, 38, 240))
            )
            p.fillRect(QRectF(0, y, w, row_h), bg)
            p.setPen(QPen(QColor(82, 88, 98, 175), 0.7))
            p.drawLine(QPointF(0, y + row_h - 0.35), QPointF(w, y + row_h - 0.35))

            p.setPen(QColor("#f8fafc"))
            p.setFont(make_font(pixel_size=px_pos, weight=QFont.Weight.Medium))
            p.drawText(QRectF(x_pos, y, col_pos_w, row_h), Qt.AlignmentFlag.AlignCenter, str(entry.position))

            if entry.pos_delta != 0:
                chg_bg = QColor(62, 122, 68, 242) if entry.pos_delta > 0 else QColor(142, 70, 62, 242)
                p.fillRect(QRectF(x_chg, y, col_chg_w, row_h - 0.7), chg_bg)
                tri_s = max(3.5, 4.4 * scale)
                tri_cx = x_chg + col_chg_w * 0.30
                tri_cy = y + row_h * 0.50
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#ffffff"))
                if entry.pos_delta > 0:
                    tri = QPolygonF([
                        QPointF(tri_cx, tri_cy - tri_s * 0.7),
                        QPointF(tri_cx - tri_s * 0.85, tri_cy + tri_s * 0.65),
                        QPointF(tri_cx + tri_s * 0.85, tri_cy + tri_s * 0.65),
                    ])
                else:
                    tri = QPolygonF([
                        QPointF(tri_cx, tri_cy + tri_s * 0.7),
                        QPointF(tri_cx - tri_s * 0.85, tri_cy - tri_s * 0.65),
                        QPointF(tri_cx + tri_s * 0.85, tri_cy - tri_s * 0.65),
                    ])
                p.drawPolygon(tri)
                p.setPen(QColor("#ffffff"))
                p.setFont(make_font(pixel_size=px_chg, weight=QFont.Weight.Medium))
                p.drawText(
                    QRectF(x_chg + col_chg_w * 0.44, y, col_chg_w * 0.52, row_h),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    str(abs(entry.pos_delta)),
                )

            p.fillRect(QRectF(x_num, y, col_num_w, row_h - 0.7), QColor("#ffffff"))
            p.setPen(QColor("#0a0a0c"))
            p.setFont(make_font(pixel_size=px_num, weight=QFont.Weight.Bold))
            num_txt = f"#{entry.car_number}" if entry.car_number else f"#{entry.car_idx}"
            p.drawText(QRectF(x_num, y, col_num_w, row_h), Qt.AlignmentFlag.AlignCenter, num_txt)

            flg_h = min(row_h - 8.0, (14.0 * scale) if not narrow else 11.5)
            draw_country_flag(p, QRectF(x_flg, y + (row_h - flg_h) * 0.5, col_flg_w - 2.0, flg_h), entry.country_code)

            draw_name_w = name_w
            if entry.has_meatball and draw_name_w > 54:
                mb_w, mb_h = 16.0 * scale, 11.0 * scale
                draw_meatball_flag(p, QRectF(x_name + draw_name_w - mb_w - 2, y + (row_h - mb_h) * 0.5, mb_w, mb_h))
                draw_name_w -= mb_w + 5.0

            p.setPen(QColor("#ffffff"))
            p.setFont(make_font(pixel_size=px_name, weight=QFont.Weight.Medium if entry.is_player else QFont.Weight.Normal))
            elided_name = p.fontMetrics().elidedText(entry.driver_name, Qt.TextElideMode.ElideRight, int(draw_name_w))
            p.drawText(QRectF(x_name, y, draw_name_w, row_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided_name)

            logo_pad = 3.0 if narrow else 3.5
            draw_car_logo(p, QRectF(x_logo, y + logo_pad, col_logo_w, row_h - logo_pad * 2.0), entry.car_screen_name, entry.car_class_name)

            pill_h = row_h - (5.0 if narrow else 6.0 * scale)
            draw_license_irating_pill(
                p,
                QRectF(x_pill, y + (row_h - pill_h) * 0.5, col_pill_w, pill_h),
                entry.license_letter,
                entry.license_str,
                entry.irating,
                entry.irating_delta,
                pixel_size=px_pill,
            )

            p.setPen(QColor("#f8fafc"))
            p.setFont(make_font(pixel_size=px_last, weight=QFont.Weight.Medium))
            if entry.position == 1:
                gap_txt = f"L{max(1, entry.lap)}"
            elif entry.gap_to_leader_sec is not None:
                gap_txt = f"{entry.gap_to_leader_sec:.1f}"
            else:
                gap_txt = "--"
            p.drawText(QRectF(x_gap, y, col_gap_w, row_h), Qt.AlignmentFlag.AlignCenter, gap_txt)

            if show_last:
                last_col = QColor("#e2e8f0")
                if entry.last_lap_time_sec:
                    if best_overall and abs(entry.last_lap_time_sec - best_overall) < 0.005:
                        last_col = QColor("#d8b4fe")
                    elif entry.best_lap_time_sec and abs(entry.last_lap_time_sec - entry.best_lap_time_sec) < 0.005:
                        last_col = QColor("#4ade80")
                p.setPen(last_col)
                p.setFont(make_font(pixel_size=px_last, weight=QFont.Weight.Normal))
                p.drawText(QRectF(x_last, y, col_last_w, row_h), Qt.AlignmentFlag.AlignCenter, _fmt_lap_short(entry.last_lap_time_sec))

            if show_delta and not entry.is_player and entry.last_lap_time_sec and player_last:
                d_sec = entry.last_lap_time_sec - player_last
                p.setPen(QColor("#4ade80" if d_sec > 0 else "#f87171"))
                p.setFont(make_font(pixel_size=px_chg, weight=QFont.Weight.Medium))
                p.drawText(QRectF(x_delta, y, col_delta_w, row_h), Qt.AlignmentFlag.AlignCenter, f"{d_sec:+.1f}")

            tire_r = (7.6 * scale) if not narrow else 6.4
            draw_tire_badge(p, x_stint + tire_r + 2.0, y + row_h * 0.5, tire_r, entry.tire_compound)
            st_rect = QRectF(x_stint + tire_r * 2 + 3.0, y + 2.5, col_stint_w - tire_r * 2 - 4.0, row_h - 5.0)
            if entry.is_towing:
                p.fillRect(st_rect, QColor("#dc2626"))
                p.setPen(QColor("#ffffff"))
                p.setFont(make_font(pixel_size=max(9, int(round(10.0 * scale))), weight=QFont.Weight.Bold))
                p.drawText(st_rect, Qt.AlignmentFlag.AlignCenter, "TOW")
            elif entry.on_pit_road:
                p.fillRect(st_rect, QColor("#ea580c"))
                p.setPen(QColor("#ffffff"))
                p.setFont(make_font(pixel_size=max(9, int(round(10.0 * scale))), weight=QFont.Weight.Bold))
                p.drawText(st_rect, Qt.AlignmentFlag.AlignCenter, "PIT")
            elif entry.out_lap:
                p.fillRect(st_rect, QColor("#2563eb"))
                p.setPen(QColor("#ffffff"))
                p.setFont(make_font(pixel_size=max(9, int(round(10.0 * scale))), weight=QFont.Weight.Bold))
                p.drawText(st_rect, Qt.AlignmentFlag.AlignCenter, "OUT")
            else:
                p.setPen(QColor("#facc15"))
                p.setFont(make_font(pixel_size=px_last, weight=QFont.Weight.Medium))
                p.drawText(st_rect, Qt.AlignmentFlag.AlignCenter, f"L{max(1, entry.stint_laps)}")

            y += row_h


class Bo2RelativeWidget(QWidget):
    """On-track proximity relative table with lap-delta color coding and car logos."""

    def __init__(self, compact: bool = False, cars_each_side: int = 4, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._compact = compact
        self._cars_each_side = cars_each_side
        self._state: RaceState | None = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(320 if compact else 340, 165 if compact else 165)

    def set_state(self, state: RaceState) -> None:
        self._state = state
        self.update()

    def set_cars_each_side(self, count: int) -> None:
        clamped = max(1, min(8, int(count)))
        if clamped != self._cars_each_side:
            self._cars_each_side = clamped
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w, h = float(self.width()), float(self.height())
        state = self._state

        narrow = w < 460.0
        scale = max(0.90, min(1.50, w / 540.0)) if not narrow else 0.90
        hdr_h = round(25.0 * scale) if not narrow else 22.0
        ftr_h = round(24.0 * scale) if not narrow else 20.0
        row_h = round(26.0 * scale) if not narrow else 22.5

        if state is None or not state.relative:
            p.fillRect(QRectF(0, 0, w, h), QColor(14, 16, 20, 236))
            p.setPen(QColor("#8b99ab"))
            p.setFont(make_font(pixel_size=13, weight=QFont.Weight.Medium))
            p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, "Aguardando carros na pista...")
            return

        p.fillRect(QRectF(0, 0, w, hdr_h), QColor(14, 16, 20, 248))
        p.setPen(QColor("#f8fafc"))
        f_hdr = make_font(pixel_size=max(10, int(round(12.2 * scale))), weight=QFont.Weight.Medium)
        p.setFont(f_hdr)
        p.drawText(QRectF(8, 0, w * 0.24, hdr_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, f"PISTA {state.weather.track_temp_c:.0f}°C")
        sof_txt = format_irating_k(state.sof) if state.sof > 0 else "-.-k"
        p.drawText(QRectF(w * 0.24, 0, w * 0.26, hdr_h), Qt.AlignmentFlag.AlignCenter, f"SOF {sof_txt}")
        inc_lim = str(state.incidents.incident_limit) if state.incidents.incident_limit else "∞"
        p.drawText(QRectF(w * 0.50, 0, w * 0.24, hdr_h), Qt.AlignmentFlag.AlignCenter, f"×{state.incidents.my_incident_count}/{inc_lim}")
        p.drawText(QRectF(w * 0.74, 0, w * 0.26 - 8, hdr_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, datetime.now().strftime("%H:%M"))

        rel = state.relative
        is_multiclass = len({r.car_class_id for r in rel}) > 1
        p_idx = next((i for i, r in enumerate(rel) if r.is_player), len(rel) // 2)
        max_rows_fit = max(3, int((h - hdr_h - ftr_h) // row_h))
        side = min(self._cars_each_side, max(1, (max_rows_fit - 1) // 2))
        window = rel[max(0, p_idx - side) : min(len(rel), p_idx + side + 1)]

        show_last = w >= 470.0
        col_pos_w = round(25.0 * scale) if not narrow else 21.0
        col_num_w = round(40.0 * scale) if not narrow else 32.0
        col_flg_w = round(24.0 * scale) if not narrow else 19.0
        col_logo_w = round(24.0 * scale) if not narrow else 20.0
        col_pill_w = round(122.0 * scale) if not narrow else 98.0
        col_last_w = round(64.0 * scale) if show_last else 0.0
        col_tire_w = round(23.0 * scale) if not narrow else 19.0
        col_gap_w = round(40.0 * scale) if not narrow else 32.0

        x_gap = w - col_gap_w
        x_tire = x_gap - col_tire_w
        x_last = x_tire - col_last_w
        x_pill = x_last - col_pill_w - 4.0
        x_logo = x_pill - col_logo_w - 4.0

        x_pos = 0.0
        x_num = x_pos + col_pos_w
        x_flg = x_num + col_num_w + 4.0
        x_name = x_flg + col_flg_w + 6.0
        name_w = max(54.0, x_logo - x_name - 4.0)

        px_txt = max(11, int(round(13.0 * scale)))
        px_pill = max(10, int(round(11.2 * scale)))
        px_last = max(10, int(round(12.0 * scale)))

        y = hdr_h
        for idx_r, entry in enumerate(window):
            if y + row_h > h - ftr_h + 1.0:
                break
            bg = (
                QColor(150, 114, 22, 242)
                if entry.is_player
                else (QColor(36, 39, 44, 240) if idx_r % 2 == 0 else QColor(30, 33, 38, 240))
            )
            p.fillRect(QRectF(0, y, w, row_h), bg)
            if is_multiclass:
                p.fillRect(QRectF(0, y, 4.0, row_h), QColor(entry.car_class_color or "#38bdf8"))
            p.setPen(QPen(QColor(82, 88, 98, 170), 0.7))
            p.drawLine(QPointF(0, y + row_h - 0.35), QPointF(w, y + row_h - 0.35))

            txt_col = (
                QColor("#ffffff")
                if entry.is_player
                else (QColor("#ff7b7b") if entry.lap_rel > 0 else (QColor("#67bfff") if entry.lap_rel < 0 else QColor("#f8fafc")))
            )

            p.setPen(txt_col)
            p.setFont(make_font(pixel_size=px_txt, weight=QFont.Weight.Medium))
            p.drawText(QRectF(x_pos, y, col_pos_w, row_h), Qt.AlignmentFlag.AlignCenter, str(entry.position or "-"))

            p.fillRect(QRectF(x_num, y, col_num_w, row_h - 0.7), QColor("#ffffff"))
            p.setPen(QColor("#0a0a0c"))
            p.setFont(make_font(pixel_size=max(11, int(round(12.5 * scale))), weight=QFont.Weight.Bold))
            p.drawText(QRectF(x_num, y, col_num_w, row_h), Qt.AlignmentFlag.AlignCenter, f"#{entry.car_number}")

            flg_h = min(row_h - 8.0, (14.0 * scale) if not narrow else 11.5)
            draw_country_flag(p, QRectF(x_flg, y + (row_h - flg_h) * 0.5, col_flg_w - 2.0, flg_h), entry.country_code)

            dw = name_w
            if entry.has_meatball and dw > 50:
                mb_w, mb_h = 16.0 * scale, 11.0 * scale
                draw_meatball_flag(p, QRectF(x_name + dw - mb_w - 2, y + (row_h - mb_h) * 0.5, mb_w, mb_h))
                dw -= mb_w + 5.0
            p.setPen(txt_col)
            p.setFont(make_font(pixel_size=px_txt, weight=QFont.Weight.Medium if entry.is_player else QFont.Weight.Normal))
            elided = p.fontMetrics().elidedText(entry.driver_name, Qt.TextElideMode.ElideRight, int(dw))
            p.drawText(QRectF(x_name, y, dw, row_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

            logo_pad = 3.0 if narrow else 3.5
            draw_car_logo(p, QRectF(x_logo, y + logo_pad, col_logo_w, row_h - logo_pad * 2.0), entry.car_screen_name, entry.car_class_name)

            pill_h = row_h - (5.0 if narrow else 6.0 * scale)
            draw_license_irating_pill(
                p,
                QRectF(x_pill, y + (row_h - pill_h) * 0.5, col_pill_w, pill_h),
                entry.license_letter,
                entry.license_str,
                entry.irating,
                entry.irating_delta,
                pixel_size=px_pill,
            )

            if show_last:
                p.setPen(QColor("#cbd5e1"))
                p.setFont(make_font(pixel_size=px_last, weight=QFont.Weight.Normal))
                p.drawText(QRectF(x_last, y, col_last_w, row_h), Qt.AlignmentFlag.AlignCenter, _fmt_lap_short(entry.last_lap_time_sec))

            draw_tire_badge(p, x_tire + col_tire_w * 0.5, y + row_h * 0.5, (7.6 * scale) if not narrow else 6.4, entry.tire_compound)

            if not entry.is_player and entry.gap_to_player_sec is not None:
                p.setPen(txt_col)
                p.setFont(make_font(pixel_size=px_last, weight=QFont.Weight.Medium))
                p.drawText(QRectF(x_gap, y, col_gap_w - 4, row_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, f"{abs(entry.gap_to_player_sec):.1f}")

            y += row_h

        fy = y
        p.fillRect(QRectF(0, fy, w, ftr_h), QColor(14, 16, 20, 248))
        p.setPen(QColor("#f8fafc"))
        p.setFont(f_hdr)
        p.drawText(QRectF(8, fy, w * 0.25, ftr_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, state.session_type or "Race")
        draw_helmet_icon(p, w * 0.34, fy + ftr_h * 0.5, 10.0 * scale, QColor("#e5e7eb"))
        p.drawText(QRectF(w * 0.34 + 9 * scale, fy, 36 * scale, ftr_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, str(state.total_cars))
        laps_est = (
            f"{state.timing.current_lap}/~{state.timing.current_lap + state.session_laps_remain}"
            if state.session_laps_remain is not None and state.session_laps_remain > 0
            else f"{state.timing.current_lap}/~"
        )
        p.drawText(QRectF(w * 0.48, fy, w * 0.28, ftr_h), Qt.AlignmentFlag.AlignCenter, f"Lap {laps_est}")
        p.drawText(QRectF(w * 0.76, fy, w * 0.24 - 8, ftr_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, _fmt_mmss(state.session_time_remain_sec))


class Bo2SpotterRejoinWidget(QWidget):
    """Side-by-side spotter proximity bars (CarLeftRight) + safe rejoin pill."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state: RaceState | None = None
        self._preview_mode = False
        self.setMinimumSize(330, 54)

    def set_preview_mode(self, enabled: bool) -> None:
        self._preview_mode = enabled
        self.update()

    def set_state(self, state: RaceState) -> None:
        self._state = state
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w, h = float(self.width()), float(self.height())
        state = self._state

        lr = state.car_left_right if state else 0
        rejoin_active = state.rejoin_active if state else False
        rejoin_status = state.rejoin_status if state else "inactive"
        rejoin_gap = state.rejoin_gap_sec if state else None

        if self._preview_mode:
            if lr in (0, 1):
                lr = 3
            if not rejoin_active:
                rejoin_active, rejoin_status, rejoin_gap = True, "clear", 7.0

        bar_w, bar_h = 13.0, h - 10.0
        left_on, right_on = lr in (2, 4, 5), lr in (3, 4, 6)
        left_crit, right_crit = lr in (4, 5), lr in (4, 6)

        if left_on:
            col = QColor("#ff3b30") if left_crit else QColor("#ff9f1c")
            p.setPen(QPen(QColor("#111111"), 1.6))
            p.setBrush(col)
            p.drawRoundedRect(QRectF(4, 5, bar_w, bar_h), 6.0, 6.0)
            if left_crit:
                p.drawRoundedRect(QRectF(21, 10, bar_w * 0.75, bar_h - 10), 4.5, 4.5)

        if right_on:
            col = QColor("#ff3b30") if right_crit else QColor("#ff9f1c")
            p.setPen(QPen(QColor("#111111"), 1.6))
            p.setBrush(col)
            p.drawRoundedRect(QRectF(w - bar_w - 4, 5, bar_w, bar_h), 6.0, 6.0)
            if right_crit:
                p.drawRoundedRect(QRectF(w - bar_w - 21, 10, bar_w * 0.75, bar_h - 10), 4.5, 4.5)

        if rejoin_active:
            pill_w, pill_h = 172.0, 34.0
            pill_rect = QRectF((w - pill_w) * 0.5, 6.0, pill_w, pill_h)
            if rejoin_status == "hold":
                bg, fg, label = QColor("#ff453a"), QColor("#ffffff"), "HOLD"
            elif rejoin_status == "caution":
                bg, fg, label = QColor("#f5c542"), QColor("#0a0a0c"), "Caution"
            else:
                bg, fg, label = QColor("#52e067"), QColor("#0a0a0c"), "Clear"

            p.setBrush(bg)
            p.setPen(QPen(QColor("#0a0a0c"), 2.4))
            p.drawRoundedRect(pill_rect, 7.0, 7.0)

            gap_txt = f"{rejoin_gap:.1f}" if rejoin_gap is not None else "9.9+"
            p.setPen(fg)
            p.setFont(make_font(pixel_size=15, weight=QFont.Weight.Bold))
            p.drawText(pill_rect.adjusted(12, 0, -12, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
            p.drawText(pill_rect.adjusted(12, 0, -12, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, gap_txt)
