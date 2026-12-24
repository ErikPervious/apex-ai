from __future__ import annotations

from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from src.telemetry.car_brands import resolve_car_logo_filename
from src.telemetry.irating_calc import format_irating_k
from src.telemetry.state import RaceState, RivalInfo, format_lap_time
from src.version import get_resource_path, get_user_data_dir

logger = logging.getLogger(__name__)

_FONTS_DIR = get_resource_path("assets", "fonts")
_LOGOS_DIR = get_resource_path("assets", "car_logos")
OBS_LOCAL_DIR = get_user_data_dir() / "obs"

OBS_OVERLAY_SPECS: tuple[tuple[str, str, int, int], ...] = (
    ("standings", "Standings BO2 (Grid + Bandeiras + ±iR)", 650, 318),
    ("relative", "Relative BO2 (Cores de volta + SOF)", 530, 276),
    ("inputs", "Inputs Telemetry 60 Hz (Pedais + RPM + Volante)", 540, 116),
    ("spotter", "Spotter Visual + Rejoin Helper", 480, 78),
    ("radar", "Radar de Proximidade (Forza Style)", 260, 260),
    ("pit_lane", "Pit Lane Bar (Velocidade + Limite + Reparos)", 460, 88),
    ("delta_bar", "Delta Bar F1 (Melhor + Ótimo)", 360, 74),
    ("mini_fuel", "Mini Combustível (Tanque + Margem + Box)", 300, 84),
    ("track_map", "Mapa da Pista + Pit Exit Ghost", 320, 260),
)


def _serialize_rival(r: RivalInfo) -> dict[str, Any]:
    return {
        "pos": r.position,
        "pos_delta": r.pos_delta,
        "num": r.car_number or str(r.car_idx),
        "name": r.driver_name,
        "cc": (r.country_code or "IR").upper(),
        "logo": resolve_car_logo_filename(r.car_screen_name, r.car_class_name),
        "lic_letter": r.license_letter,
        "lic_str": r.license_str,
        "ir_k": format_irating_k(r.irating),
        "ir_delta": r.irating_delta,
        "gap_leader": round(r.gap_to_leader_sec, 1) if r.gap_to_leader_sec is not None else None,
        "gap_player": round(r.gap_to_player_sec, 2) if r.gap_to_player_sec is not None else None,
        "last": format_lap_time(r.last_lap_time_sec) if r.last_lap_time_sec else "-:--.---",
        "last_sec": round(r.last_lap_time_sec, 3) if r.last_lap_time_sec else None,
        "tire": r.tire_compound or "D",
        "stint": r.stint_laps,
        "lap": r.lap,
        "in_pit": r.on_pit_road,
        "towing": r.is_towing,
        "meatball": r.has_meatball,
        "is_player": r.is_player,
        "lap_rel": r.lap_rel,
        "dist_pct": round(r.lap_dist_pct, 4),
        "class_color": r.car_class_color or "#38bdf8",
        "class_name": r.car_class_name or r.car_screen_name,
    }


def serialize_obs_state(state: RaceState) -> dict[str, Any]:
    laps_total = (
        state.timing.current_lap + state.session_laps_remain
        if state.session_laps_remain is not None
        else None
    )
    time_str = ""
    if state.session_time_remain_sec is not None:
        tot = max(0, int(state.session_time_remain_sec))
        hh, rem = divmod(tot, 3600)
        mm, ss = divmod(rem, 60)
        time_str = f"{hh}:{mm:02d}:{ss:02d}" if hh > 0 else f"{mm:02d}:{ss:02d}"

    return {
        "connected": state.connected,
        "is_on_track": state.is_on_track,
        "session_type": state.session_type,
        "lap": state.timing.current_lap,
        "laps_total": laps_total,
        "time_str": time_str,
        "track_temp_c": round(state.weather.track_temp_c, 0),
        "sof_k": format_irating_k(state.sof) if state.sof > 0 else "-.-k",
        "total_cars": state.total_cars,
        "inc": state.incidents.my_incident_count,
        "inc_limit": state.incidents.incident_limit,
        "car_left_right": state.car_left_right,
        "rejoin_active": state.rejoin_active,
        "rejoin_status": state.rejoin_status,
        "rejoin_gap_sec": round(state.rejoin_gap_sec, 1) if state.rejoin_gap_sec is not None else None,
        "gear": state.gear,
        "speed_kph": round(state.speed_kph, 1),
        "rpm": round(state.rpm, 0),
        "rpm_shift": round(state.rpm_shift or 7600.0, 0),
        "rpm_redline": round(state.rpm_redline or 8200.0, 0),
        "throttle": round(state.inputs.throttle, 4),
        "brake": round(state.inputs.brake, 4),
        "clutch": round(state.inputs.clutch, 4),
        "steering_rad": round(state.inputs.steering_rad, 4),
        "abs_active": state.incidents.brake_abs_active,
        "on_pit_road": state.pit.on_pit_road,
        "in_pit_stall": state.pit.in_pit_stall,
        "pit_speed_limit_kph": round(state.pit.pit_speed_limit_kph, 1) if state.pit.pit_speed_limit_kph is not None else None,
        "pit_limiter_on": state.pit.pit_limiter_on,
        "pit_repair_left_sec": round(state.diagnostics.pit_repair_left_sec, 1),
        "pit_opt_repair_left_sec": round(state.diagnostics.pit_opt_repair_left_sec, 1),
        "delta_best_sec": round(state.timing.delta_to_best_sec, 3) if state.timing.delta_to_best_sec is not None else None,
        "delta_opt_sec": round(state.timing.delta_to_optimal_sec, 3) if state.timing.delta_to_optimal_sec is not None else None,
        "fuel_level_l": round(state.fuel.level_l, 1),
        "fuel_laps_rem": round(state.fuel.laps_remaining, 1) if state.fuel.laps_remaining is not None else None,
        "fuel_avg_l": round(state.fuel.avg_per_lap_l, 2) if state.fuel.avg_per_lap_l is not None else None,
        "laps_remain": state.session_laps_remain,
        "pit_sv_fuel_l": round(state.pit.pit_sv_fuel_l, 1) if (state.pit.pit_sv_flags & 0x10) else 0.0,
        "track_name": state.track_name,
        "player_dist_pct": round(state.timing.lap_dist_pct, 4),
        "pit_exit_projection": state.pit_exit_projection,
        "preview": False,
        "standings": [_serialize_rival(r) for r in state.standings],
        "relative": [_serialize_rival(r) for r in state.relative],
    }


def _build_preview_state() -> dict[str, Any]:
    """Snapshot demonstrativo para posicionar os overlays no OBS com o iRacing fechado (?preview=1)."""
    sample = [
        (1, 0, "00", "Will Weiser", "US", "Porsche.png", "A", "A 4.9", "3.8k", 48, None, -7.4, "1:33.050", 93.05, False, 0),
        (2, 1, "711", "Juan Vallarta", "US", "Mclaren.png", "C", "C 2.3", "2.4k", 67, 2.1, -5.3, "1:33.280", 93.28, False, 0),
        (3, -1, "54", "Diogo Moscato", "BR", "Lamborghini.png", "C", "C 3.6", "2.1k", 61, 5.9, -1.5, "1:33.550", 93.55, False, 0),
        (4, 3, "44", "Você (Preview)", "BR", "Ferrari.png", "B", "B 3.4", "2.4k", 37, 7.4, 0.0, "1:33.472", 93.472, True, 0),
        (5, 3, "3", "Daniel Eisenbach", "DE", "BMW.png", "A", "A 2.0", "1.8k", 38, 8.5, 1.1, "1:33.820", 93.82, False, 0),
        (6, -2, "83", "Alberto Moreno", "ES", "Mercedes.png", "A", "A 3.3", "2.8k", -10, 9.9, 2.5, "1:33.950", 93.95, False, 0),
        (7, 4, "6", "Adam Heideman", "US", "Ford.png", "D", "D 2.5", "1.2k", 28, 11.4, 4.0, "1:34.050", 94.05, False, 0),
        (8, -2, "59", "Ryan Honeycutt", "US", "Chevrolet.png", "B", "B 2.2", "1.5k", 0, 13.6, 6.2, "1:34.180", 94.18, False, 0),
    ]
    rows = [
        {
            "pos": pos,
            "pos_delta": pdelta,
            "num": num,
            "name": name,
            "cc": cc,
            "logo": logo,
            "lic_letter": llet,
            "lic_str": lstr,
            "ir_k": irk,
            "ir_delta": ird,
            "gap_leader": gl,
            "gap_player": gp,
            "last": last,
            "last_sec": last_s,
            "tire": "S",
            "stint": 6,
            "lap": 6,
            "in_pit": (pos == 6),
            "towing": False,
            "meatball": False,
            "is_player": is_p,
            "lap_rel": lrel,
            "dist_pct": round((0.56 + (gp or 0.0) * -0.012) % 1.0, 4),
            "class_color": "#f59e0b" if pos <= 2 else "#38bdf8",
            "class_name": "GT3 Class",
        }
        for (pos, pdelta, num, name, cc, logo, llet, lstr, irk, ird, gl, gp, last, last_s, is_p, lrel) in sample
    ]
    return {
        "connected": True,
        "is_on_track": True,
        "session_type": "Race (Preview)",
        "track_name": "Interlagos",
        "player_dist_pct": 0.56,
        "pit_exit_projection": {
            "exit_lap_dist_pct": 0.29,
            "projected_position": 6,
            "gap_ahead_sec": 2.4,
            "gap_behind_sec": None,
            "traffic_status": "AR LIMPO",
            "pit_loss_sec": 24.0,
        },
        "lap": 6,
        "laps_total": 30,
        "time_str": "34:12",
        "track_temp_c": 32,
        "sof_k": "2.2k",
        "total_cars": 12,
        "inc": 2,
        "inc_limit": 17,
        "car_left_right": 4,
        "rejoin_active": True,
        "rejoin_status": "caution",
        "rejoin_gap_sec": 2.4,
        "gear": 4,
        "speed_kph": 186.0,
        "rpm": 6950,
        "rpm_shift": 7600,
        "rpm_redline": 8200,
        "throttle": 0.78,
        "brake": 0.12,
        "clutch": 0.0,
        "steering_rad": -0.26,
        "abs_active": False,
        "on_pit_road": True,
        "in_pit_stall": False,
        "pit_speed_limit_kph": 60.0,
        "pit_limiter_on": True,
        "pit_repair_left_sec": 0.0,
        "pit_opt_repair_left_sec": 12.0,
        "delta_best_sec": -0.342,
        "delta_opt_sec": -0.118,
        "fuel_level_l": 18.4,
        "fuel_laps_rem": 6.5,
        "fuel_avg_l": 2.85,
        "laps_remain": 5,
        "pit_sv_fuel_l": 12.0,
        "preview": True,
        "standings": rows,
        "relative": rows,
    }


def _shared_css(asset_base: str = "/assets") -> str:
    return f"""
@font-face {{ font-family: 'Google Sans'; src: url('{asset_base}/fonts/GoogleSans-400.ttf') format('truetype'); font-weight: 400; }}
@font-face {{ font-family: 'Google Sans'; src: url('{asset_base}/fonts/GoogleSans-500.ttf') format('truetype'); font-weight: 500; }}
@font-face {{ font-family: 'Google Sans'; src: url('{asset_base}/fonts/GoogleSans-600.ttf') format('truetype'); font-weight: 600; }}
@font-face {{ font-family: 'Google Sans'; src: url('{asset_base}/fonts/GoogleSans-700.ttf') format('truetype'); font-weight: 700; }}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{
  width: 100%; height: 100%; overflow: hidden;
  background: transparent !important;
  font-family: 'Google Sans', 'Segoe UI', sans-serif;
  color: #f8fafc;
  -webkit-font-smoothing: antialiased;
}}
.hidden {{ opacity: 0; pointer-events: none; transition: opacity 0.14s ease; }}
.visible {{ opacity: 1; transition: opacity 0.14s ease; }}
"""


def _shared_js_helpers(api_base: str = "", asset_base: str = "/assets") -> str:
    return f"""
const API_BASE = '{api_base}';
const ASSET_BASE = '{asset_base}';
const LIC_PALETTE = {{
  P: ['#1b1c20','#b8bcc6','#ffffff'],
  A: ['#0a3c8c','#2d84ff','#93c8ff'],
  B: ['#175c1f','#38c242','#9ff5a1'],
  C: ['#665008','#e0b516','#ffe36e'],
  D: ['#7d340a','#eb6d1e','#ffb885'],
  R: ['#6e1111','#e03131','#ff9e9e'],
}};
const TIRE_MAP = {{
  S: ['#ef4444','S'], M: ['#facc15','M'], H: ['#f3f4f6','H'], W: ['#38bdf8','W'], D: ['#ef4444','S']
}};
function flagSvg(cc) {{
  const c = (cc || 'IR').toUpperCase();
  if (c === 'BR') return `<svg viewBox="0 0 24 16"><rect width="24" height="16" fill="#009c3b"/><polygon points="12,2 21,8 12,14 3,8" fill="#ffdf00"/><circle cx="12" cy="8" r="3.8" fill="#002776"/><line x1="8.8" y1="7.7" x2="15.2" y2="8.5" stroke="#fff" stroke-width="1"/></svg>`;
  if (c === 'US') return `<svg viewBox="0 0 24 16"><rect width="24" height="16" fill="#fff"/><g fill="#b22234"><rect y="0" width="24" height="2.3"/><rect y="4.6" width="24" height="2.3"/><rect y="9.2" width="24" height="2.3"/><rect y="13.8" width="24" height="2.3"/></g><rect width="10.5" height="9" fill="#0a3161"/></svg>`;
  if (c === 'DE') return `<svg viewBox="0 0 24 16"><rect width="24" height="5.3" fill="#111"/><rect y="5.3" width="24" height="5.4" fill="#d00"/><rect y="10.7" width="24" height="5.3" fill="#ffce00"/></svg>`;
  if (c === 'ES') return `<svg viewBox="0 0 24 16"><rect width="24" height="4" fill="#aa151b"/><rect y="4" width="24" height="8" fill="#f1bf00"/><rect y="12" width="24" height="4" fill="#aa151b"/></svg>`;
  if (c === 'CA') return `<svg viewBox="0 0 24 16"><rect width="24" height="16" fill="#fff"/><rect width="6.5" height="16" fill="#d80621"/><rect x="17.5" width="6.5" height="16" fill="#d80621"/><circle cx="12" cy="8" r="3.2" fill="#d80621"/></svg>`;
  if (c === 'GB') return `<svg viewBox="0 0 24 16"><rect width="24" height="16" fill="#012169"/><path d="M0,0 L24,16 M24,0 L0,16" stroke="#fff" stroke-width="3"/><path d="M0,0 L24,16 M24,0 L0,16" stroke="#c8102e" stroke-width="1.3"/><path d="M12,0 V16 M0,8 H24" stroke="#fff" stroke-width="4.5"/><path d="M12,0 V16 M0,8 H24" stroke="#c8102e" stroke-width="2.5"/></svg>`;
  if (c === 'IT') return `<svg viewBox="0 0 24 16"><rect width="8" height="16" fill="#009246"/><rect x="8" width="8" height="16" fill="#fff"/><rect x="16" width="8" height="16" fill="#ce2b37"/></svg>`;
  if (c === 'FR') return `<svg viewBox="0 0 24 16"><rect width="8" height="16" fill="#002395"/><rect x="8" width="8" height="16" fill="#fff"/><rect x="16" width="8" height="16" fill="#ed2939"/></svg>`;
  if (c === 'JP') return `<svg viewBox="0 0 24 16"><rect width="24" height="16" fill="#fff"/><circle cx="12" cy="8" r="4.5" fill="#bc002d"/></svg>`;
  if (c === 'AR') return `<svg viewBox="0 0 24 16"><rect width="24" height="5.3" fill="#74acdf"/><rect y="5.3" width="24" height="5.4" fill="#fff"/><rect y="10.7" width="24" height="5.3" fill="#74acdf"/><circle cx="12" cy="8" r="1.8" fill="#f6b40e"/></svg>`;
  if (c === 'PT') return `<svg viewBox="0 0 24 16"><rect width="9.5" height="16" fill="#006600"/><rect x="9.5" width="14.5" height="16" fill="#ff0000"/><circle cx="9.5" cy="8" r="2.8" fill="#ff0"/></svg>`;
  if (c === 'NL') return `<svg viewBox="0 0 24 16"><rect width="24" height="5.3" fill="#ae1c28"/><rect y="5.3" width="24" height="5.4" fill="#fff"/><rect y="10.7" width="24" height="5.3" fill="#21468b"/></svg>`;
  if (c === 'AU' || c === 'NZ') return `<svg viewBox="0 0 24 16"><rect width="24" height="16" fill="#00247d"/><rect width="10" height="8" fill="#012169"/><path d="M5,0 V8 M0,4 H10" stroke="#fff" stroke-width="2"/><path d="M5,0 V8 M0,4 H10" stroke="#c8102e" stroke-width="1"/></svg>`;
  return `<svg viewBox="0 0 24 16"><rect width="24" height="16" fill="#1e293b"/><text x="12" y="11" fill="#cbd5e1" font-size="8" font-weight="700" text-anchor="middle">${{c.slice(0,2)}}</text></svg>`;
}}
function licPillHtml(r) {{
  const [bg, brd, fg] = LIC_PALETTE[r.lic_letter] || LIC_PALETTE.R;
  let dTxt = '', dCol = fg;
  if (r.ir_delta !== null && r.ir_delta !== undefined) {{
    dTxt = r.ir_delta >= 0 ? `+${{r.ir_delta}}` : `${{r.ir_delta}}`;
    dCol = r.ir_delta > 0 ? '#86efac' : (r.ir_delta < 0 ? '#fca5a5' : fg);
  }}
  return `<div class="pill" style="background:${{bg}};border-color:${{brd}};color:${{fg}}"><span>${{r.lic_str}}</span><span>${{r.ir_k}}</span><span style="color:${{dCol}}">${{dTxt}}</span></div>`;
}}
function tireBadgeHtml(tire) {{
  const [col, ch] = TIRE_MAP[tire] || TIRE_MAP.S;
  return `<span class="tire" style="border-color:${{col}};color:${{col}}">${{ch}}</span>`;
}}
function logoHtml(r) {{
  return r.logo ? `<img class="logo" src="${{ASSET_BASE}}/car_logos/${{r.logo}}" alt=""/>` : `<span class="logo"></span>`;
}}
const PREVIEW = new URLSearchParams(location.search).get('preview') === '1';
const STATE_URL = `${{API_BASE}}/api/state${{PREVIEW ? '?preview=1' : ''}}`;

async function fetchState(timeoutMs) {{
  const ac = new AbortController();
  const tid = setTimeout(() => ac.abort(), timeoutMs);
  try {{
    const resp = await fetch(STATE_URL, {{cache: 'no-store', signal: ac.signal}});
    if (!resp.ok) return null;
    return await resp.json();
  }} catch (_e) {{
    return null;
  }} finally {{
    clearTimeout(tid);
  }}
}}

function startLoop(onState, onDisconnect, liveMs, retryMs = 350) {{
  let alive = false;
  async function step() {{
    const st = await fetchState(alive ? 450 : 500);
    if (st) {{
      alive = true;
      onState(st);
      setTimeout(step, liveMs);
    }} else {{
      alive = false;
      onDisconnect();
      setTimeout(step, retryMs);
    }}
  }}
  step();
}}
"""


def _html_standings(api_base: str = "", asset_base: str = "/assets") -> str:
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{_shared_css(asset_base)}
#root {{ width: 100%; border-radius: 4px; overflow: hidden; }}
.top {{ display:flex; align-items:center; justify-content:space-between; background:rgba(12,14,18,0.96); padding:5px 10px; font-size:14px; font-weight:500; }}
.cls {{ display:flex; align-items:center; background:rgba(16,18,22,0.95); border-top:2px solid #f5f5f5; font-size:12px; }}
.cls-tag {{ background:#fff; color:#0b0c0f; font-weight:700; padding:3px 10px; min-width:128px; }}
.cls-meta {{ display:flex; align-items:center; gap:8px; padding:0 10px; flex:1; }}
.sof-box {{ border:1px solid #9ca3af; border-radius:2px; padding:0 4px; font-size:10px; font-weight:700; color:#e5e7eb; }}
.hdr-cols {{ display:flex; align-items:center; color:#d4d4d8; font-size:11px; font-weight:500; padding-right:6px; }}
.hdr-cols span {{ text-align:center; }}
.row {{ display:flex; align-items:center; height:24px; border-bottom:1px solid rgba(82,88,98,0.65); font-size:13px; }}
.row.even {{ background:rgba(36,40,47,0.92); }}
.row.odd {{ background:rgba(48,53,62,0.92); }}
.row.player {{ background:rgba(156,122,22,0.94); font-weight:600; }}
.c-pos {{ width:26px; text-align:center; }}
.c-chg {{ width:30px; height:23px; display:flex; align-items:center; justify-content:center; font-size:11px; font-weight:600; gap:2px; }}
.chg-up {{ background:rgba(62,122,68,0.95); }}
.chg-dn {{ background:rgba(142,70,62,0.95); }}
.c-num {{ width:40px; height:23px; background:#fff; color:#0a0a0c; font-weight:700; display:flex; align-items:center; justify-content:center; font-size:12px; }}
.c-flg {{ width:28px; display:flex; justify-content:center; }}
.c-flg svg {{ width:20px; height:13px; border-radius:1.5px; display:block; }}
.c-name {{ flex:1; min-width:80px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; padding:0 6px; }}
.logo {{ width:22px; height:17px; object-fit:contain; margin-right:6px; flex-shrink:0; }}
.pill {{ width:126px; height:18px; border:1.2px solid; border-radius:4px; display:flex; align-items:center; justify-content:space-around; font-size:11px; font-weight:500; margin-right:6px; flex-shrink:0; }}
.c-gap {{ width:42px; text-align:center; font-size:12px; }}
.c-last {{ width:64px; text-align:center; font-size:12px; }}
.c-delta {{ width:44px; text-align:center; font-size:12px; }}
.c-stint {{ width:44px; display:flex; align-items:center; justify-content:center; gap:4px; font-size:12px; color:#facc15; padding-right:4px; }}
.tire {{ width:16px; height:16px; border:1.5px solid; border-radius:50%; display:inline-flex; align-items:center; justify-content:center; font-size:9px; font-weight:700; }}
.sep {{ height:14px; background:rgba(18,22,28,0.94); color:#9ca3af; font-size:10px; display:flex; align-items:center; justify-content:center; }}
</style></head><body><div id="root" class="hidden"></div><script>
{_shared_js_helpers(api_base, asset_base)}
function selectRows(all, maxRows) {{
  if (all.length <= maxRows) return all;
  const pIdx = all.findIndex(r => r.is_player);
  if (pIdx === -1 || pIdx < maxRows) return all.slice(0, maxRows);
  const top = all.slice(0, 3);
  const rem = Math.max(3, maxRows - 3);
  let s = Math.max(3, pIdx - Math.floor(rem / 2));
  let e = s + rem;
  if (e > all.length) {{ e = all.length; s = Math.max(3, e - rem); }}
  return [...top, {{sep:true}}, ...all.slice(s, e)];
}}
const root = document.getElementById('root');
function hideOverlay() {{
  root.className = 'hidden';
}}
function renderState(st) {{
  if ((!st.connected && !PREVIEW) || !st.standings.length) {{
    hideOverlay(); return;
  }}
  root.className = 'visible';
  const lapTxt = st.laps_total ? `Lap ${{st.lap}}/~${{st.laps_total}}` : `Lap ${{st.lap}}`;
  const clsName = st.standings[0]?.class_name || 'Class';
  const player = st.standings.find(r => r.is_player);
  const pLast = player?.last_sec;
  const rows = selectRows(st.standings, 10);
  let html = `<div class="top"><span>${{st.session_type}}</span><span>${{lapTxt}}</span><span>${{st.time_str}}</span></div>`;
  html += `<div class="cls"><span class="cls-tag">${{clsName}}</span><span class="cls-meta"><span class="sof-box">SOF</span><span>${{st.sof_k}}</span><span>· ${{st.total_cars}}</span></span><div class="hdr-cols"><span style="width:42px">GAP</span><span style="width:64px">LAST</span><span style="width:44px">DELTA</span><span style="width:44px">STINT</span></div></div>`;
  let ri = 0;
  for (const r of rows) {{
    if (r.sep) {{ html += `<div class="sep">· · ·</div>`; continue; }}
    const cls = r.is_player ? 'player' : (ri % 2 === 0 ? 'even' : 'odd');
    ri++;
    const chg = r.pos_delta > 0 ? `<span class="c-chg chg-up">▲${{r.pos_delta}}</span>` : (r.pos_delta < 0 ? `<span class="c-chg chg-dn">▼${{Math.abs(r.pos_delta)}}</span>` : `<span class="c-chg"></span>`);
    const gap = r.pos === 1 ? `L${{r.lap || st.lap}}` : (r.gap_leader !== null ? r.gap_leader.toFixed(1) : '-');
    let dHtml = '';
    if (!r.is_player && pLast && r.last_sec) {{
      const diff = r.last_sec - pLast;
      const dc = diff >= 0 ? '#4ade80' : '#f87171';
      dHtml = `<span style="color:${{dc}}">${{diff >= 0 ? '+' : ''}}${{diff.toFixed(1)}}</span>`;
    }}
    const stint = r.towing ? `<span style="background:#7f1d1d;color:#fecaca;padding:0 3px;border-radius:2px;font-size:10px">TOW</span>` : (r.in_pit ? `<span style="background:#78350f;color:#fde68a;padding:0 3px;border-radius:2px;font-size:10px">PIT</span>` : `${{tireBadgeHtml(r.tire)}}<span>L${{r.stint}}</span>`);
    html += `<div class="row ${{cls}}"><span class="c-pos">${{r.pos}}</span>${{chg}}<span class="c-num">#${{r.num}}</span><span class="c-flg">${{flagSvg(r.cc)}}</span><span class="c-name">${{r.name}}</span>${{logoHtml(r)}}${{licPillHtml(r)}}<span class="c-gap">${{gap}}</span><span class="c-last">${{r.last}}</span><span class="c-delta">${{dHtml}}</span><span class="c-stint">${{stint}}</span></div>`;
  }}
  root.innerHTML = html;
}}
startLoop(renderState, hideOverlay, 250);
</script></body></html>"""


def _html_relative(api_base: str = "", asset_base: str = "/assets") -> str:
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{_shared_css(asset_base)}
#root {{ width: 100%; border-radius: 4px; overflow: hidden; }}
.hdr, .ftr {{ display:flex; align-items:center; justify-content:space-between; background:rgba(14,16,20,0.96); padding:4px 10px; font-size:12px; font-weight:500; }}
.row {{ display:flex; align-items:center; height:24px; border-bottom:1px solid rgba(80,86,96,0.62); font-size:13px; }}
.row.even {{ background:rgba(36,40,47,0.92); }}
.row.odd {{ background:rgba(48,53,62,0.92); }}
.row.player {{ background:rgba(156,122,22,0.94); font-weight:600; }}
.c-pos {{ width:24px; text-align:center; }}
.c-num {{ width:38px; height:23px; background:#fff; color:#0a0a0c; font-weight:700; display:flex; align-items:center; justify-content:center; font-size:12px; }}
.c-flg {{ width:26px; display:flex; justify-content:center; }}
.c-flg svg {{ width:20px; height:13px; border-radius:1.5px; display:block; }}
.c-name {{ flex:1; min-width:70px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; padding:0 6px; }}
.logo {{ width:22px; height:17px; object-fit:contain; margin-right:5px; flex-shrink:0; }}
.pill {{ width:122px; height:18px; border:1.2px solid; border-radius:4px; display:flex; align-items:center; justify-content:space-around; font-size:11px; font-weight:500; margin-right:5px; flex-shrink:0; }}
.c-last {{ width:60px; text-align:center; font-size:12px; color:#cbd5e1; }}
.c-tire {{ width:22px; display:flex; justify-content:center; }}
.c-gap {{ width:42px; text-align:right; padding-right:8px; font-size:12px; font-weight:500; }}
.tire {{ width:16px; height:16px; border:1.5px solid; border-radius:50%; display:inline-flex; align-items:center; justify-content:center; font-size:9px; font-weight:700; }}
</style></head><body><div id="root" class="hidden"></div><script>
{_shared_js_helpers(api_base, asset_base)}
const root = document.getElementById('root');
function hideOverlay() {{
  root.className = 'hidden';
}}
function renderState(st) {{
  if ((!st.connected && !PREVIEW) || !st.relative.length) {{
    hideOverlay(); return;
  }}
  root.className = 'visible';
  const now = new Date();
  const hhmm = `${{String(now.getHours()).padStart(2,'0')}}:${{String(now.getMinutes()).padStart(2,'0')}}`;
  const incLim = st.inc_limit ? st.inc_limit : '∞';
  const pIdx = st.relative.findIndex(r => r.is_player);
  const center = pIdx >= 0 ? pIdx : Math.floor(st.relative.length / 2);
  const win = st.relative.slice(Math.max(0, center - 4), Math.min(st.relative.length, center + 5));
  let html = `<div class="hdr"><span>PISTA ${{st.track_temp_c}}°C</span><span>SOF ${{st.sof_k}}</span><span>×${{st.inc}}/${{incLim}}</span><span>${{hhmm}}</span></div>`;
  win.forEach((r, idx) => {{
    const cls = r.is_player ? 'player' : (idx % 2 === 0 ? 'even' : 'odd');
    const txtCol = r.is_player ? '#ffffff' : (r.in_pit ? '#9ca3af' : (r.lap_rel > 0 ? '#f87171' : (r.lap_rel < 0 ? '#60a5fa' : '#f8fafc')));
    const gap = r.is_player ? '' : (r.gap_player !== null ? Math.abs(r.gap_player).toFixed(1) : '-');
    html += `<div class="row ${{cls}}" style="color:${{txtCol}}"><span class="c-pos">${{r.pos}}</span><span class="c-num">#${{r.num}}</span><span class="c-flg">${{flagSvg(r.cc)}}</span><span class="c-name">${{r.name}}</span>${{logoHtml(r)}}${{licPillHtml(r)}}<span class="c-last">${{r.last}}</span><span class="c-tire">${{tireBadgeHtml(r.tire)}}</span><span class="c-gap">${{gap}}</span></div>`;
  }});
  const lapTxt = st.laps_total ? `Lap ${{st.lap}}/~${{st.laps_total}}` : `Lap ${{st.lap}}`;
  html += `<div class="ftr"><span>${{st.session_type}}</span><span>· ${{st.total_cars}}</span><span>${{lapTxt}}</span><span>${{st.time_str}}</span></div>`;
  root.innerHTML = html;
}}
startLoop(renderState, hideOverlay, 200);
</script></body></html>"""


def _html_inputs(api_base: str = "", asset_base: str = "/assets") -> str:
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{_shared_css(asset_base)}
canvas {{ width: 100%; height: 100%; display: block; }}
</style></head><body><canvas id="cv"></canvas><script>
{_shared_js_helpers(api_base, asset_base)}
const cv = document.getElementById('cv');
const ctx = cv.getContext('2d');
const samples = [];
const MAX_S = 180;
let cur = null;

function roundRect(x, y, w, h, r) {{
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, r);
}}

function draw() {{
  const dpr = window.devicePixelRatio || 1;
  const w = Math.max(200, Math.round(window.innerWidth || cv.clientWidth || 540));
  const h = Math.max(70, Math.round(window.innerHeight || cv.clientHeight || 116));
  const bwPx = Math.round(w * dpr), bhPx = Math.round(h * dpr);
  if (cv.width !== bwPx || cv.height !== bhPx) {{
    cv.width = bwPx; cv.height = bhPx;
  }}
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  ctx.textAlign = 'left';
  ctx.textBaseline = 'alphabetic';
  if (!cur || (!PREVIEW && (!cur.connected || !cur.is_on_track))) return;

  const s = Math.max(0.82, Math.min(1.45, h / 108));
  const grad = ctx.createLinearGradient(0, 0, 0, h);
  grad.addColorStop(0, 'rgba(20,27,38,0.94)');
  grad.addColorStop(1, 'rgba(11,15,22,0.95)');
  roundRect(1, 1, w - 2, h - 2, 11);
  ctx.fillStyle = grad; ctx.fill();
  ctx.strokeStyle = 'rgba(255,255,255,0.12)'; ctx.lineWidth = 1.1; ctx.stroke();

  const pad = 10 * s;
  const tx = pad, ty = pad + 8 * s, tw = w * 0.49, th = h - pad * 2 - 8 * s;
  // Trace box
  roundRect(tx, ty, tw, th, 7);
  ctx.fillStyle = 'rgba(7,10,16,0.9)'; ctx.fill();
  ctx.strokeStyle = 'rgba(255,255,255,0.08)'; ctx.stroke();

  // Legend
  ctx.textAlign = 'left';
  ctx.font = `700 ${{Math.round(9*s)}}px "Google Sans", sans-serif`;
  [['#22c55e','ACEL',0],['#f43f5e','FREIO',52*s],['#38bdf8','EMBR',104*s]].forEach(([c,l,ox]) => {{
    ctx.fillStyle = c; ctx.beginPath(); ctx.arc(tx + 8*s + ox, ty - 6*s, 3*s, 0, Math.PI*2); ctx.fill();
    ctx.fillText(l, tx + 14*s + ox, ty - 3*s);
  }});
  if (cur.abs_active) {{
    roundRect(tx + tw - 34*s, ty - 12*s, 30*s, 12*s, 3);
    ctx.fillStyle = '#f59e0b'; ctx.fill();
    ctx.fillStyle = '#090b10'; ctx.textAlign = 'center';
    ctx.fillText('ABS', tx + tw - 19*s, ty - 3*s);
    ctx.textAlign = 'left';
  }}

  if (samples.length >= 2) {{
    const pY = (v) => ty + th - 4 - Math.max(0, Math.min(1, v)) * (th - 8);
    const pX = (i) => tx + 3 + (i / (MAX_S - 1)) * (tw - 6);
    const off = MAX_S - samples.length;
    // Throttle fill + line
    ctx.beginPath();
    samples.forEach((sp, i) => {{ const x = pX(off+i), y = pY(sp.t); i ? ctx.lineTo(x,y) : ctx.moveTo(x,y); }});
    ctx.strokeStyle = '#22c55e'; ctx.lineWidth = 2.1; ctx.stroke();
    // Brake line (amarelo quando ABS ativo)
    for (let i = 1; i < samples.length; i++) {{
      const a = samples[i-1], b = samples[i];
      ctx.beginPath(); ctx.moveTo(pX(off+i-1), pY(a.b)); ctx.lineTo(pX(off+i), pY(b.b));
      ctx.strokeStyle = b.abs ? '#facc15' : '#f43f5e'; ctx.lineWidth = 2.1; ctx.stroke();
    }}
  }}

  // Pedal bars C/B/T
  const bx = tx + tw + 12*s, bw = w * 0.145;
  const colW = bw / 3, barW = Math.max(10, colW - 6*s);
  const topY = pad + 12*s, barH = h - pad*2 - 24*s;
  [['C', cur.clutch, '#38bdf8', 'rgba(56,189,248,0.14)'],
   ['B', cur.brake, cur.abs_active ? '#facc15' : '#f43f5e', 'rgba(244,63,94,0.14)'],
   ['T', cur.throttle, '#22c55e', 'rgba(34,197,94,0.14)']].forEach(([lbl, val, col, bg], idx) => {{
    const cx = bx + idx * colW + (colW - barW) / 2;
    roundRect(cx, topY, barW, barH, barW / 2);
    ctx.fillStyle = bg; ctx.fill();
    const fh = Math.max(0, Math.min(1, val)) * barH;
    if (fh > 2) {{
      roundRect(cx, topY + barH - fh, barW, fh, barW / 2);
      ctx.fillStyle = col; ctx.fill();
    }}
    ctx.fillStyle = val > 0.04 ? '#f8fafc' : '#64748b';
    ctx.font = `700 ${{Math.round(9*s)}}px "Google Sans", sans-serif`;
    ctx.textAlign = 'center';
    ctx.fillText(String(Math.round(val*100)), cx + barW/2, topY - 3*s);
    ctx.fillStyle = '#94a3b8';
    ctx.fillText(lbl, cx + barW/2, topY + barH + 11*s);
  }});

  // RPM Arc + Gear
  const rx = bx + bw + 10*s, rw = w * 0.175;
  const rcx = rx + rw/2, rcy = h/2 + 2*s, rad = Math.min(rw, h - 18*s) * 0.44;
  const startA = (150) * Math.PI / 180, spanA = (240) * Math.PI / 180;
  ctx.lineCap = 'round';
  ctx.beginPath(); ctx.arc(rcx, rcy, rad, startA, startA + spanA);
  ctx.strokeStyle = 'rgba(255,255,255,0.12)'; ctx.lineWidth = 5*s; ctx.stroke();
  const rpmRatio = Math.max(0, Math.min(1, cur.rpm / Math.max(1000, cur.rpm_redline)));
  const rpmCol = cur.rpm >= cur.rpm_redline * 0.96 ? '#ef4444' : (cur.rpm >= cur.rpm_shift ? '#f59e0b' : '#38bdf8');
  if (rpmRatio > 0.01) {{
    ctx.beginPath(); ctx.arc(rcx, rcy, rad, startA, startA + spanA * rpmRatio);
    ctx.strokeStyle = rpmCol; ctx.lineWidth = 5*s; ctx.stroke();
  }}
  const gTxt = cur.gear > 0 ? String(cur.gear) : (cur.gear === -1 ? 'R' : 'N');
  ctx.fillStyle = '#ffffff'; ctx.font = `700 ${{Math.round(24*s)}}px "Google Sans", sans-serif`;
  ctx.textAlign = 'center'; ctx.fillText(gTxt, rcx, rcy + 4*s);
  ctx.fillStyle = '#cbd5e1'; ctx.font = `700 ${{Math.round(11*s)}}px "Google Sans", sans-serif`;
  ctx.fillText(String(Math.round(cur.speed_kph)), rcx, rcy + 18*s);
  ctx.fillStyle = '#64748b'; ctx.font = `600 ${{Math.round(8*s)}}px "Google Sans", sans-serif`;
  ctx.fillText('KM/H', rcx, rcy + 27*s);

  // Steering wheel
  const sx = rx + rw + 6*s, sw = Math.max(46, w - sx - pad);
  const scx = sx + sw/2, scy = h/2 - 3*s, srad = Math.min(sw, h - 26*s) * 0.42;
  ctx.beginPath(); ctx.arc(scx, scy, srad, 0, Math.PI*2);
  ctx.fillStyle = 'rgba(13,18,27,0.92)'; ctx.fill();
  ctx.strokeStyle = 'rgba(255,255,255,0.18)'; ctx.lineWidth = 3.5*s; ctx.stroke();
  const ang = -cur.steering_rad;
  ctx.save(); ctx.translate(scx, scy); ctx.rotate(ang);
  ctx.strokeStyle = '#cbd5e1'; ctx.lineWidth = 2.6*s;
  ctx.beginPath(); ctx.moveTo(-srad*0.75, 0); ctx.lineTo(srad*0.75, 0); ctx.moveTo(0, 0); ctx.lineTo(0, srad*0.72); ctx.stroke();
  ctx.fillStyle = '#f59e0b'; roundRect(-3*s, -srad - 2*s, 6*s, 5*s, 2); ctx.fill();
  ctx.fillStyle = '#38bdf8'; ctx.beginPath(); ctx.arc(0, 0, 3.8*s, 0, Math.PI*2); ctx.fill();
  ctx.restore();
  const deg = Math.round(ang * 180 / Math.PI);
  ctx.fillStyle = '#94a3b8'; ctx.font = `600 ${{Math.round(9*s)}}px "Google Sans", sans-serif`;
  ctx.textAlign = 'center'; ctx.fillText(`${{deg >= 0 ? '+' : ''}}${{deg}}°`, scx, scy + srad + 14*s);
}}

function seedPreviewSamples() {{
  if (samples.length > 0) return;
  for (let i = 0; i < MAX_S; i++) {{
    const p = i / MAX_S;
    let t = 0.0, b = 0.0, abs = false;
    if (p < 0.25) {{ t = 1.0; }}
    else if (p < 0.35) {{ t = Math.max(0, 1 - (p - 0.25) * 12); b = Math.min(0.92, (p - 0.25) * 11); abs = b > 0.8; }}
    else if (p < 0.62) {{ b = Math.max(0, 0.92 * (1 - (p - 0.35) / 0.27)); }}
    else {{ t = Math.min(1.0, (p - 0.62) / 0.22); }}
    samples.push({{t, b, c: 0, abs}});
  }}
}}

function onState(st) {{
  cur = st;
  if (cur && (cur.connected || PREVIEW)) {{
    if ((PREVIEW || cur.preview) && samples.length === 0) seedPreviewSamples();
    samples.push({{t: cur.throttle, b: cur.brake, c: cur.clutch, abs: cur.abs_active}});
    if (samples.length > MAX_S) samples.shift();
  }} else {{
    samples.length = 0;
  }}
  draw();
}}
function onDisconnect() {{
  cur = null;
  samples.length = 0;
  draw();
}}
window.addEventListener('resize', draw);
new ResizeObserver(draw).observe(cv);
startLoop(onState, onDisconnect, 33);
</script></body></html>"""


def _html_spotter(api_base: str = "", asset_base: str = "/assets") -> str:
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{_shared_css(asset_base)}
.wrap {{ width:100%; height:100%; display:flex; align-items:center; justify-content:space-between; padding:4px 8px; }}
.side {{ display:flex; gap:4px; align-items:center; height:100%; min-width:34px; }}
.bar {{ width:11px; height:92%; border-radius:6px; border:2px solid #0b0e14; }}
.bar.sm {{ width:9px; height:76%; }}
.bar.amber {{ background:#f59e0b; }}
.bar.red {{ background:#ef4444; }}
.pill {{ min-width:170px; height:36px; border-radius:7px; border:2px solid #0b0e14; display:flex; align-items:center; justify-content:space-between; padding:0 14px; font-size:15px; font-weight:700; }}
.pill.hold {{ background:#ef4444; color:#fff; }}
.pill.caution {{ background:#facc15; color:#111; }}
.pill.clear {{ background:#4ade80; color:#111; }}
</style></head><body><div id="wrap" class="wrap hidden"></div><script>
{_shared_js_helpers(api_base, asset_base)}
const el = document.getElementById('wrap');
function hideOverlay() {{
  el.className = 'wrap hidden';
}}
function renderState(st) {{
  const lr = st.car_left_right || 0;
  const showL = [2,4,5].includes(lr), showR = [3,4,6].includes(lr);
  const twoL = lr === 5 || lr === 4, twoR = lr === 6 || lr === 4;
  const active = (st.connected && st.is_on_track && (showL || showR || st.rejoin_active)) || PREVIEW;
  if (!active) {{ hideOverlay(); return; }}
  el.className = 'wrap visible';
  const col = (lr === 4 || lr === 5 || lr === 6) ? 'red' : 'amber';
  const leftHtml = showL ? `<div class="bar ${{col}}"></div>${{twoL ? `<div class="bar sm ${{col}}"></div>` : ''}}` : '';
  const rightHtml = showR ? `${{twoR ? `<div class="bar sm ${{col}}"></div>` : ''}}<div class="bar ${{col}}"></div>` : '';
  let mid = '';
  if (st.rejoin_active || PREVIEW) {{
    const rs = st.rejoin_active ? st.rejoin_status : 'caution';
    const lbl = rs === 'hold' ? 'HOLD' : (rs === 'caution' ? 'Caution' : 'Clear');
    const gap = st.rejoin_gap_sec !== null ? st.rejoin_gap_sec.toFixed(1) : (PREVIEW ? '2.4' : '---');
    mid = `<div class="pill ${{rs}}"><span>${{lbl}}</span><span>${{gap}}</span></div>`;
  }}
  el.innerHTML = `<div class="side">${{leftHtml}}</div><div>${{mid}}</div><div class="side" style="justify-content:flex-end">${{rightHtml}}</div>`;
}}
startLoop(renderState, hideOverlay, 60);
</script></body></html>"""


def _html_index(port: int) -> str:
    rows = "".join(
        f"<li><b>{label}</b> — <code>http://127.0.0.1:{port}/overlay/{oid}</code> ({w}×{h})</li>"
        for oid, label, w, h in OBS_OVERLAY_SPECS
    )
    return (
        "<!doctype html><html><head><meta charset='utf-8'><title>Apex AI — OBS Overlays</title>"
        "<style>body{background:#0e1217;color:#eef3f8;font-family:Segoe UI,sans-serif;padding:24px;} "
        "code{background:#18202a;color:#56c8ff;padding:3px 7px;border-radius:4px;} li{margin:10px 0;}</style>"
        f"</head><body><h2>Apex AI — OBS Studio Browser Sources</h2><ul>{rows}</ul>"
        "<p style='color:#94a3b8'>Dica: adicione <code>?preview=1</code> na URL para testar no OBS com o iRacing fechado.</p>"
        "</body></html>"
    )


def _html_radar(api_base: str = "", asset_base: str = "/assets") -> str:
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{_shared_css(asset_base)}
canvas {{ width:100%; height:100%; display:block; }}
</style></head><body><canvas id="c"></canvas><script>
{_shared_js_helpers(api_base, asset_base)}
const cv = document.getElementById('c');
const ctx = cv.getContext('2d');
function drawCar(cx, cy, cw, ch, cTop, cBot, brd, isPlayer) {{
  const x = cx - cw/2, y = cy - ch/2, r = cw * 0.28;
  ctx.save();
  ctx.fillStyle = 'rgba(0,0,0,0.45)';
  ctx.beginPath(); ctx.roundRect(x, y+1.8, cw, ch, r); ctx.fill();
  const g = ctx.createLinearGradient(x, y, x+cw, y+ch);
  g.addColorStop(0, cTop); g.addColorStop(1, cBot);
  ctx.fillStyle = g; ctx.strokeStyle = brd; ctx.lineWidth = isPlayer ? 2.2 : 1.9;
  ctx.beginPath(); ctx.roundRect(x, y, cw, ch, r); ctx.fill(); ctx.stroke();
  ctx.fillStyle = isPlayer ? 'rgba(224,242,254,0.58)' : 'rgba(12,22,36,0.52)';
  ctx.beginPath(); ctx.roundRect(cx-cw*0.32, cy-ch*0.26, cw*0.64, ch*0.22, cw*0.10); ctx.fill();
  ctx.restore();
}}
function drawCone(cx, cy, inner, reach, hh, side, danger) {{
  const s = side === 'left' ? -1 : 1;
  const bx = cx + s*inner, mx = bx + s*reach*0.56, tx = bx + s*reach;
  const g = ctx.createLinearGradient(bx, cy, tx, cy);
  if (danger) {{
    g.addColorStop(0, 'rgba(239,68,68,0.68)'); g.addColorStop(0.55, 'rgba(244,63,94,0.46)'); g.addColorStop(1, 'rgba(239,68,68,0.06)');
  }} else {{
    g.addColorStop(0, 'rgba(245,158,11,0.60)'); g.addColorStop(0.55, 'rgba(239,68,68,0.34)'); g.addColorStop(1, 'rgba(245,158,11,0.05)');
  }}
  ctx.fillStyle = g; ctx.beginPath();
  ctx.moveTo(bx, cy-hh*0.28); ctx.lineTo(mx, cy-hh); ctx.lineTo(tx, cy); ctx.lineTo(mx, cy+hh); ctx.lineTo(bx, cy+hh*0.28);
  ctx.closePath(); ctx.fill();
}}
function renderState(st) {{
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth || 260, h = cv.clientHeight || 260;
  const rw = Math.round(w * dpr), rh = Math.round(h * dpr);
  if (cv.width !== rw || cv.height !== rh) {{ cv.width = rw; cv.height = rh; }}
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const lr = st.car_left_right || 0;
  let wl = [2,4,5].includes(lr), wr = [3,4,6].includes(lr);
  let dl = [4,5].includes(lr), dr = [4,6].includes(lr);
  const blips = [];
  if (PREVIEW && (!st.connected || !st.is_on_track)) {{
    wl = true; wr = true; dl = true; dr = false;
    blips.push({{side:'left', lane:1, gap:0.06, sev:'danger'}});
    blips.push({{side:'right', lane:1, gap:0.14, sev:'near'}});
  }} else {{
    if (!st.connected || !st.is_on_track) return;
    if (lr === 2) blips.push({{side:'left', lane:1, gap:0, sev:'danger'}});
    else if (lr === 3) blips.push({{side:'right', lane:1, gap:0, sev:'danger'}});
    else if (lr === 4) {{ blips.push({{side:'left', lane:1, gap:0, sev:'danger'}}); blips.push({{side:'right', lane:1, gap:0, sev:'danger'}}); }}
    else if (lr === 5) {{ blips.push({{side:'left', lane:1, gap:0, sev:'danger'}}); blips.push({{side:'left', lane:2, gap:-0.06, sev:'danger'}}); }}
    else if (lr === 6) {{ blips.push({{side:'right', lane:1, gap:0, sev:'danger'}}); blips.push({{side:'right', lane:2, gap:-0.06, sev:'danger'}}); }}
    const near = (st.relative||[]).filter(r => !r.is_player && !r.in_pit && !r.towing && r.gap_player !== null && Math.abs(r.gap_player) <= 1.2)
      .sort((a,b) => Math.abs(a.gap_player) - Math.abs(b.gap_player));
    let skip = lr === 2 || lr === 3 ? 1 : ([4,5,6].includes(lr) ? 2 : 0);
    near.slice(0,4).forEach((r, idx) => {{
      const g = r.gap_player, ag = Math.abs(g);
      if (skip > 0 && ag < 0.35) {{ skip--; return; }}
      const sev = ag < 0.2 ? 'danger' : (ag <= 0.5 ? 'near' : 'far');
      let side = ag < 0.22 || ag >= 0.45 ? 'center' : ((wl && !wr) ? 'right' : ((wr && !wl) ? 'left' : (idx%2===0 ? 'left' : 'right')));
      blips.push({{side, lane:1, gap:g, sev}});
    }});
  }}
  if (!blips.length && !wl && !wr) return;
  ctx.globalAlpha = 0.85;
  const cx = w/2, cy = h/2, sc = Math.min(w, h)/260, cw = 34*sc, ch = 66*sc;
  if (wl) drawCone(cx, cy, cw*0.56, 88*sc, 92*sc, 'left', dl);
  if (wr) drawCone(cx, cy, cw*0.56, 88*sc, 92*sc, 'right', dr);
  blips.forEach(b => {{
    let by = cy - Math.max(-1, Math.min(1, b.gap/1.2)) * (h*0.34);
    let bx = cx;
    if (b.side === 'left') bx = cx - (cw*1.18 + (b.lane-1)*cw*1.12);
    else if (b.side === 'right') bx = cx + (cw*1.18 + (b.lane-1)*cw*1.12);
    else if (Math.abs(by-cy) < ch*1.05) by = b.gap >= 0 ? cy - ch*1.12 : cy + ch*1.12;
    const cols = b.sev==='danger' ? ['#f87171','#dc2626','#450a0a'] : (b.sev==='near' ? ['#fbbf24','#d97706','#451a03'] : ['#ffffff','#cbd5e1','#1e293b']);
    drawCar(bx, by, cw*0.96, ch*0.96, cols[0], cols[1], cols[2], false);
  }});
  drawCar(cx, cy, cw, ch, '#38bdf8', '#0284c7', '#082f49', true);
}}
startLoop(renderState, () => ctx.clearRect(0, 0, cv.width, cv.height), 33);
</script></body></html>"""


def _html_pit_lane(api_base: str = "", asset_base: str = "/assets") -> str:
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{_shared_css(asset_base)}
.card {{
  width:100%; height:100%; padding:8px 12px; border-radius:9px;
  background:rgba(12,16,22,0.92); border:1.5px solid #2b3849;
  display:flex; flex-direction:column; justify-content:space-between;
}}
.card.over {{ background:rgba(127,29,29,0.94); border-color:#ef4444; }}
.top {{ display:flex; align-items:center; justify-content:space-between; }}
.spd {{ font-size:20px; font-weight:700; color:#f8fafc; }}
.spd span {{ font-size:11px; color:#94a3b8; font-weight:500; margin-left:4px; }}
.badge {{ padding:3px 10px; border-radius:5px; font-size:10px; font-weight:700; border:1px solid #22c55e; background:#14532d; color:#86efac; }}
.badge.off {{ border-color:#f59e0b; background:#451a03; color:#fde68a; }}
.badge.over {{ border-color:#ef4444; background:#7f1d1d; color:#fecaca; }}
.rep {{ font-size:11px; font-weight:700; color:#94a3b8; min-width:96px; text-align:right; }}
.bar {{ position:relative; height:12px; background:rgba(30,41,59,0.9); border-radius:6px; overflow:hidden; }}
.fill {{ height:100%; background:linear-gradient(90deg,#0ea5e9,#22c55e); border-radius:6px; }}
.fill.over {{ background:linear-gradient(90deg,#f59e0b,#ef4444); }}
.lim {{ position:absolute; top:0; bottom:0; width:2px; background:#f8fafc; left:86.95%; }}
.ftr {{ display:flex; justify-content:space-between; font-size:9px; color:#94a3b8; }}
</style></head><body><div id="box" class="card hidden">
  <div class="top">
    <div class="spd" id="spd">0<span>/ 60 km/h</span></div>
    <div class="badge" id="bdg">LIMITADOR ON</div>
    <div class="rep" id="rep">SEM REPAROS</div>
  </div>
  <div class="bar"><div class="fill" id="fill" style="width:0%"></div><div class="lim"></div></div>
  <div class="ftr"><span id="fl">PIT ROAD</span><span id="fr">LIM 60</span></div>
</div><script>
{_shared_js_helpers(api_base, asset_base)}
const box=document.getElementById('box'), spd=document.getElementById('spd'), bdg=document.getElementById('bdg'),
      rep=document.getElementById('rep'), fill=document.getElementById('fill'), fl=document.getElementById('fl'), fr=document.getElementById('fr');
function renderState(st) {{
  const inPit = st.connected && (st.on_pit_road || st.in_pit_stall);
  if (!inPit && !PREVIEW) {{ box.className='card hidden'; return; }}
  const s = inPit ? (st.speed_kph || 0) : 58;
  const lim = inPit ? (st.pit_speed_limit_kph || 60) : 60;
  const limOn = inPit ? !!st.pit_limiter_on : true;
  const repReq = inPit ? (st.pit_repair_left_sec || 0) : 0;
  const repOpt = inPit ? (st.pit_opt_repair_left_sec || 0) : 12;
  const over = s > lim + 2;
  box.className = over ? 'card visible over' : 'card visible';
  spd.innerHTML = `${{Math.round(s)}}<span>/ ${{Math.round(lim)}} km/h</span>`;
  bdg.textContent = limOn ? 'LIMITADOR ON' : 'LIMITADOR OFF';
  bdg.className = limOn ? 'badge' : (over ? 'badge off over' : 'badge off');
  if (repReq > 0) {{ rep.textContent=`OBR ${{Math.round(repReq)}}s`; rep.style.color='#f87171'; }}
  else if (repOpt > 0) {{ rep.textContent=`OPC ${{Math.round(repOpt)}}s`; rep.style.color='#fbbf24'; }}
  else {{ rep.textContent='SEM REPAROS'; rep.style.color='#94a3b8'; }}
  fill.style.width = `${{Math.max(0,Math.min(100,(s/(lim*1.15))*100))}}%`;
  fill.className = over ? 'fill over' : 'fill';
  fl.textContent = (inPit && st.in_pit_stall) ? 'PARADO NO BOX' : 'PIT ROAD';
  fr.textContent = `LIM ${{Math.round(lim)}}`;
}}
startLoop(renderState, () => box.className='card hidden', 50);
</script></body></html>"""


def _html_delta_bar(api_base: str = "", asset_base: str = "/assets") -> str:
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{_shared_css(asset_base)}
.card {{
  width:100%; height:100%; padding:6px 12px; border-radius:9px;
  background:rgba(12,16,22,0.92); border:1.5px solid #2c394b;
  display:flex; flex-direction:column; justify-content:space-between;
}}
.val {{ font-size:21px; font-weight:700; text-align:center; line-height:1.1; }}
.bar {{ position:relative; height:11px; background:rgba(30,41,59,0.9); border-radius:6px; overflow:hidden; }}
.fill {{ position:absolute; top:0; bottom:0; border-radius:4px; }}
.mid {{ position:absolute; left:50%; top:0; bottom:0; width:2px; background:#f8fafc; transform:translateX(-1px); }}
.ftr {{ display:flex; justify-content:space-between; font-size:10px; color:#cbd5e1; }}
</style></head><body><div id="box" class="card hidden">
  <div class="val" id="val">--.---</div>
  <div class="bar"><div class="fill" id="fill"></div><div class="mid"></div></div>
  <div class="ftr"><span id="best">MELHOR --</span><span id="opt">ÓTIMO --</span></div>
</div><script>
{_shared_js_helpers(api_base, asset_base)}
const box=document.getElementById('box'), val=document.getElementById('val'), fill=document.getElementById('fill'),
      best=document.getElementById('best'), opt=document.getElementById('opt');
function renderState(st) {{
  const live = st.connected && st.is_on_track;
  if (!live && !PREVIEW) {{ box.className='card hidden'; return; }}
  const d = live ? st.delta_best_sec : -0.342;
  const o = live ? st.delta_opt_sec : -0.118;
  const fast = d !== null && d !== undefined && d <= 0;
  const slow = d !== null && d !== undefined && d > 0;
  box.className = 'card visible';
  box.style.borderColor = fast ? '#22c55e' : (slow ? '#ef4444' : '#2c394b');
  val.textContent = (d !== null && d !== undefined) ? `${{d>=0?'+':''}}${{d.toFixed(3)}}s` : '--.---';
  val.style.color = fast ? '#4ade80' : (slow ? '#f87171' : '#94a3b8');
  if (d !== null && d !== undefined) {{
    const mag = Math.min(50, Math.abs(d)/1.5*50);
    fill.style.background = fast ? '#22c55e' : '#ef4444';
    fill.style.width = `${{mag}}%`;
    fill.style.left = fast ? `${{50-mag}}%` : '50%';
  }} else {{ fill.style.width='0%'; }}
  best.textContent = (d !== null && d !== undefined) ? `MELHOR ${{d>=0?'+':''}}${{d.toFixed(3)}}` : 'MELHOR --';
  opt.textContent = (o !== null && o !== undefined) ? `ÓTIMO ${{o>=0?'+':''}}${{o.toFixed(3)}}` : 'ÓTIMO --';
}}
startLoop(renderState, () => box.className='card hidden', 50);
</script></body></html>"""


def _html_mini_fuel(api_base: str = "", asset_base: str = "/assets") -> str:
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{_shared_css(asset_base)}
.card {{
  width:100%; height:100%; padding:8px 12px; border-radius:9px;
  background:rgba(12,16,22,0.92); border:1.5px solid #2b3849;
  display:flex; flex-direction:column; justify-content:space-between;
}}
.row {{ display:grid; grid-template-columns:1fr 1fr 1fr; gap:6px; }}
.k {{ font-size:9px; font-weight:700; color:#8ba0b8; }}
.v {{ font-size:17px; font-weight:700; color:#f8fafc; }}
.c {{ text-align:center; }} .r {{ text-align:right; }}
.ftr {{ border-top:1px solid rgba(45,58,76,0.8); padding-top:4px; display:flex; justify-content:space-between; font-size:10px; }}
</style></head><body><div id="box" class="card hidden">
  <div class="row">
    <div><div class="k">TANQUE</div><div class="v" id="tank">-- L</div></div>
    <div class="c"><div class="k">AUTONOMIA</div><div class="v" id="auto" style="color:#38bdf8">--</div></div>
    <div class="r"><div class="k">MARGEM</div><div class="v" id="marg">--</div></div>
  </div>
  <div class="ftr"><span id="pit" style="font-weight:700;color:#fbbf24">BOX: SEM FUEL</span><span id="avg" style="color:#94a3b8">-- L/v</span></div>
</div><script>
{_shared_js_helpers(api_base, asset_base)}
const box=document.getElementById('box'), tank=document.getElementById('tank'), auto=document.getElementById('auto'),
      marg=document.getElementById('marg'), pit=document.getElementById('pit'), avg=document.getElementById('avg');
function renderState(st) {{
  const live = st.connected && st.is_on_track;
  if (!live && !PREVIEW) {{ box.className='card hidden'; return; }}
  const lvl = live ? (st.fuel_level_l||0) : 18.4;
  const lapsRem = live ? st.fuel_laps_rem : 6.5;
  const sessRem = live ? st.laps_remain : 5;
  const pitFuel = live ? (st.pit_sv_fuel_l||0) : 12.0;
  const avgL = live ? st.fuel_avg_l : 2.85;
  box.className = 'card visible';
  tank.textContent = `${{lvl.toFixed(1)}} L`;
  auto.textContent = (lapsRem !== null && lapsRem !== undefined) ? `${{lapsRem.toFixed(1)}}v` : '--';
  if (lapsRem !== null && sessRem !== null && lapsRem !== undefined && sessRem !== undefined) {{
    const m = lapsRem - sessRem;
    marg.textContent = `${{m>=0?'+':''}}${{m.toFixed(1)}}v`;
    const col = m >= 0.5 ? '#4ade80' : (m >= -1.0 ? '#fbbf24' : '#f87171');
    marg.style.color = col; box.style.borderColor = m >= 0.5 ? '#22c55e' : (m >= -1.0 ? '#f59e0b' : '#ef4444');
  }} else {{ marg.textContent='--'; marg.style.color='#94a3b8'; box.style.borderColor='#2b3849'; }}
  if (pitFuel > 0) {{ pit.textContent=`BOX: +${{Math.round(pitFuel)}} L`; pit.style.color='#fbbf24'; }}
  else {{ pit.textContent='BOX: SEM FUEL'; pit.style.color='#64748b'; }}
  avg.textContent = avgL ? `${{avgL.toFixed(2)}} L/v` : '-- L/v';
}}
startLoop(renderState, () => box.className='card hidden', 200);
</script></body></html>"""


def _html_track_map(api_base: str = "", asset_base: str = "/assets") -> str:
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
{_shared_css(asset_base)}
canvas {{ width:100%; height:100%; display:block; }}
</style></head><body><canvas id="c"></canvas><script>
{_shared_js_helpers(api_base, asset_base)}
const cv = document.getElementById('c'), ctx = cv.getContext('2d');
let trackPts = [], lastTrack = '', isPreset = false, lastFetchTs = 0;
async function ensureMap(trackName) {{
  const now = Date.now();
  const need = trackName !== lastTrack || trackPts.length < 20 || isPreset;
  if (!need || (now - lastFetchTs) < 1500) return;
  lastFetchTs = now;
  lastTrack = trackName || '';
  try {{
    const r = await fetch(`${{API_BASE}}/api/track_map${{PREVIEW ? '?preview=1' : ''}}`, {{cache:'no-store'}});
    if (r.ok) {{
      const d = await r.json();
      if (Array.isArray(d.points) && d.points.length > 20) {{ trackPts = d.points; isPreset = !!d.is_preset; }}
      else {{ trackPts = []; isPreset = false; }}
    }}
  }} catch (_e) {{}}
}}
function samplePt(pts, pct) {{
  const n = pts.length; if (!n) return [0.5, 0.5];
  const f = (((pct % 1) + 1) % 1) * n, i0 = Math.floor(f) % n, i1 = (i0 + 1) % n, t = f - Math.floor(f);
  return [pts[i0][0] + t*(pts[i1][0]-pts[i0][0]), pts[i0][1] + t*(pts[i1][1]-pts[i0][1])];
}}
async function renderState(st) {{
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth || 320, h = cv.clientHeight || 260;
  const rw = Math.round(w*dpr), rh = Math.round(h*dpr);
  if (cv.width !== rw || cv.height !== rh) {{ cv.width = rw; cv.height = rh; }}
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const live = st.connected && st.is_on_track;
  if (!live && !PREVIEW) return;
  await ensureMap(live ? st.track_name : 'Interlagos');
  if (trackPts.length < 20) return;
  const sc = Math.max(0.75, Math.min(1.5, Math.min(w/320, h/250)));
  ctx.fillStyle = 'rgba(14,19,27,0.90)'; ctx.strokeStyle = '#243142'; ctx.lineWidth = 1.2;
  ctx.beginPath(); ctx.roundRect(1, 1, w-2, h-2, 8*sc); ctx.fill(); ctx.stroke();
  const pillH = 24*sc, pad = 14*sc;
  const ms = Math.max(60, Math.min(w-pad*2, h-pad*1.5-pillH-6*sc));
  const ox = (w-ms)/2, oy = pad*0.7 + ((h-pillH-pad*1.6)-ms)/2;
  const mp = pt => [ox + pt[0]*ms, oy + pt[1]*ms];
  ctx.lineCap='round'; ctx.lineJoin='round';
  ctx.beginPath(); trackPts.forEach((pt,i) => {{ const [x,y]=mp(pt); i?ctx.lineTo(x,y):ctx.moveTo(x,y); }}); ctx.closePath();
  ctx.strokeStyle='#0f172a'; ctx.lineWidth=9*sc; ctx.stroke();
  ctx.strokeStyle='#475569'; ctx.lineWidth=5.5*sc; ctx.stroke();
  ctx.strokeStyle='#94a3b8'; ctx.lineWidth=1.6*sc; ctx.stroke();
  const s0=mp(trackPts[0]), s1=mp(trackPts[1]);
  const dx=s1[0]-s0[0], dy=s1[1]-s0[1], dl=Math.hypot(dx,dy)||1, nx=-dy/dl, ny=dx/dl;
  ctx.strokeStyle='#f8fafc'; ctx.lineWidth=2.4*sc;
  ctx.beginPath(); ctx.moveTo(s0[0]-nx*7*sc, s0[1]-ny*7*sc); ctx.lineTo(s0[0]+nx*7*sc, s0[1]+ny*7*sc); ctx.stroke();
  const proj = st.pit_exit_projection || (PREVIEW ? {{exit_lap_dist_pct:0.29, projected_position:6, gap_ahead_sec:2.4, traffic_status:'AR LIMPO'}} : null);
  if (proj && proj.exit_lap_dist_pct !== undefined) {{
    const [gx,gy] = mp(samplePt(trackPts, proj.exit_lap_dist_pct));
    const clean = proj.traffic_status === 'AR LIMPO';
    ctx.save(); ctx.setLineDash([4*sc,3*sc]);
    ctx.strokeStyle = clean ? '#22c55e' : '#f59e0b'; ctx.lineWidth = 1.8*sc;
    ctx.beginPath(); ctx.arc(gx, gy, 8*sc, 0, Math.PI*2); ctx.stroke();
    ctx.restore();
  }}
  (st.relative || []).forEach(r => {{
    if (r.is_player || r.towing || r.dist_pct === undefined || r.dist_pct < 0) return;
    const [rx,ry] = mp(samplePt(trackPts, r.dist_pct));
    ctx.globalAlpha = r.in_pit ? 0.42 : 0.92;
    ctx.fillStyle = r.class_color || '#e2e8f0';
    ctx.beginPath(); ctx.arc(rx, ry, 4.3*sc, 0, Math.PI*2); ctx.fill();
  }});
  ctx.globalAlpha = 1;
  const [px,py] = mp(samplePt(trackPts, live ? (st.player_dist_pct||0) : 0.56));
  ctx.fillStyle = 'rgba(56,189,248,0.32)'; ctx.beginPath(); ctx.arc(px, py, 9.5*sc, 0, Math.PI*2); ctx.fill();
  ctx.fillStyle = '#38bdf8'; ctx.strokeStyle='#fff'; ctx.lineWidth=1.8;
  ctx.beginPath(); ctx.arc(px, py, 5.5*sc, 0, Math.PI*2); ctx.fill(); ctx.stroke();
  const pr = [10*sc, h-pillH-6*sc, w-20*sc, pillH];
  const clean = proj ? proj.traffic_status === 'AR LIMPO' : true;
  ctx.fillStyle = proj ? (clean ? 'rgba(16,40,28,0.92)' : 'rgba(56,36,12,0.92)') : 'rgba(22,30,42,0.9)';
  ctx.strokeStyle = proj ? (clean ? '#22c55e' : '#f59e0b') : '#334155'; ctx.lineWidth = 1.2;
  ctx.beginPath(); ctx.roundRect(pr[0], pr[1], pr[2], pr[3], 6*sc); ctx.fill(); ctx.stroke();
  ctx.fillStyle = proj ? (clean ? '#86efac' : '#fde68a') : '#cbd5e1';
  ctx.font = `700 ${{Math.round(10*sc)}}px 'Google Sans', sans-serif`; ctx.textAlign='center'; ctx.textBaseline='middle';
  let gTxt = '';
  if (proj) {{
    if (proj.traffic_status === 'TRÁFEGO') {{
      const cands = [];
      if (proj.gap_ahead_sec !== null && proj.gap_ahead_sec !== undefined) cands.push([proj.gap_ahead_sec, ` +${{proj.gap_ahead_sec.toFixed(1)}}s`]);
      if (proj.gap_behind_sec !== null && proj.gap_behind_sec !== undefined) cands.push([proj.gap_behind_sec, ` -${{proj.gap_behind_sec.toFixed(1)}}s`]);
      cands.sort((a,b) => a[0]-b[0]);
      if (cands.length && cands[0][0] < 50) gTxt = cands[0][1];
    }} else if (proj.gap_ahead_sec !== null && proj.gap_ahead_sec !== undefined && proj.gap_ahead_sec < 50) {{
      gTxt = ` +${{proj.gap_ahead_sec.toFixed(1)}}s`;
    }}
  }}
  const txt = proj ? `BOX → P${{proj.projected_position}} · ${{proj.traffic_status}}${{gTxt}}` : (st.track_name || 'INTERLAGOS').toUpperCase();
  ctx.fillText(txt, w/2, pr[1]+pr[3]/2);
}}
startLoop(renderState, () => ctx.clearRect(0, 0, cv.width, cv.height), 200);
</script></body></html>"""


_OVERLAY_RENDERERS: dict[str, Callable[[str, str], str]] = {
    "standings": _html_standings,
    "relative": _html_relative,
    "inputs": _html_inputs,
    "spotter": _html_spotter,
    "radar": _html_radar,
    "pit_lane": _html_pit_lane,
    "delta_bar": _html_delta_bar,
    "mini_fuel": _html_mini_fuel,
    "track_map": _html_track_map,
}


def sync_local_obs_files(
    host: str = "127.0.0.1",
    port: int = 4747,
    target_dir: Path | None = None,
) -> dict[str, Path]:
    """Gera arquivos HTML locais (obs/*.html) que auto-conectam no servidor sem precisar atualizar cache no OBS."""
    out_dir = target_dir or OBS_LOCAL_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    api_base = f"http://{host}:{int(port)}"
    paths: dict[str, Path] = {}
    for oid, renderer in _OVERLAY_RENDERERS.items():
        html = renderer(api_base, f"{api_base}/assets")
        fpath = out_dir / f"{oid}.html"
        if not fpath.exists() or fpath.read_text(encoding="utf-8") != html:
            fpath.write_text(html, encoding="utf-8")
        paths[oid] = fpath
    return paths


class OBSOverlayServer:
    """Micro-servidor HTTP local leve (127.0.0.1) para OBS Studio Browser Source."""

    def __init__(
        self,
        get_state: Callable[[], RaceState],
        host: str = "127.0.0.1",
        port: int = 4747,
        local_dir: Path | None = OBS_LOCAL_DIR,
        get_track_points: Callable[[str], list[tuple[float, float]] | None] | None = None,
    ) -> None:
        self._get_state = get_state
        self._get_track_points = get_track_points
        self.host = host
        self.port = int(port)
        self.local_dir = local_dir
        self.preview_mode = False
        self._stopping = False
        self._last_client_ts = 0.0
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self._server is not None and self._thread is not None and self._thread.is_alive()

    def set_preview_mode(self, enabled: bool) -> None:
        self.preview_mode = bool(enabled)

    def get_overlay_url(self, overlay_id: str) -> str:
        return f"http://{self.host}:{self.port}/overlay/{overlay_id}"

    def get_local_overlay_path(self, overlay_id: str) -> Path:
        base = self.local_dir or OBS_LOCAL_DIR
        return base / f"{overlay_id}.html"

    def start(self, sync_files: bool = True) -> bool:
        if self.is_running:
            return True
        self._stopping = False
        if sync_files and self.local_dir is not None:
            try:
                sync_local_obs_files(host=self.host, port=self.port, target_dir=self.local_dir)
            except Exception as exc:
                logger.warning("Nao foi possivel gerar arquivos locais OBS: %s", exc)
        owner = self
        get_state = self._get_state
        port = self.port

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, _format: str, *_args: Any) -> None:
                return

            def _write_cors_headers(self) -> None:
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "*")
                self.send_header("Access-Control-Allow-Private-Network", "true")

            def _send_bytes(self, body: bytes, content_type: str, status: int = HTTPStatus.OK) -> None:
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self._write_cors_headers()
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    return

            def do_OPTIONS(self) -> None:
                try:
                    self.send_response(HTTPStatus.NO_CONTENT)
                    self._write_cors_headers()
                    self.end_headers()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    return

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                path = parsed.path
                if path == "/api/state":
                    owner._last_client_ts = time.monotonic()
                    if owner._stopping:
                        payload = json.dumps(serialize_obs_state(RaceState(connected=False)), ensure_ascii=False).encode("utf-8")
                        self._send_bytes(payload, "application/json; charset=utf-8")
                        return
                    qs = parse_qs(parsed.query)
                    want_preview = owner.preview_mode or qs.get("preview", ["0"])[0] == "1"
                    cur_state = get_state()
                    data = (
                        _build_preview_state()
                        if (want_preview and not cur_state.connected)
                        else serialize_obs_state(cur_state)
                    )
                    payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
                    self._send_bytes(payload, "application/json; charset=utf-8")
                    return
                if path == "/api/track_map":
                    qs = parse_qs(parsed.query)
                    want_preview = owner.preview_mode or qs.get("preview", ["0"])[0] == "1"
                    cur_state = get_state()
                    pts = None
                    is_preset = False
                    if owner._get_track_points is not None and cur_state.connected:
                        pts = owner._get_track_points(cur_state.track_name)
                    if not pts and (want_preview or not cur_state.connected):
                        from src.telemetry.track_map import build_interlagos_preset
                        pts = build_interlagos_preset()
                        is_preset = True
                    body = json.dumps(
                        {"track": cur_state.track_name, "points": pts or [], "is_preset": is_preset},
                        ensure_ascii=False,
                    ).encode("utf-8")
                    self._send_bytes(body, "application/json; charset=utf-8")
                    return
                if path == "/" or path == "/index.html":
                    self._send_bytes(_html_index(port).encode("utf-8"), "text/html; charset=utf-8")
                    return
                if path.startswith("/overlay/"):
                    oid = path[len("/overlay/"):]
                    renderer = _OVERLAY_RENDERERS.get(oid)
                    if renderer is not None:
                        self._send_bytes(renderer("", "/assets").encode("utf-8"), "text/html; charset=utf-8")
                        return
                if path.startswith("/assets/car_logos/"):
                    fname = Path(path).name
                    fpath = (_LOGOS_DIR / fname).resolve()
                    if fpath.parent == _LOGOS_DIR.resolve() and fpath.is_file():
                        self._send_bytes(fpath.read_bytes(), "image/png")
                        return
                if path.startswith("/assets/fonts/"):
                    fname = Path(path).name
                    fpath = (_FONTS_DIR / fname).resolve()
                    if fpath.parent == _FONTS_DIR.resolve() and fpath.is_file():
                        self._send_bytes(fpath.read_bytes(), "font/ttf")
                        return
                self._send_bytes(b"Not Found", "text/plain; charset=utf-8", status=HTTPStatus.NOT_FOUND)

        class _ReusableHTTPServer(ThreadingHTTPServer):
            allow_reuse_address = True

        try:
            self._server = _ReusableHTTPServer((self.host, self.port), _Handler)
            self._server.daemon_threads = True
            self._thread = threading.Thread(target=self._server.serve_forever, name="OBSOverlayServer", daemon=True)
            self._thread.start()
            return True
        except OSError as exc:
            logger.warning("Nao foi possivel iniciar servidor OBS na porta %s: %s", self.port, exc)
            self._server = None
            self._thread = None
            return False

    def stop(self, grace_sec: float = 0.28) -> None:
        self._stopping = True
        if self._server is not None and grace_sec > 0 and (time.monotonic() - self._last_client_ts) < 2.0:
            time.sleep(min(0.4, grace_sec))
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
