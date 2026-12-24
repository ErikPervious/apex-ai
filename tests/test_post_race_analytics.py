from __future__ import annotations

import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from src.main import RaceEngineerApp
from src.telemetry.monitor import load_settings
from src.telemetry.session_store import SessionStore
from src.ui.desktop.analytics_dialog import PostRaceAnalyticsDialog


def _seed_store(base_dir: Path) -> tuple[SessionStore, dict]:
    store = SessionStore(base_dir=base_dir)
    car, track = "Formula Vee", "Oschersleben"
    on_tel, on_rad = store.create_session_paths(car, track, "online_official", "Race")
    on_laps = [
        {"lap": 1, "lap_time_sec": 118.4, "clean": False, "in_pit": False, "abs_ratio": 0.0},
        {"lap": 2, "lap_time_sec": 109.85, "clean": True, "in_pit": False, "abs_ratio": 0.0},
        {"lap": 3, "lap_time_sec": 109.38, "clean": True, "in_pit": False, "abs_ratio": 0.0},
        {"lap": 4, "lap_time_sec": 110.12, "clean": True, "in_pit": False, "abs_ratio": 0.0},
        {"lap": 5, "lap_time_sec": 55.0, "clean": True, "in_pit": False, "abs_ratio": 0.0},  # outlier Reset
    ]
    corners = [
        {
            "corner_id": 1, "apex_dist_pct": 17.0, "passes": 4,
            "median_time_sec": 17.42, "best_time_sec": 16.95, "potential_gain_sec": 0.47,
            "best_entry": {"entry_kph": 135.6}, "best_apex": {"apex_kph": 84.1}, "best_exit": {"exit_kph": 131.4},
        },
        {
            "corner_id": 2, "apex_dist_pct": 42.0, "passes": 4,
            "median_time_sec": 12.10, "best_time_sec": 11.98, "potential_gain_sec": 0.12,
            "best_entry": {"entry_kph": 118.0}, "best_apex": {"apex_kph": 72.5}, "best_exit": {"exit_kph": 116.0},
        },
    ]
    on_data = {
        "track": track, "car": car, "session_type": "Race", "environment": "online_official",
        "incidents": 2, "final_position": 2, "total_cars": 9, "laps": on_laps, "corner_summary": corners,
    }
    on_tel.write_text(json.dumps(on_data), encoding="utf-8")
    on_rad.write_text(
        json.dumps({"kind": "pilot", "text": "como esta o carro?"}) + "\n{corrupt_json\n",
        encoding="utf-8",
    )
    store.update_profile_from_session(
        car_name=car, track_name=track, environment="online_official", session_type="Race",
        session_file=on_tel, laps=on_laps, corner_summary=corners, incidents=2, final_position=2, total_cars=9,
    )

    off_tel, _ = store.create_session_paths(car, track, "offline", "Practice")
    off_laps = [{"lap": 1, "lap_time_sec": 109.10, "clean": True, "in_pit": False, "abs_ratio": 0.0}]
    off_tel.write_text(json.dumps({**on_data, "environment": "offline", "session_type": "Practice", "laps": off_laps}), encoding="utf-8")
    store.update_profile_from_session(
        car_name=car, track_name=track, environment="offline", session_type="Practice",
        session_file=off_tel, laps=off_laps, corner_summary=corners, incidents=0, final_position=1, total_cars=1,
    )
    return store, on_data


def test_session_store_catalog_filters_and_kpis(tmp_path: Path) -> None:
    store, on_data = _seed_store(tmp_path / "sessions")
    cat = store.list_car_track_catalog()
    assert len(cat) == 1
    assert cat[0]["sessions_count"] == 2

    all_s = store.list_sessions(cat[0]["car_slug"], cat[0]["track_slug"], "all")
    on_s = store.list_sessions(cat[0]["car_slug"], cat[0]["track_slug"], "online_official")
    off_s = store.list_sessions(cat[0]["car_slug"], cat[0]["track_slug"], "offline")
    assert len(all_s) == 2 and len(on_s) == 1 and len(off_s) == 1

    # Radio JSONL ignora linha corrompida sem erro
    radio = store.load_session_radio(on_s[0]["radio_path"])
    assert len(radio) == 1 and radio[0]["text"] == "como esta o carro?"

    # Path traversal em profile.json e bloqueado
    p_file = tmp_path / "sessions" / cat[0]["car_slug"] / cat[0]["track_slug"] / "profile.json"
    prof = json.loads(p_file.read_text(encoding="utf-8"))
    prof["sessions"].append({"file": "../../../../secret.json", "environment": "offline", "date": "2020-01-01"})
    p_file.write_text(json.dumps(prof), encoding="utf-8")
    trav = store.list_sessions(cat[0]["car_slug"], cat[0]["track_slug"], "offline")
    bad = [x for x in trav if x.get("file", "").startswith("..")]
    assert bad and bad[0]["telemetry_path"] is None

    kpis = SessionStore.compute_session_kpis(on_data, cat[0]["profile"])
    assert kpis["clean_laps"] == 3  # outlier 55s filtrado!
    assert kpis["best_lap_sec"] == 109.38
    assert kpis["consistency_sigma_sec"] is not None and kpis["consistency_sigma_sec"] > 0
    assert kpis["pressure_delta_sec"] is not None


def test_debrief_fallback_and_dialog_headless(tmp_path: Path) -> None:
    qapp = QApplication.instance() or QApplication([])
    store, on_data = _seed_store(tmp_path / "sessions")
    cfg = load_settings(Path("config/settings.yaml"))
    app = RaceEngineerApp(cfg, config_path=tmp_path / "settings.yaml", mode="mock", dry_run_audio=True, enable_voice=False)
    app.session_store = store
    app.strategist.set_api_key("")
    try:
        cat = store.list_car_track_catalog()
        deb = app.strategist.generate_post_race_debrief(on_data, cat[0]["profile"])
        bullets = [ln for ln in deb.splitlines() if ln.strip().startswith("•")]
        assert len(bullets) == 4

        dlg = PostRaceAnalyticsDialog(app)
        assert dlg._cb_combo.count() == 1
        assert dlg._list_sessions.count() == 2
        assert dlg._tbl_corners.rowCount() == 2
        dlg._set_env_filter("online_official")
        assert dlg._list_sessions.count() == 1
        dlg.close()
        qapp.processEvents()
    finally:
        app.stop()
