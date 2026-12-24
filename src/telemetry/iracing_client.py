from __future__ import annotations

from collections import deque
import math
import re
import time
from typing import Any

from src.telemetry.base import TelemetryClient
from src.telemetry.irating_calc import (
    compute_live_irating_deltas,
    compute_rejoin_status,
    compute_sof,
    parse_license_compact,
    resolve_country_iso,
)
from src.telemetry.state import (
    CarDiagnosticsState,
    DriverInputState,
    FuelState,
    IncidentState,
    PitState,
    RaceState,
    RivalInfo,
    TimingState,
    TireCornerState,
    TiresState,
    TrackSurface,
    TrackWeatherState,
    TrackWetness,
    decode_engine_warnings,
    decode_session_flags,
)

try:
    import irsdk  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - opcional quando rodando apenas em modo mock
    irsdk = None


def parse_pit_speed_limit_kph(raw: Any) -> float | None:
    """Converte WeekendInfo.TrackPitSpeedLimit (ex.: '60.00 kph', '45.00 mph', 60) para km/h."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return round(val, 1) if 10.0 <= val <= 200.0 else None
    text = str(raw).strip().lower()
    if not text:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)", text)
    if not m:
        return None
    val = float(m.group(1))
    if "mph" in text or "mi/h" in text:
        val *= 1.60934
    elif "m/s" in text:
        val *= 3.6
    return round(val, 1) if 10.0 <= val <= 200.0 else None


class IRacingClient(TelemetryClient):
    """Wrapper seguro e somente-leitura para a SDK oficial do iRacing (pyirsdk).

    Utiliza exclusivamente memoria compartilhada oficial da SDK do iRacing,
    sem leitura de memoria privada ou injecao de processo.
    """

    def __init__(
        self,
        reconnect_interval_sec: float = 2.0,
        fuel_avg_window_laps: int = 5,
    ) -> None:
        self._reconnect_interval_sec = reconnect_interval_sec
        self._fuel_avg_window_laps = max(1, fuel_avg_window_laps)
        self._ir: Any = irsdk.IRSDK() if irsdk is not None else None
        self._connected: bool = False
        self._last_connect_attempt: float = 0.0
        self._last_session_tick: int | None = None
        self._last_tick_change_at: float = 0.0
        self._stale_tick_timeout_sec: float = 2.0

        self._last_session_info_update: int = -1
        self._last_session_num: int = -1
        self._drivers_by_idx: dict[int, dict[str, Any]] = {}
        self._track_name: str = "Unknown"
        self._car_name: str = "Unknown"
        self._session_type: str = "Unknown"
        self._session_environment: str = "offline"
        self._is_official: bool = False
        self._subsession_id: int = 0
        self._incident_limit: int | None = None
        self._fuel_max_l: float | None = None
        self._pit_speed_limit_kph: float | None = None
        self._track_rubber_state: str | None = None
        self._rpm_redline: float = 8200.0
        self._rpm_shift: float = 7600.0
        self._start_pos_by_idx: dict[int, int] = {}
        self._car_stint_laps: dict[int, int] = {}
        self._car_last_lap: dict[int, int] = {}
        self._car_was_in_pit: dict[int, bool] = {}
        self._car_out_lap: dict[int, bool] = {}

        self._last_lap_seen: int = -1
        self._last_player_dist_pct: float = 0.0
        self._lap_start_fuel_l: float | None = None
        self._lap_fuel_history: deque[float] = deque(maxlen=self._fuel_avg_window_laps)
        self._last_lap_fuel_used: float | None = None
        self._last_recorded_lap_time: float | None = None
        self._recent_lap_times: deque[float] = deque(maxlen=10)
        self._stint_laps: int = 0
        self._pit_stops_count: int = 0
        self._was_on_pit_road: bool = False
        self._was_in_pit_stall: bool = False

    @property
    def is_connected(self) -> bool:
        return self._connected and self._ir is not None and bool(self._ir.is_initialized and self._ir.is_connected)

    @property
    def raw_sdk(self) -> Any:
        """Exposicao controlada da instancia pyirsdk para o PitController."""
        return self._ir

    def connect(self) -> bool:
        if irsdk is None or self._ir is None:
            self._connected = False
            return False

        now = time.monotonic()
        if not self._connected and (now - self._last_connect_attempt) < self._reconnect_interval_sec:
            return False

        self._last_connect_attempt = now
        if self._ir.is_initialized and self._ir.is_connected:
            self._connected = True
            return True

        # Fecha mapeamento antigo antes de tentar nova conexao para evitar leitura stale
        if self._ir.is_initialized:
            self._ir.shutdown()

        if self._ir.startup() and self._ir.is_initialized and self._ir.is_connected:
            self._connected = True
            self._last_session_tick = None
            self._last_tick_change_at = now
            self._reset_session_tracking()
            return True

        self._connected = False
        return False

    def _mark_disconnected(self) -> None:
        if self._ir is not None and self._ir.is_initialized:
            try:
                self._ir.shutdown()
            except Exception:
                pass
        self._connected = False
        self._last_session_tick = None
        self._last_tick_change_at = 0.0
        self._reset_session_tracking()

    def disconnect(self) -> None:
        self._mark_disconnected()

    def _reset_session_tracking(self) -> None:
        self._last_session_info_update = -1
        self._last_session_num = -1
        self._pit_speed_limit_kph = None
        self._track_rubber_state = None
        self._drivers_by_idx.clear()
        self._start_pos_by_idx.clear()
        self._car_stint_laps.clear()
        self._car_last_lap.clear()
        self._car_was_in_pit.clear()
        self._car_out_lap.clear()
        self._last_lap_seen = -1
        self._last_player_dist_pct = 0.0
        self._lap_start_fuel_l = None
        self._lap_fuel_history.clear()
        self._last_lap_fuel_used = None
        self._last_recorded_lap_time = None
        self._recent_lap_times.clear()
        self._stint_laps = 0
        self._pit_stops_count = 0
        self._was_on_pit_road = False
        self._was_in_pit_stall = False

    def _get(self, key: str, default: Any = None) -> Any:
        if self._ir is None:
            return default
        try:
            value = self._ir[key]
            return default if value is None else value
        except (KeyError, TypeError):
            return default

    def _refresh_session_yaml_if_needed(self) -> None:
        if self._ir is None:
            return

        session_num = int(self._get("SessionNum", 0) or 0)
        session_num_changed = session_num != self._last_session_num
        update_id = self._ir.get_session_info_update_by_key("DriverInfo")
        if (
            not session_num_changed
            and update_id is not None
            and update_id == self._last_session_info_update
            and self._drivers_by_idx
        ):
            return

        if session_num_changed and self._last_session_num != -1:
            self._start_pos_by_idx.clear()
            self._last_lap_seen = -1
            self._last_player_dist_pct = 0.0
            self._stint_laps = 0
            self._pit_stops_count = 0
            self._lap_fuel_history.clear()
            self._lap_start_fuel_l = None
        self._last_session_num = session_num

        driver_info = self._get("DriverInfo") or {}
        weekend_info = self._get("WeekendInfo") or {}
        session_info = self._get("SessionInfo") or {}

        self._track_name = str(weekend_info.get("TrackDisplayName") or weekend_info.get("TrackName") or "Unknown")
        self._pit_speed_limit_kph = parse_pit_speed_limit_kph(weekend_info.get("TrackPitSpeedLimit"))
        raw_rubber = (weekend_info.get("WeekendOptions") or {}).get("TrackRubberState") or None
        self._track_rubber_state = str(raw_rubber).strip() if raw_rubber else None

        subsession_id = int(weekend_info.get("SubSessionID") or 0)
        official_flag = int(weekend_info.get("Official") or 0)
        self._subsession_id = subsession_id
        self._is_official = bool(subsession_id > 0 and official_flag == 1)
        if subsession_id > 0:
            self._session_environment = "online_official" if official_flag == 1 else "online_unofficial"
        else:
            self._session_environment = "offline"

        inc_limit = weekend_info.get("WeekendOptions", {}).get("IncidentLimit")
        if isinstance(inc_limit, (int, float)) and inc_limit > 0:
            self._incident_limit = int(inc_limit)
        else:
            self._incident_limit = None

        fuel_max = driver_info.get("DriverCarFuelMaxLtr")
        self._fuel_max_l = float(fuel_max) if isinstance(fuel_max, (int, float)) and fuel_max > 0 else None
        redline = driver_info.get("DriverCarRedLine")
        if isinstance(redline, (int, float)) and redline > 1000:
            self._rpm_redline = float(redline)
        shift_rpm = driver_info.get("DriverCarSLShiftRPM") or driver_info.get("DriverCarSLBlinkRPM")
        if isinstance(shift_rpm, (int, float)) and shift_rpm > 1000:
            self._rpm_shift = float(shift_rpm)
        else:
            self._rpm_shift = self._rpm_redline * 0.93

        player_idx = int(driver_info.get("DriverCarIdx", -1))
        self._drivers_by_idx.clear()
        for drv in driver_info.get("Drivers", []) or []:
            idx = drv.get("CarIdx")
            if idx is None:
                continue
            idx_int = int(idx)
            lic_letter, lic_compact = parse_license_compact(
                drv.get("LicString"),
                drv.get("LicSubLevel"),
            )
            raw_cls_col = drv.get("CarClassColor")
            cls_color = "#ffffff"
            if isinstance(raw_cls_col, int) and raw_cls_col > 0:
                cls_color = f"#{raw_cls_col & 0xFFFFFF:06x}"
            elif isinstance(raw_cls_col, str) and raw_cls_col.strip():
                c_str = raw_cls_col.strip().replace("0x", "#")
                if not c_str.startswith("#"):
                    c_str = f"#{c_str}"
                if len(c_str) == 7:
                    cls_color = c_str
            self._drivers_by_idx[idx_int] = {
                "name": str(drv.get("UserName") or f"Car #{drv.get('CarNumber', idx_int)}"),
                "number": str(drv.get("CarNumber") or ""),
                "irating": int(drv["IRating"]) if isinstance(drv.get("IRating"), (int, float)) and drv["IRating"] > 0 else None,
                "license_letter": lic_letter,
                "license_str": lic_compact,
                "country_code": resolve_country_iso(drv.get("FlairName"), drv.get("ClubName")),
                "car_name": str(drv.get("CarScreenName") or drv.get("CarPath") or "Unknown"),
                "car_class_id": int(drv.get("CarClassID") or 0),
                "car_class_name": str(drv.get("CarClassShortName") or drv.get("CarScreenName") or "Class"),
                "car_class_color": cls_color,
                "is_spectator": bool(drv.get("IsSpectator", 0)),
                "is_pace_car": bool(drv.get("CarIsPaceCar", 0)),
            }
            if idx_int == player_idx:
                self._car_name = self._drivers_by_idx[idx_int]["car_name"]

        sessions = session_info.get("Sessions") or []
        session_num = int(self._get("SessionNum", 0) or 0)
        if 0 <= session_num < len(sessions):
            cur_sess = sessions[session_num]
            self._session_type = str(cur_sess.get("SessionType") or "Unknown")
            sess_rubber = cur_sess.get("SessionTrackRubberState")
            if sess_rubber:
                self._track_rubber_state = str(sess_rubber).strip()
            grid_list = cur_sess.get("ResultsPositions") or []
            if grid_list and not self._start_pos_by_idx:
                for row in grid_list:
                    c_idx = row.get("CarIdx")
                    c_pos = row.get("Position")
                    if c_idx is not None and c_pos is not None and int(c_pos) > 0:
                        self._start_pos_by_idx[int(c_idx)] = int(c_pos)

        if update_id is not None:
            self._last_session_info_update = update_id

    def _update_lap_and_fuel_metrics(
        self,
        current_lap: int,
        fuel_level_l: float,
        last_lap_time: float | None,
        on_pit_road: bool,
        in_pit_stall: bool,
        lap_dist_pct: float = 0.0,
    ) -> None:
        if in_pit_stall and not self._was_in_pit_stall:
            self._pit_stops_count += 1
            self._stint_laps = 0
            self._lap_start_fuel_l = fuel_level_l

        # No iRacing, LapLastLapTime pode atualizar 1-2 ticks apos o incremento de Lap
        if (
            last_lap_time is not None
            and last_lap_time > 5.0
            and (
                self._last_recorded_lap_time is None
                or abs(last_lap_time - self._last_recorded_lap_time) > 0.001
            )
        ):
            self._last_recorded_lap_time = last_lap_time
            self._recent_lap_times.append(last_lap_time)

        wrapped_finish = (
            self._last_lap_seen != -1
            and current_lap == self._last_lap_seen
            and self._last_player_dist_pct > 0.85
            and 0.0 <= lap_dist_pct < 0.15
        )

        if self._last_lap_seen == -1:
            self._last_lap_seen = current_lap
            self._lap_start_fuel_l = fuel_level_l
        elif current_lap > self._last_lap_seen or wrapped_finish:
            if self._lap_start_fuel_l is not None and not self._was_on_pit_road and not on_pit_road:
                used = self._lap_start_fuel_l - fuel_level_l
                if 0.05 < used < 25.0:
                    self._last_lap_fuel_used = used
                    self._lap_fuel_history.append(used)

            self._stint_laps += 1
            self._last_lap_seen = current_lap
            self._lap_start_fuel_l = fuel_level_l
        elif current_lap < self._last_lap_seen:
            self._last_lap_seen = current_lap
            self._lap_start_fuel_l = fuel_level_l
            self._stint_laps = 0

        self._last_player_dist_pct = lap_dist_pct
        self._was_on_pit_road = on_pit_road
        self._was_in_pit_stall = in_pit_stall

    def _build_field(
        self,
        player_idx: int,
        player_pos: int,
        player_lap: int,
        player_dist: float,
        ref_lap_time: float,
    ) -> tuple[
        list[RivalInfo],
        list[RivalInfo],
        list[RivalInfo],
        RivalInfo | None,
        RivalInfo | None,
        int,
        int | None,
        int | None,
        str,
        str,
        int,
    ]:
        positions = self._get("CarIdxPosition") or []
        class_positions = self._get("CarIdxClassPosition") or []
        lap_dist = self._get("CarIdxLapDistPct") or []
        laps_arr = self._get("CarIdxLap") or []
        laps_comp_arr = self._get("CarIdxLapCompleted") or []
        on_pit = self._get("CarIdxOnPitRoad") or []
        trk_surf = self._get("CarIdxTrackSurface") or []
        last_laps = self._get("CarIdxLastLapTime") or []
        best_laps = self._get("CarIdxBestLapTime") or []
        f2_times = self._get("CarIdxF2Time") or []
        compounds = self._get("CarIdxTireCompound") or []
        car_flags = self._get("CarIdxSessionFlags") or []

        player_f2: float | None = None
        if 0 <= player_idx < len(f2_times) and isinstance(f2_times[player_idx], (int, float)):
            player_f2 = float(f2_times[player_idx])

        all_entries: list[RivalInfo] = []
        player_class_id = int(self._drivers_by_idx.get(player_idx, {}).get("car_class_id", 0))

        for idx, meta in self._drivers_by_idx.items():
            if meta["is_spectator"] or meta["is_pace_car"]:
                continue
            if idx >= len(positions):
                continue

            pos = int(positions[idx] or 0)
            cpos = int(class_positions[idx] or 0) if idx < len(class_positions) else pos
            dist = float(lap_dist[idx]) if idx < len(lap_dist) and lap_dist[idx] is not None else -1.0
            lap_v = int(laps_arr[idx]) if idx < len(laps_arr) and laps_arr[idx] is not None else 0
            lap_c = int(laps_comp_arr[idx]) if idx < len(laps_comp_arr) and laps_comp_arr[idx] is not None else 0
            in_pit = bool(on_pit[idx]) if idx < len(on_pit) else False
            surf = int(trk_surf[idx]) if idx < len(trk_surf) and trk_surf[idx] is not None else -1
            l_time = float(last_laps[idx]) if idx < len(last_laps) and last_laps[idx] and last_laps[idx] > 0 else None
            b_time = float(best_laps[idx]) if idx < len(best_laps) and best_laps[idx] and best_laps[idx] > 0 else None
            c_flg = int(car_flags[idx]) if idx < len(car_flags) and car_flags[idx] is not None else 0

            prev_pit = self._car_was_in_pit.get(idx, False)
            prev_lap = self._car_last_lap.get(idx, lap_v)
            if in_pit and not prev_pit:
                self._car_stint_laps[idx] = 0
                self._car_out_lap[idx] = True
            elif lap_v > prev_lap:
                self._car_stint_laps[idx] = self._car_stint_laps.get(idx, 0) + 1
                if not in_pit:
                    self._car_out_lap[idx] = False
            elif idx not in self._car_stint_laps:
                self._car_stint_laps[idx] = max(1, lap_v)
            self._car_was_in_pit[idx] = in_pit
            self._car_last_lap[idx] = lap_v

            if pos > 0 and idx not in self._start_pos_by_idx:
                self._start_pos_by_idx[idx] = pos
            start_pos = self._start_pos_by_idx.get(idx, pos)
            pos_delta = (start_pos - pos) if (start_pos > 0 and pos > 0) else 0

            f2_sec: float | None = None
            if idx < len(f2_times) and isinstance(f2_times[idx], (int, float)) and float(f2_times[idx]) >= 0:
                f2_sec = float(f2_times[idx])

            gap_to_player: float | None = None
            if idx == player_idx:
                gap_to_player = 0.0
            elif player_f2 is not None and f2_sec is not None and player_f2 >= 0:
                gap_to_player = player_f2 - f2_sec

            raw_comp = int(compounds[idx]) if idx < len(compounds) and compounds[idx] is not None else -1
            comp_map = {0: "D", 1: "W", 2: "S", 3: "M", 4: "H"}
            comp_lbl = comp_map.get(raw_comp, "D")

            is_towing = (surf == -1 and pos > 0 and lap_v > 0)
            has_meatball = bool(c_flg & 0x00100000)

            all_entries.append(
                RivalInfo(
                    car_idx=idx,
                    driver_name=meta["name"],
                    car_number=meta["number"],
                    position=pos,
                    lap_dist_pct=dist,
                    on_pit_road=in_pit,
                    last_lap_time_sec=l_time,
                    best_lap_time_sec=b_time,
                    gap_to_player_sec=gap_to_player,
                    irating=meta["irating"],
                    is_player=(idx == player_idx),
                    class_position=cpos if cpos > 0 else pos,
                    start_position=start_pos,
                    pos_delta=pos_delta,
                    country_code=meta["country_code"],
                    license_letter=meta["license_letter"],
                    license_str=meta["license_str"],
                    car_class_id=meta["car_class_id"],
                    car_class_name=meta["car_class_name"],
                    car_class_color=meta["car_class_color"],
                    car_screen_name=meta["car_name"],
                    gap_to_leader_sec=f2_sec,
                    lap=lap_v,
                    laps_completed=lap_c,
                    stint_laps=max(1, self._car_stint_laps.get(idx, 1)),
                    tire_compound=comp_lbl,
                    is_towing=is_towing,
                    has_meatball=has_meatball,
                    out_lap=self._car_out_lap.get(idx, False),
                )
            )

        # Calcula ±iR por classe (Elo par-a-par) e SOF da classe do piloto
        by_class: dict[int, list[RivalInfo]] = {}
        for entry in all_entries:
            by_class.setdefault(entry.car_class_id, []).append(entry)

        ir_deltas: dict[int, int] = {}
        for cls_entries in by_class.values():
            triples = [
                (e.car_idx, e.class_position or e.position, e.irating)
                for e in cls_entries
                if (e.class_position or e.position) > 0 and e.irating
            ]
            ir_deltas.update(compute_live_irating_deltas(triples))

        for entry in all_entries:
            if entry.car_idx in ir_deltas:
                entry.irating_delta = ir_deltas[entry.car_idx]

        sof_pool = by_class.get(player_class_id) or all_entries
        sof = compute_sof([e.irating for e in sof_pool if e.irating])

        standings = [e for e in all_entries if e.position > 0]
        standings.sort(key=lambda r: (r.position, r.car_idx))

        for i, entry in enumerate(standings):
            if i == 0:
                entry.interval_sec = 0.0
            else:
                prev = standings[i - 1]
                if entry.gap_to_leader_sec is not None and prev.gap_to_leader_sec is not None:
                    entry.interval_sec = max(0.0, entry.gap_to_leader_sec - prev.gap_to_leader_sec)

        rivals = [e for e in standings if not e.is_player]
        rival_ahead = next((r for r in rivals if r.position == player_pos - 1), None) if player_pos > 1 else None
        rival_behind = next((r for r in rivals if r.position == player_pos + 1), None) if player_pos > 0 else None

        relative: list[RivalInfo] = []
        est_lap = max(40.0, float(ref_lap_time or 90.0))
        player_total_dist = float(max(0, player_lap)) + max(0.0, player_dist)
        for entry in all_entries:
            if entry.lap_dist_pct < 0.0:
                continue
            if entry.is_player:
                rel_gap = 0.0
                lap_rel = 0
            else:
                # Diferenca circular em [-0.5, +0.5]: positivo = a frente na pista, negativo = atras
                raw_diff = (entry.lap_dist_pct - player_dist + 0.5) % 1.0 - 0.5
                rel_gap = raw_diff * est_lap
                car_total_dist = float(max(0, entry.lap)) + entry.lap_dist_pct
                lap_diff = car_total_dist - player_total_dist
                if lap_diff >= 0.75:
                    lap_rel = 1
                elif lap_diff <= -0.75:
                    lap_rel = -1
                else:
                    lap_rel = 0
            rel_copy = RivalInfo(
                car_idx=entry.car_idx,
                driver_name=entry.driver_name,
                car_number=entry.car_number,
                position=entry.position,
                lap_dist_pct=entry.lap_dist_pct,
                on_pit_road=entry.on_pit_road,
                last_lap_time_sec=entry.last_lap_time_sec,
                best_lap_time_sec=entry.best_lap_time_sec,
                gap_to_player_sec=rel_gap,
                irating=entry.irating,
                is_player=entry.is_player,
                class_position=entry.class_position,
                start_position=entry.start_position,
                pos_delta=entry.pos_delta,
                country_code=entry.country_code,
                license_letter=entry.license_letter,
                license_str=entry.license_str,
                irating_delta=entry.irating_delta,
                car_class_id=entry.car_class_id,
                car_class_name=entry.car_class_name,
                car_class_color=entry.car_class_color,
                car_screen_name=entry.car_screen_name,
                gap_to_leader_sec=entry.gap_to_leader_sec,
                interval_sec=entry.interval_sec,
                lap=entry.lap,
                laps_completed=entry.laps_completed,
                stint_laps=entry.stint_laps,
                tire_compound=entry.tire_compound,
                is_towing=entry.is_towing,
                has_meatball=entry.has_meatball,
                out_lap=entry.out_lap,
                lap_rel=lap_rel,
            )
            relative.append(rel_copy)

        relative.sort(key=lambda r: -(r.gap_to_player_sec if r.gap_to_player_sec is not None else -9999.0))

        player_entry = next((e for e in all_entries if e.is_player), None)
        p_ir = player_entry.irating if player_entry else None
        p_ir_d = player_entry.irating_delta if player_entry else None
        p_lic = player_entry.license_str if player_entry else "R 2.5"
        p_cc = player_entry.country_code if player_entry else "BR"

        return (
            rivals,
            standings,
            relative,
            rival_ahead,
            rival_behind,
            sof,
            p_ir,
            p_ir_d,
            p_lic,
            p_cc,
            len(all_entries),
        )

    def read_state(self) -> RaceState:
        if not self.is_connected:
            if self._connected or (self._ir is not None and self._ir.is_initialized):
                self._mark_disconnected()
            if not self.connect():
                return RaceState(timestamp_sec=time.time(), source="iracing", connected=False, is_on_track=False)

        assert self._ir is not None
        self._ir.freeze_var_buffer_latest()

        if not (self._ir.is_initialized and self._ir.is_connected):
            self._mark_disconnected()
            return RaceState(timestamp_sec=time.time(), source="iracing", connected=False, is_on_track=False)

        # Heartbeat via SessionTick (avanca a 60 Hz com o simulador aberto; congela ao fechar o executavel)
        now_mono = time.monotonic()
        raw_tick = self._get("SessionTick")
        if isinstance(raw_tick, (int, float)):
            tick_val = int(raw_tick)
            if self._last_session_tick is None or tick_val != self._last_session_tick:
                self._last_session_tick = tick_val
                self._last_tick_change_at = now_mono
            elif (now_mono - self._last_tick_change_at) >= self._stale_tick_timeout_sec:
                self._mark_disconnected()
                return RaceState(timestamp_sec=time.time(), source="iracing", connected=False, is_on_track=False)

        self._refresh_session_yaml_if_needed()

        player_idx = int(self._get("PlayerCarIdx", -1))
        positions = self._get("CarIdxPosition") or []
        player_pos = int(positions[player_idx]) if 0 <= player_idx < len(positions) and positions[player_idx] else 0

        fuel_level = float(self._get("FuelLevel", 0.0))
        fuel_pct = float(self._get("FuelLevelPct", 0.0))
        fuel_use_hr = float(self._get("FuelUsePerHour", 0.0))

        current_lap = int(self._get("Lap", 0))
        laps_completed = int(self._get("LapCompleted", 0))
        lap_dist_pct = float(self._get("LapDistPct", 0.0))
        cur_lap_time = float(self._get("LapCurrentLapTime", 0.0))

        raw_last = float(self._get("LapLastLapTime", -1.0))
        last_lap_time = raw_last if raw_last > 0 else None
        raw_best = float(self._get("LapBestLapTime", -1.0))
        best_lap_time = raw_best if raw_best > 0 else None

        delta_best_ok = bool(self._get("LapDeltaToBestLap_OK", False))
        delta_best = float(self._get("LapDeltaToBestLap", 0.0)) if delta_best_ok else None

        delta_opt_ok = bool(self._get("LapDeltaToOptimalLap_OK", False))
        delta_opt = float(self._get("LapDeltaToOptimalLap", 0.0)) if delta_opt_ok else None

        delta_sess_ok = bool(self._get("LapDeltaToSessionBestLap_OK", False))
        delta_sess = float(self._get("LapDeltaToSessionBestLap", 0.0)) if delta_sess_ok else None

        on_pit_road = bool(self._get("OnPitRoad", False))
        in_pit_stall = bool(self._get("PlayerCarInPitStall", False))

        self._update_lap_and_fuel_metrics(
            current_lap=current_lap,
            fuel_level_l=fuel_level,
            last_lap_time=last_lap_time,
            on_pit_road=on_pit_road,
            in_pit_stall=in_pit_stall,
            lap_dist_pct=lap_dist_pct,
        )

        avg_fuel_per_lap: float | None = None
        if self._lap_fuel_history:
            avg_fuel_per_lap = sum(self._lap_fuel_history) / len(self._lap_fuel_history)
        elif fuel_use_hr > 0 and (best_lap_time or last_lap_time):
            ref_lap = last_lap_time or best_lap_time or 90.0
            avg_fuel_per_lap = fuel_use_hr * (ref_lap / 3600.0)

        laps_remaining = (fuel_level / avg_fuel_per_lap) if (avg_fuel_per_lap and avg_fuel_per_lap > 0) else None

        ref_lap_time = last_lap_time or best_lap_time or 90.0
        (
            rivals,
            standings,
            relative,
            rival_ahead,
            rival_behind,
            sof,
            p_ir,
            p_ir_d,
            p_lic,
            p_cc,
            registered_cars,
        ) = self._build_field(player_idx, player_pos, current_lap, lap_dist_pct, ref_lap_time)

        raw_time_remain = float(self._get("SessionTimeRemain", -1.0))
        time_remain = raw_time_remain if 0 <= raw_time_remain < 604800 else None
        raw_laps_remain = int(self._get("SessionLapsRemainEx", -1))
        laps_remain = raw_laps_remain if 0 <= raw_laps_remain < 32767 else None

        speed_mps = float(self._get("Speed", 0.0))
        speed_kph = speed_mps * 3.6
        raw_flags = int(self._get("SessionFlags", 0))
        raw_eng_warn = int(self._get("EngineWarnings", 0))
        raw_pit_lim = self._get("dcPitSpeedLimiter")
        pit_limiter_on = bool(raw_eng_warn & 0x10) or bool(raw_pit_lim)
        car_left_right = int(self._get("CarLeftRight", 0) or 0)
        track_surface = TrackSurface.from_raw(self._get("PlayerTrackSurface"))

        # Rejoin Helper (ativo quando fora da pista ou parado/muito lento na pista)
        other_cars_for_rejoin = [(r.lap_dist_pct, r.on_pit_road, 1.0) for r in relative if not r.is_player]
        rejoin_active, rejoin_gap, rejoin_cnt, rejoin_status = compute_rejoin_status(
            player_lap_dist_pct=lap_dist_pct,
            player_speed_kph=speed_kph,
            player_off_track=(track_surface == TrackSurface.OFF_TRACK),
            player_on_pit_road=(on_pit_road or in_pit_stall),
            player_in_world=(track_surface != TrackSurface.NOT_IN_WORLD),
            other_cars=other_cars_for_rejoin,
            ref_lap_time_sec=ref_lap_time,
        )

        def _opt_float(key: str, min_val: float = -1e9, max_val: float = 1e9) -> float | None:
            v = self._get(key)
            if isinstance(v, (int, float)) and min_val < float(v) < max_val:
                return float(v)
            return None

        def _read_tire(prefix: str) -> TireCornerState:
            cold_kpa = _opt_float(f"{prefix}coldPressure", min_val=10.0, max_val=600.0)
            cold_bar = round(cold_kpa / 100.0, 2) if cold_kpa is not None else None
            temp_cm = _opt_float(f"{prefix}tempCM", min_val=5.0, max_val=220.0)
            wear_m = _opt_float(f"{prefix}wearM", min_val=0.0, max_val=1.01)
            wear_pct = round(wear_m * 100.0, 1) if wear_m is not None else None
            return TireCornerState(
                cold_pressure_bar=cold_bar,
                last_pit_temp_c=round(temp_cm, 1) if temp_cm is not None else None,
                last_pit_wear_pct=wear_pct,
            )

        tire_fl = _read_tire("LF")
        tire_fr = _read_tire("RF")
        tire_rl = _read_tire("LR")
        tire_rr = _read_tire("RR")
        has_pit_meas = any(t.last_pit_wear_pct is not None or t.last_pit_temp_c is not None for t in (tire_fl, tire_fr, tire_rl, tire_rr))
        raw_compound = int(self._get("PlayerTireCompound", 0))
        compound_label = "W" if raw_compound == 1 else "D"

        diagnostics = CarDiagnosticsState(
            water_temp_c=_opt_float("WaterTemp", min_val=5.0, max_val=200.0),
            oil_temp_c=_opt_float("OilTemp", min_val=5.0, max_val=220.0),
            brake_bias_pct=_opt_float("dcBrakeBias", min_val=1.0, max_val=99.0),
            tc_level=_opt_float("dcTractionControl", min_val=-0.1, max_val=50.0),
            tc2_level=_opt_float("dcTractionControl2", min_val=-0.1, max_val=50.0),
            abs_level=_opt_float("dcABS", min_val=-0.1, max_val=50.0),
            ers_battery_pct=(
                round(max(0.0, min(100.0, float(ers_raw) * 100.0)), 1)
                if isinstance((ers_raw := self._get("EnergyERSBatteryPct")), (int, float)) and 0.0 <= float(ers_raw) <= 1.05
                else None
            ),
            drs_status=(
                int(float(drs_raw))
                if isinstance((drs_raw := self._get("DRS_Status")), (int, float))
                and math.isfinite(float(drs_raw))
                and int(float(drs_raw)) >= 0
                else None
            ),
            p2p_remaining=(
                int(float(p2p_raw))
                if isinstance((p2p_raw := self._get("P2P_Count")), (int, float))
                and math.isfinite(float(p2p_raw))
                and int(float(p2p_raw)) >= 0
                else None
            ),
            p2p_active=(
                isinstance((p2p_st := self._get("P2P_Status", 0)), (int, float, bool))
                and math.isfinite(float(p2p_st))
                and int(float(p2p_st)) > 0
            ),
            pit_repair_left_sec=max(0.0, float(self._get("PitRepairLeft", 0.0))),
            pit_opt_repair_left_sec=max(0.0, float(self._get("PitOptRepairLeft", 0.0))),
            engine_warnings=raw_eng_warn,
            engine_warning_labels=decode_engine_warnings(raw_eng_warn),
        )
        wind_mps = _opt_float("WindVel", min_val=-0.1, max_val=80.0)
        wind_rad = _opt_float("WindDir", min_val=-10.0, max_val=10.0)
        wind_deg = round((math.degrees(wind_rad) % 360.0), 1) if wind_rad is not None else None
        raw_skies = self._get("Skies")
        skies_label = (
            {0: "Céu limpo", 1: "Parcialmente nublado", 2: "Nublado", 3: "Encoberto"}.get(int(float(raw_skies)))
            if isinstance(raw_skies, (int, float)) and math.isfinite(float(raw_skies))
            else None
        )
        tires = TiresState(
            fl=tire_fl,
            fr=tire_fr,
            rl=tire_rl,
            rr=tire_rr,
            compound_label=compound_label,
            has_pit_measurement=has_pit_meas,
        )

        return RaceState(
            timestamp_sec=time.time(),
            source="iracing",
            connected=True,
            is_on_track=bool(self._get("IsOnTrack", False)) or bool(self._get("IsOnTrackCar", False)),
            session_type=self._session_type,
            session_environment=self._session_environment,
            is_official=self._is_official,
            subsession_id=self._subsession_id,
            track_name=self._track_name,
            car_name=self._car_name,
            player_car_idx=player_idx,
            player_position=player_pos,
            total_cars=max(registered_cars, len(rivals) + (1 if player_pos > 0 else 0)),
            session_time_remain_sec=time_remain,
            session_laps_remain=laps_remain,
            session_flags=raw_flags,
            active_flags=decode_session_flags(raw_flags),
            speed_kph=speed_kph,
            velocity_x=float(self._get("VelocityX", 0.0) or 0.0),
            velocity_y=float(self._get("VelocityY", 0.0) or 0.0),
            yaw_rad=float(self._get("Yaw", 0.0) or 0.0),
            gear=int(self._get("Gear", 0)),
            rpm=float(self._get("RPM", 0.0)),
            rpm_redline=self._rpm_redline,
            rpm_shift=self._rpm_shift,
            sof=sof,
            player_irating=p_ir,
            player_irating_delta=p_ir_d,
            player_license_str=p_lic,
            player_country_code=p_cc,
            car_left_right=car_left_right,
            rejoin_active=rejoin_active,
            rejoin_gap_sec=rejoin_gap,
            rejoin_cars_approaching=rejoin_cnt,
            rejoin_status=rejoin_status,
            fuel=FuelState(
                level_l=fuel_level,
                level_pct=fuel_pct,
                use_per_hour_l=fuel_use_hr,
                avg_per_lap_l=avg_fuel_per_lap,
                last_lap_used_l=self._last_lap_fuel_used,
                laps_remaining=laps_remaining,
                max_capacity_l=self._fuel_max_l,
            ),
            timing=TimingState(
                current_lap=current_lap,
                laps_completed=laps_completed,
                lap_dist_pct=lap_dist_pct,
                current_lap_time_sec=cur_lap_time,
                last_lap_time_sec=last_lap_time,
                best_lap_time_sec=best_lap_time,
                delta_to_best_sec=delta_best,
                delta_to_optimal_sec=delta_opt,
                delta_to_session_best_sec=delta_sess,
                recent_lap_times_sec=list(self._recent_lap_times),
            ),
            incidents=IncidentState(
                my_incident_count=int(self._get("PlayerCarMyIncidentCount", 0)),
                incident_limit=self._incident_limit,
                track_surface=track_surface,
                brake_abs_active=bool(self._get("BrakeABSactive", False)),
            ),
            weather=TrackWeatherState(
                track_temp_c=float(self._get("TrackTempCrew", 0.0)),
                air_temp_c=float(self._get("AirTemp", 0.0)),
                track_wetness=TrackWetness.from_raw(self._get("TrackWetness")),
                precipitation_pct=float(self._get("Precipitation", 0.0)) * 100.0,
                wind_vel_kph=round(wind_mps * 3.6, 1) if wind_mps is not None else None,
                wind_dir_deg=wind_deg,
                track_rubber_state=self._track_rubber_state,
                skies_label=skies_label,
            ),
            pit=PitState(
                on_pit_road=on_pit_road,
                in_pit_stall=in_pit_stall,
                stint_laps=self._stint_laps,
                pit_stops_count=self._pit_stops_count,
                fast_repairs_remaining=int(self._get("FastRepairAvailable", 0)),
                pit_sv_flags=int(self._get("PitSvFlags", 0)),
                pit_sv_fuel_l=float(self._get("PitSvFuel", 0.0)),
                pit_sv_tire_compound=(
                    int(self._get("PitSvTireCompound", -1))
                    if int(self._get("PitSvTireCompound", -1)) >= 0
                    else None
                ),
                pit_speed_limit_kph=self._pit_speed_limit_kph,
                pit_limiter_on=pit_limiter_on,
            ),
            inputs=DriverInputState(
                throttle=max(0.0, min(1.0, float(self._get("Throttle", 0.0)))),
                brake=max(0.0, min(1.0, float(self._get("Brake", 0.0)))),
                # Na SDK do iRacing, Clutch=1.0 significa solta e 0.0 pressionada -> invertemos para 0..1 pressionada
                clutch=max(0.0, min(1.0, 1.0 - float(self._get("Clutch", 1.0)))),
                steering_rad=float(self._get("SteeringWheelAngle", 0.0)),
            ),
            diagnostics=diagnostics,
            tires=tires,
            rival_ahead=rival_ahead,
            rival_behind=rival_behind,
            rivals=rivals,
            standings=standings,
            relative=relative,
        )
