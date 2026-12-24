from __future__ import annotations

import math
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.actions.command_router import CommandRouter
from src.obs.overlay_server import OBS_OVERLAY_SPECS, _OVERLAY_RENDERERS
from src.telemetry.state import PitState, RaceState, RivalInfo, TimingState
from src.telemetry.track_map import (
    TrackMapBuilder,
    _close_and_normalize,
    build_interlagos_preset,
    compute_pit_exit_projection,
)
from src.ui.desktop.overlays import OverlayManager
from src.ui.desktop.track_map_widget import TrackMapWidget


def test_interlagos_preset_and_closure_drift_normalization() -> None:
    preset = build_interlagos_preset()
    assert len(preset) == 200
    for x, y in preset:
        assert 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0

    # Circulo com deriva artificial de fechamento deve fechar e normalizar em 200 pontos
    raw = [(math.cos(i * 2.0 * math.pi / 80.0) * 100.0 + i * 0.4, math.sin(i * 2.0 * math.pi / 80.0) * 100.0 - i * 0.2) for i in range(81)]
    norm = _close_and_normalize(raw, target_n=200)
    assert len(norm) == 200
    assert math.hypot(norm[0][0] - norm[-1][0], norm[0][1] - norm[-1][1]) < 0.05


def test_track_map_builder_records_clean_lap_and_caches(tmp_path: Path) -> None:
    builder = TrackMapBuilder(cache_dir=tmp_path)
    # Mock Interlagos retorna preset
    m_mock = builder.get_map("Autodromo Jose Carlos Pace (Interlagos)")
    assert m_mock is not None and m_mock.is_preset is True and len(m_mock.points) == 200

    # Grava volta circular real via SDK VelocityX/Y + Yaw
    r = 120.0
    lap_s = 60.0
    dt = 0.2
    steps = int(lap_s / dt)
    for k in range(steps + 4):
        pct = (k / steps) % 1.0
        # Cruza linha no tick 2 (inicia) e novamente em steps+2 (conclui)
        yaw = (pct * 2.0 * math.pi)
        st = RaceState(
            timestamp_sec=float(k) * dt,
            source="iracing",
            connected=True,
            is_on_track=True,
            track_name="Test Circuit Alpha",
            speed_kph=120.0,
            velocity_x=12.6,
            velocity_y=0.0,
            yaw_rad=yaw,
            timing=TimingState(lap_dist_pct=(pct + 0.99) % 1.0),
        )
        builder.ingest_state(st)

    saved = builder.get_map("Test Circuit Alpha")
    assert saved is not None and saved.is_preset is False and len(saved.points) == 200
    assert (tmp_path / "test_circuit_alpha.json").is_file()

    # Nova instancia carrega do cache em disco
    builder2 = TrackMapBuilder(cache_dir=tmp_path)
    reloaded = builder2.get_map("Test Circuit Alpha")
    assert reloaded is not None and len(reloaded.points) == 200


def test_pit_exit_projection_clean_air_vs_traffic() -> None:
    rivals_clean = [
        RivalInfo(car_idx=1, driver_name="P1", car_number="1", position=1, lap_dist_pct=0.80, on_pit_road=False, gap_to_player_sec=12.0),
        RivalInfo(car_idx=2, driver_name="P2", car_number="2", position=2, lap_dist_pct=0.65, on_pit_road=False, gap_to_player_sec=5.0),
        RivalInfo(car_idx=4, driver_name="P4", car_number="4", position=4, lap_dist_pct=0.10, on_pit_road=False, gap_to_player_sec=-30.0),
    ]
    st_clean = RaceState(
        connected=True,
        is_on_track=True,
        session_type="Race",
        player_position=3,
        timing=TimingState(current_lap=4, lap_dist_pct=0.50, last_lap_time_sec=100.0),
        standings=rivals_clean,
        relative=rivals_clean,
    )
    proj_clean = compute_pit_exit_projection(st_clean, pit_loss_sec=25.0)
    assert proj_clean is not None
    assert abs(proj_clean.exit_lap_dist_pct - 0.25) < 0.001
    assert proj_clean.projected_position == 3
    assert proj_clean.traffic_status == "AR LIMPO"

    # Rival exatamente em 0.255 (0.5s a frente da saida do box) -> TRAFEGO
    rivals_traffic = [
        RivalInfo(car_idx=1, driver_name="P1", car_number="1", position=1, lap_dist_pct=0.255, on_pit_road=False, gap_to_player_sec=-24.5),
    ]
    st_tr = RaceState(
        connected=True,
        is_on_track=True,
        session_type="Race",
        player_position=2,
        timing=TimingState(current_lap=4, lap_dist_pct=0.50, last_lap_time_sec=100.0),
        standings=rivals_traffic,
        relative=rivals_traffic,
    )
    proj_tr = compute_pit_exit_projection(st_tr, pit_loss_sec=25.0)
    assert proj_tr is not None and proj_tr.traffic_status == "TRÁFEGO"


def test_track_map_router_obs_and_overlay() -> None:
    qapp = QApplication.instance() or QApplication([])
    acts = CommandRouter.parse_local_actions("mostra o mapa da pista")
    assert len(acts) == 1 and acts[0].params == {"target": "track_map", "enabled": True}

    acts_open = CommandRouter.parse_local_actions("abre o mapa")
    assert len(acts_open) == 1 and acts_open[0].params == {"target": "track_map", "enabled": True}

    acts_off = CommandRouter.parse_local_actions("esconde o mapa")
    assert len(acts_off) == 1 and acts_off[0].params == {"target": "track_map", "enabled": False}

    # Nao deve confundir com mapa de motor / combustivel
    assert CommandRouter.parse_local_actions("mostra o mapa de motor") == []
    assert CommandRouter.parse_local_actions("liga o mapa de combustivel") == []

    assert any(spec[0] == "track_map" for spec in OBS_OVERLAY_SPECS)
    assert "track_map" in _OVERLAY_RENDERERS
    html = _OVERLAY_RENDERERS["track_map"]("http://127.0.0.1:4747", "/assets")
    assert "/api/track_map" in html and "startLoop(" in html

    mgr = OverlayManager(get_state=lambda: RaceState(connected=True, is_on_track=True))
    assert "track_map" in mgr.windows
    assert isinstance(mgr.track_map_widget, TrackMapWidget)
    mgr.set_overlay_enabled("track_map", True)
    qapp.processEvents()
    assert mgr.windows["track_map"].isVisible()
    mgr.close_all()
