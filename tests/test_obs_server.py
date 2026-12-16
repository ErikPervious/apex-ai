from __future__ import annotations

import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from src.main import RaceEngineerApp
from src.obs.overlay_server import OBS_OVERLAY_SPECS, OBSOverlayServer
from src.telemetry.mock_client import MockTelemetryClient
from src.telemetry.monitor import load_settings
from src.telemetry.state import RaceState


def _get(url: str) -> tuple[int, str, bytes]:
    with urlopen(url, timeout=3.0) as resp:
        return resp.status, resp.headers.get("Content-Type", ""), resp.read()


def test_obs_server_routes_state_preview_and_assets() -> None:
    mock = MockTelemetryClient()
    live_state = mock.read_state()
    current = {"state": RaceState(connected=False)}

    srv = OBSOverlayServer(get_state=lambda: current["state"], port=14747)
    assert srv.start() is True
    assert srv.is_running is True
    try:
        status, ctype, body = _get("http://127.0.0.1:14747/")
        assert status == 200
        assert "text/html" in ctype
        assert b"/overlay/standings" in body

        # Disconnected: /api/state returns connected=False, while ?preview=1 returns sample drivers
        status, _, raw = _get("http://127.0.0.1:14747/api/state")
        assert status == 200
        data_off = json.loads(raw.decode("utf-8"))
        assert data_off["connected"] is False
        assert data_off["standings"] == []

        status, _, raw_prev = _get("http://127.0.0.1:14747/api/state?preview=1")
        assert status == 200
        data_prev = json.loads(raw_prev.decode("utf-8"))
        assert data_prev["connected"] is True
        assert len(data_prev["standings"]) >= 6
        assert data_prev["rejoin_active"] is True

        # Connected: /api/state returns live telemetry
        current["state"] = live_state
        status, _, raw_live = _get("http://127.0.0.1:14747/api/state")
        assert status == 200
        data_live = json.loads(raw_live.decode("utf-8"))
        assert data_live["connected"] is True
        assert len(data_live["standings"]) >= 1
        assert len(data_live["relative"]) >= 1

        # All 4 overlay pages serve transparent HTML
        for oid, _lbl, _w, _h in OBS_OVERLAY_SPECS:
            st, ct, html = _get(f"http://127.0.0.1:14747/overlay/{oid}")
            assert st == 200
            assert "text/html" in ct
            assert b"background: transparent" in html

        # Assets: car logo PNG and Google Sans TTF
        st, ct, png = _get("http://127.0.0.1:14747/assets/car_logos/Ferrari.png")
        assert st == 200
        assert "image/png" in ct
        assert png.startswith(b"\x89PNG")

        st, ct, ttf = _get("http://127.0.0.1:14747/assets/fonts/GoogleSans-400.ttf")
        assert st == 200
        assert "font/ttf" in ct
        assert len(ttf) > 1000

        # Path traversal must be blocked (404)
        with pytest.raises(HTTPError) as exc_info:
            _get("http://127.0.0.1:14747/assets/car_logos/../../.env")
        assert exc_info.value.code == 404
    finally:
        srv.stop()
        assert srv.is_running is False


def test_app_toggles_obs_server_and_persists_port(tmp_path: Path) -> None:
    settings = load_settings(Path("config/settings.yaml"))
    settings["obs"] = {"enabled": False, "port": 14748}
    tmp_cfg = tmp_path / "settings.yaml"
    app = RaceEngineerApp(
        settings=settings,
        config_path=tmp_cfg,
        mode="mock",
        dry_run_audio=True,
        enable_voice=False,
    )
    try:
        assert app.obs_server.is_running is False
        pub = app.apply_settings_update({"obs": {"enabled": True, "port": 14749}, "_silent": True})
        assert pub["obs"]["enabled"] is True
        assert pub["obs"]["running"] is True
        assert pub["obs"]["port"] == 14749

        st, _, _ = _get("http://127.0.0.1:14749/api/state")
        assert st == 200

        pub2 = app.apply_settings_update({"obs": {"enabled": False, "port": 14749}, "_silent": True})
        assert pub2["obs"]["enabled"] is False
        assert pub2["obs"]["running"] is False
    finally:
        app.stop()


def test_obs_and_settings_dialog_import_without_cycle() -> None:
    from src.ui.desktop.settings_dialog import SettingsDialog

    assert SettingsDialog is not None

