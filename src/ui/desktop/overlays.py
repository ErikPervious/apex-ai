from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QVBoxLayout, QWidget

from src.telemetry.state import RaceState
from src.ui.desktop.assets import make_font
from src.ui.desktop.bo2_widgets import (
    Bo2InputsWidget,
    Bo2RelativeWidget,
    Bo2SpotterRejoinWidget,
    Bo2StandingsWidget,
)
from src.ui.desktop.extra_overlays import DeltaBarWidget, MiniFuelWidget, PitLaneBarWidget
from src.ui.desktop.radar_widget import ForzaRadarWidget
from src.ui.desktop.track_map_widget import TrackMapWidget


DEFAULT_OVERLAY_CONFIG: dict[str, Any] = {
    "locked": True,
    "scale": 1.0,
    "opacity": 0.95,
    "standings_rows": 10,
    "relative_each_side": 4,
    "standings": {"enabled": False, "x": None, "y": None, "w": 650, "h": 318},
    "relative": {"enabled": False, "x": None, "y": None, "w": 530, "h": 276},
    "spotter_rejoin": {"enabled": False, "x": None, "y": None, "w": 480, "h": 78},
    "inputs": {"enabled": False, "x": None, "y": None, "w": 540, "h": 116},
    "radar": {"enabled": False, "x": None, "y": None, "w": 260, "h": 260, "opacity": 0.80},
    "pit_lane": {"enabled": False, "x": None, "y": None, "w": 460, "h": 88},
    "delta_bar": {"enabled": False, "x": None, "y": None, "w": 360, "h": 74},
    "mini_fuel": {"enabled": False, "x": None, "y": None, "w": 300, "h": 84},
    "track_map": {"enabled": False, "x": None, "y": None, "w": 320, "h": 260},
}

_META_KEYS = frozenset({"locked", "scale", "opacity", "standings_rows", "relative_each_side"})
_PREVIEWABLE_TYPES = (
    Bo2SpotterRejoinWidget,
    ForzaRadarWidget,
    PitLaneBarWidget,
    DeltaBarWidget,
    MiniFuelWidget,
    TrackMapWidget,
)


class OverlayContainerWindow(QWidget):
    """Janela flutuante nativa PySide6: transparente, sempre no topo e click-through quando travada."""

    def __init__(
        self,
        overlay_id: str,
        title: str,
        content: QWidget,
        on_moved: Callable[[str, int, int], None] | None = None,
    ) -> None:
        super().__init__(None)
        self.overlay_id = overlay_id
        self.overlay_title = title
        self.content = content
        self._on_moved = on_moved
        self._locked = True
        self._drag_offset: QPoint | None = None

        self.setWindowTitle(f"Apex AI — {title}")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(0)
        lay.addWidget(content)

        self._apply_window_flags(locked=True, reshow=False)

    def _apply_window_flags(self, locked: bool, reshow: bool = True) -> None:
        was_visible = self.isVisible()
        self._locked = locked
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        if locked:
            flags |= Qt.WindowType.WindowTransparentForInput
        self.setWindowFlags(flags)
        self.setCursor(Qt.CursorShape.ArrowCursor if locked else Qt.CursorShape.OpenHandCursor)
        if isinstance(self.content, _PREVIEWABLE_TYPES):
            self.content.set_preview_mode(not locked)
        if reshow and was_visible:
            self.show()
        self.update()

    def set_locked(self, locked: bool) -> None:
        if locked != self._locked:
            self._apply_window_flags(locked=locked, reshow=True)

    def paintEvent(self, _event) -> None:
        if self._locked:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0)
        p.setBrush(QColor(14, 24, 36, 95))
        pen = QPen(QColor("#38bdf8"), 2.0, Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.drawRoundedRect(r, 6.0, 6.0)

        tag_r = QRectF(8, 2, min(220, self.width() - 16), 18)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#0284c7"))
        p.drawRoundedRect(tag_r, 4.0, 4.0)
        p.setPen(QColor("#ffffff"))
        p.setFont(make_font(8, QFont.Weight.Bold))
        p.drawText(tag_r, Qt.AlignmentFlag.AlignCenter, f"⠿ ARRASTE: {self.overlay_title}")

    def mousePressEvent(self, event) -> None:
        if not self._locked and event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if not self._locked and self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if not self._locked and self._drag_offset is not None:
            self._drag_offset = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            if self._on_moved is not None:
                pos = self.pos()
                self._on_moved(self.overlay_id, pos.x(), pos.y())
            event.accept()


class OverlayManager:
    """Gerencia os mini-overlays nativos (BO2, Forza Radar, Pit Lane, Delta, Combustível) para o Monitor 1."""

    def __init__(
        self,
        get_state: Callable[[], RaceState],
        initial_config: dict[str, Any] | None = None,
        on_position_changed: Callable[[str, int, int], None] | None = None,
        get_track_points: Callable[[str], list[tuple[float, float]] | None] | None = None,
    ) -> None:
        self._get_state = get_state
        self._on_position_changed = on_position_changed
        self._get_track_points = get_track_points
        self._locked = True

        self.standings_widget = Bo2StandingsWidget(compact=False, max_rows=10)
        self.relative_widget = Bo2RelativeWidget(compact=False, cars_each_side=4)
        self.spotter_widget = Bo2SpotterRejoinWidget()
        self.inputs_widget = Bo2InputsWidget()
        self.radar_widget = ForzaRadarWidget()
        self.pit_lane_widget = PitLaneBarWidget()
        self.delta_widget = DeltaBarWidget()
        self.mini_fuel_widget = MiniFuelWidget()
        self.track_map_widget = TrackMapWidget()

        self.windows: dict[str, OverlayContainerWindow] = {
            "standings": OverlayContainerWindow("standings", "STANDINGS BO2", self.standings_widget, self._handle_move),
            "relative": OverlayContainerWindow("relative", "RELATIVE BO2", self.relative_widget, self._handle_move),
            "spotter_rejoin": OverlayContainerWindow("spotter_rejoin", "SPOTTER / REJOIN", self.spotter_widget, self._handle_move),
            "inputs": OverlayContainerWindow("inputs", "INPUTS 60HZ", self.inputs_widget, self._handle_move),
            "radar": OverlayContainerWindow("radar", "RADAR PROXIMIDADE", self.radar_widget, self._handle_move),
            "pit_lane": OverlayContainerWindow("pit_lane", "PIT LANE BAR", self.pit_lane_widget, self._handle_move),
            "delta_bar": OverlayContainerWindow("delta_bar", "DELTA BAR F1", self.delta_widget, self._handle_move),
            "mini_fuel": OverlayContainerWindow("mini_fuel", "MINI COMBUSTÍVEL", self.mini_fuel_widget, self._handle_move),
            "track_map": OverlayContainerWindow("track_map", "MAPA DA PISTA", self.track_map_widget, self._handle_move),
        }

        self._enabled: dict[str, bool] = {k: False for k in self.windows}
        self._config: dict[str, Any] = self._merge_config(initial_config or {})

        self._fast_timer = QTimer()
        self._fast_timer.timeout.connect(self._tick_fast)
        self._fast_timer.start(33)  # ~30 Hz suave para Inputs, Spotter, Radar, Delta e Pit

        self._slow_timer = QTimer()
        self._slow_timer.timeout.connect(self._tick_slow)
        self._slow_timer.start(200)  # 5 Hz para Standings, Relative e Mini-Fuel

        self.apply_config(self._config)

    @staticmethod
    def _merge_config(raw: dict[str, Any]) -> dict[str, Any]:
        scale = float(raw.get("scale", DEFAULT_OVERLAY_CONFIG["scale"]) or 1.0)
        opacity = float(raw.get("opacity", DEFAULT_OVERLAY_CONFIG["opacity"]) or 0.95)
        st_rows = int(raw.get("standings_rows", DEFAULT_OVERLAY_CONFIG["standings_rows"]) or 10)
        rel_side = int(raw.get("relative_each_side", DEFAULT_OVERLAY_CONFIG["relative_each_side"]) or 4)
        merged: dict[str, Any] = {
            "locked": bool(raw.get("locked", True)),
            "scale": round(max(0.75, min(1.50, scale)), 2),
            "opacity": round(max(0.35, min(1.0, opacity)), 2),
            "standings_rows": max(6, min(20, st_rows)),
            "relative_each_side": max(2, min(6, rel_side)),
        }
        for oid, spec in DEFAULT_OVERLAY_CONFIG.items():
            if oid in _META_KEYS or not isinstance(spec, dict):
                continue
            base = dict(spec)
            if isinstance(raw.get(oid), dict):
                base.update(raw[oid])
            merged[oid] = base
        return merged

    def _default_position(self, oid: str, w: int, h: int) -> tuple[int, int]:
        screen = QGuiApplication.primaryScreen()
        geo = screen.availableGeometry() if screen is not None else QRectF(0, 0, 1920, 1080).toRect()
        if oid == "standings":
            return geo.x() + 24, geo.y() + 34
        if oid == "relative":
            return geo.x() + max(20, geo.width() - w - 24), geo.y() + max(20, geo.height() - h - 24)
        if oid == "spotter_rejoin":
            return geo.x() + max(20, (geo.width() - w) // 2), geo.y() + 18
        if oid == "radar":
            return geo.x() + max(20, (geo.width() - w) // 2), geo.y() + max(20, (geo.height() - h) // 2)
        if oid == "pit_lane":
            return geo.x() + max(20, (geo.width() - w) // 2), geo.y() + 190
        if oid == "delta_bar":
            return geo.x() + max(20, (geo.width() - w) // 2), geo.y() + 104
        if oid == "mini_fuel":
            return geo.x() + 24, geo.y() + max(20, geo.height() - h - 26)
        if oid == "track_map":
            return geo.x() + 24, geo.y() + max(20, (geo.height() - h) // 2)
        return geo.x() + max(20, (geo.width() - w) // 2), geo.y() + max(20, geo.height() - h - 26)

    def _handle_move(self, oid: str, x: int, y: int) -> None:
        if oid in self._config and isinstance(self._config[oid], dict):
            self._config[oid]["x"] = x
            self._config[oid]["y"] = y
        if self._on_position_changed is not None:
            self._on_position_changed(oid, x, y)

    def _should_show_overlay(self, oid: str, state: RaceState) -> bool:
        if not self._enabled.get(oid, False):
            return False
        if not self._locked:
            return True
        if not state.connected:
            return False
        if oid == "pit_lane":
            return bool(state.pit.on_pit_road or state.pit.in_pit_stall)
        if oid in ("inputs", "spotter_rejoin", "radar", "delta_bar", "mini_fuel", "track_map") and not state.is_on_track:
            return False
        return True

    def _sync_visibility(self, state: RaceState) -> None:
        for oid, win in self.windows.items():
            want = self._should_show_overlay(oid, state)
            if want and not win.isVisible():
                win.show()
            elif not want and win.isVisible():
                win.hide()

    def _compute_target_size(self, oid: str, ocfg: dict[str, Any], scale: float) -> tuple[int, int]:
        base_w = int(ocfg.get("w") or DEFAULT_OVERLAY_CONFIG[oid]["w"])
        if oid == "standings":
            rows = int(self._config.get("standings_rows", 10))
            base_h = 58 + rows * 27
        elif oid == "relative":
            side = int(self._config.get("relative_each_side", 4))
            base_h = 54 + (side * 2 + 1) * 26
        else:
            base_h = int(ocfg.get("h") or DEFAULT_OVERLAY_CONFIG[oid]["h"])
        return max(120, int(round(base_w * scale))), max(48, int(round(base_h * scale)))

    def apply_config(self, cfg: dict[str, Any]) -> None:
        self._config = self._merge_config(cfg)
        self._locked = bool(self._config.get("locked", True))
        scale = float(self._config["scale"])
        opacity = float(self._config["opacity"])
        self.standings_widget.set_max_rows(int(self._config["standings_rows"]))
        self.relative_widget.set_cars_each_side(int(self._config["relative_each_side"]))

        state = self._get_state()
        for oid, win in self.windows.items():
            ocfg = self._config[oid]
            w, h = self._compute_target_size(oid, ocfg, scale)
            win.content.setMinimumSize(0, 0)
            win.resize(w, h)
            x, y = ocfg.get("x"), ocfg.get("y")
            if x is None or y is None:
                x, y = self._default_position(oid, w, h)
            win.move(int(x), int(y))
            win.set_locked(self._locked)
            if oid == "radar":
                rad_op = float(ocfg.get("opacity", 0.80))
                self.radar_widget.set_radar_opacity(rad_op)
                win.setWindowOpacity(1.0)
            else:
                win.setWindowOpacity(opacity)
            self._enabled[oid] = bool(ocfg.get("enabled", False))
        self._sync_visibility(state)

    def set_locked(self, locked: bool) -> None:
        self._locked = locked
        self._config["locked"] = locked
        for win in self.windows.values():
            win.set_locked(locked)
        self._sync_visibility(self._get_state())

    def set_overlay_enabled(self, oid: str, enabled: bool) -> None:
        if oid not in self.windows:
            return
        self._enabled[oid] = enabled
        self._config[oid]["enabled"] = enabled
        self._sync_visibility(self._get_state())

    def reset_positions(self) -> dict[str, Any]:
        scale = float(self._config.get("scale", 1.0))
        for oid, win in self.windows.items():
            base_w = int(DEFAULT_OVERLAY_CONFIG[oid]["w"])
            w, h = self._compute_target_size(oid, DEFAULT_OVERLAY_CONFIG[oid], scale)
            x, y = self._default_position(oid, w, h)
            self._config[oid]["x"] = x
            self._config[oid]["y"] = y
            self._config[oid]["w"] = base_w
            self._config[oid]["h"] = int(round(h / max(0.5, scale)))
            win.content.setMinimumSize(0, 0)
            win.resize(w, h)
            win.move(x, y)
        return self.get_config()

    def get_config(self) -> dict[str, Any]:
        return {
            "locked": self._locked,
            "scale": float(self._config.get("scale", 1.0)),
            "opacity": float(self._config.get("opacity", 0.95)),
            "standings_rows": int(self._config.get("standings_rows", 10)),
            "relative_each_side": int(self._config.get("relative_each_side", 4)),
            **{oid: dict(self._config[oid]) for oid in self.windows},
        }

    def any_enabled(self) -> bool:
        return any(self._enabled.values())

    def _tick_fast(self) -> None:
        fast_ids = ("inputs", "spotter_rejoin", "radar", "pit_lane", "delta_bar")
        if not any(self._enabled.get(oid) for oid in fast_ids):
            return
        state = self._get_state()
        for oid in fast_ids:
            win = self.windows[oid]
            want = self._should_show_overlay(oid, state)
            if want and not win.isVisible():
                win.show()
            elif not want and win.isVisible():
                win.hide()
                if oid == "inputs":
                    self.inputs_widget.clear()
        if self._enabled.get("inputs") and self.windows["inputs"].isVisible():
            if state.connected:
                self.inputs_widget.push_state(state)
            else:
                self.inputs_widget.clear()
        if self._enabled.get("spotter_rejoin") and self.windows["spotter_rejoin"].isVisible():
            self.spotter_widget.set_state(state)
        if self._enabled.get("radar") and self.windows["radar"].isVisible():
            self.radar_widget.set_state(state)
        if self._enabled.get("pit_lane") and self.windows["pit_lane"].isVisible():
            self.pit_lane_widget.set_state(state)
        if self._enabled.get("delta_bar") and self.windows["delta_bar"].isVisible():
            self.delta_widget.set_state(state)

    def _tick_slow(self) -> None:
        state = self._get_state()
        self._sync_visibility(state)
        if self._enabled.get("standings") and self.windows["standings"].isVisible():
            self.standings_widget.set_state(state)
        if self._enabled.get("relative") and self.windows["relative"].isVisible():
            self.relative_widget.set_state(state)
        if self._enabled.get("mini_fuel") and self.windows["mini_fuel"].isVisible():
            self.mini_fuel_widget.set_state(state)
        if self._enabled.get("track_map") and self.windows["track_map"].isVisible():
            pts = self._get_track_points(state.track_name) if self._get_track_points is not None else None
            self.track_map_widget.set_state(state, track_points=pts)

    def close_all(self) -> None:
        self._fast_timer.stop()
        self._slow_timer.stop()
        for win in self.windows.values():
            win.close()
