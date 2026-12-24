from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.actions.command_router import CommandRouter
from src.obs.overlay_server import OBS_OVERLAY_SPECS, _OVERLAY_RENDERERS
from src.telemetry.state import RaceState, RivalInfo
from src.ui.desktop.overlays import OverlayManager
from src.ui.desktop.radar_widget import ForzaRadarWidget, compute_radar_blips


def test_compute_radar_blips_colors_and_sides() -> None:
    # 1) Sem carros proximos -> radar oculto
    st_clear = RaceState(connected=True, is_on_track=True, car_left_right=1)
    blips, wl, wr, dl, dr = compute_radar_blips(st_clear)
    assert blips == [] and not wl and not wr and not dl and not dr

    # 2) Dois lados (CarLeftRight=4) -> ambos cones vermelhos + 2 carros perigo
    st_both = RaceState(connected=True, is_on_track=True, car_left_right=4)
    blips, wl, wr, dl, dr = compute_radar_blips(st_both)
    assert len(blips) == 2 and wl and wr and dl and dr
    assert all(b.severity == "danger" for b in blips)

    # 3) Aproximacao via relative (0.8s = far/branco, 0.35s = near/ambar)
    st_rel = RaceState(
        connected=True,
        is_on_track=True,
        car_left_right=1,
        relative=[
            RivalInfo(car_idx=1, driver_name="Far", car_number="1", position=1, lap_dist_pct=0.52, on_pit_road=False, gap_to_player_sec=0.80),
            RivalInfo(car_idx=2, driver_name="Near", car_number="2", position=2, lap_dist_pct=0.49, on_pit_road=False, gap_to_player_sec=-0.35),
        ],
    )
    blips_rel, _, _, _, _ = compute_radar_blips(st_rel)
    sevs = {b.severity for b in blips_rel}
    assert "far" in sevs and "near" in sevs


def test_radar_registered_in_router_overlays_and_obs() -> None:
    qapp = QApplication.instance() or QApplication([])
    acts_on = CommandRouter.parse_local_actions("liga o radar de proximidade")
    assert len(acts_on) == 1 and acts_on[0].name == "set_overlay"
    assert acts_on[0].params == {"target": "radar", "enabled": True}

    acts_off = CommandRouter.parse_local_actions("esconde o radar")
    assert len(acts_off) == 1 and acts_off[0].params == {"target": "radar", "enabled": False}

    assert any(spec[0] == "radar" for spec in OBS_OVERLAY_SPECS)
    assert "radar" in _OVERLAY_RENDERERS
    html = _OVERLAY_RENDERERS["radar"]("http://127.0.0.1:4747", "/assets")
    assert "drawCone" in html and "drawCar" in html

    mgr = OverlayManager(get_state=lambda: RaceState(connected=True, is_on_track=True))
    assert "radar" in mgr.windows
    assert isinstance(mgr.radar_widget, ForzaRadarWidget)
    mgr.set_overlay_enabled("radar", True)
    qapp.processEvents()
    assert mgr.windows["radar"].isVisible()
    mgr.close_all()
