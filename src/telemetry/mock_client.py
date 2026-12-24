from __future__ import annotations

from collections import deque
import math
import random
import time

from src.telemetry.base import TelemetryClient
from src.telemetry.irating_calc import compute_live_irating_deltas, compute_rejoin_status, compute_sof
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
)


class MockTelemetryClient(TelemetryClient):
    """Simulador de telemetria offline para testar regras, audio, pit e IA sem o iRacing aberto."""

    def __init__(
        self,
        track_name: str = "Autodromo Jose Carlos Pace (Interlagos)",
        car_name: str = "Ferrari 296 GT3",
        base_lap_time_sec: float = 93.5,
        speed_multiplier: float = 6.0,
        initial_fuel_l: float = 22.0,
        fuel_per_lap_l: float = 2.85,
        seed: int | None = 42,
    ) -> None:
        self._track_name = track_name
        self._car_name = car_name
        self._base_lap_time = base_lap_time_sec
        self._speed_multiplier = max(0.5, speed_multiplier)
        self._fuel_max_l = 100.0
        self._initial_fuel_l = initial_fuel_l
        self._fuel_per_lap_l = fuel_per_lap_l
        self._rng = random.Random(seed)

        self._connected = False
        self._last_tick = 0.0
        self._sim_elapsed_sec = 0.0
        self._session_duration_sec = 45 * 60.0

        self._current_lap = 1
        self._laps_completed = 0
        self._lap_dist_pct = 0.0
        self._lap_elapsed_sec = 0.0
        self._last_lap_time: float | None = None
        self._best_lap_time: float | None = None
        self._recent_laps: deque[float] = deque(maxlen=10)

        self._fuel_l = initial_fuel_l
        self._lap_fuel_history: deque[float] = deque(maxlen=5)
        self._last_lap_fuel_used: float | None = None

        self._incidents = 0
        self._stint_laps = 1
        self._pit_stops = 0
        self._rival_ahead_in_pit_until = 0.0
        self._pit_sv_flags: int = 0x01 | 0x02 | 0x04 | 0x08 | 0x20
        self._pit_sv_fuel_l: float = 0.0

        self._rivals_seed = [
            {"idx": 1, "name": "Will Weiser", "num": "00", "pos": 1, "start": 1, "gap": 7.4, "best": base_lap_time_sec - 0.65, "ir": 3820, "lic": ("A", "A 4.9"), "cc": "US", "comp": "S", "car": "Porsche 911 GT3 R"},
            {"idx": 2, "name": "Juan Vallarta", "num": "711", "pos": 2, "start": 3, "gap": 5.2, "best": base_lap_time_sec - 0.42, "ir": 2440, "lic": ("C", "C 2.3"), "cc": "US", "comp": "S", "car": "McLaren 720S GT3 EVO"},
            {"idx": 3, "name": "Diogo Moscato", "num": "54", "pos": 3, "start": 2, "gap": 1.45, "best": base_lap_time_sec - 0.15, "ir": 2120, "lic": ("C", "C 3.6"), "cc": "BR", "comp": "S", "car": "Lamborghini Huracan GT3 EVO2"},
            {"idx": 5, "name": "Daniel Eisenbach", "num": "3", "pos": 5, "start": 8, "gap": -0.95, "best": base_lap_time_sec + 0.12, "ir": 1840, "lic": ("A", "A 2.0"), "cc": "DE", "comp": "S", "car": "BMW M4 GT3"},
            {"idx": 6, "name": "Alberto Moreno", "num": "83", "pos": 6, "start": 4, "gap": -2.4, "best": base_lap_time_sec + 0.25, "ir": 2810, "lic": ("A", "A 3.3"), "cc": "ES", "comp": "S", "car": "Mercedes-AMG GT3 2020"},
            {"idx": 7, "name": "Adam Heideman", "num": "6", "pos": 7, "start": 11, "gap": -4.1, "best": base_lap_time_sec + 0.35, "ir": 1240, "lic": ("D", "D 2.5"), "cc": "US", "comp": "H", "car": "Ford Mustang GT3"},
            {"idx": 8, "name": "Ryan Honeycutt", "num": "59", "pos": 8, "start": 6, "gap": -6.3, "best": base_lap_time_sec + 0.48, "ir": 1520, "lic": ("B", "B 2.2"), "cc": "US", "comp": "S", "car": "Chevrolet Corvette Z06 GT3.R"},
            {"idx": 9, "name": "Ben Goyette", "num": "36", "pos": 9, "start": 10, "gap": -8.7, "best": base_lap_time_sec + 0.62, "ir": 3180, "lic": ("A", "A 4.9"), "cc": "CA", "comp": "S", "car": "Aston Martin Vantage GT3"},
            {"idx": 10, "name": "Lucas Rossi", "num": "19", "pos": 10, "start": 7, "gap": -11.5, "best": base_lap_time_sec + 0.78, "ir": 1950, "lic": ("B", "B 3.1"), "cc": "IT", "comp": "M", "car": "Ferrari 296 GT3"},
            {"idx": 11, "name": "Kenji Sato", "num": "22", "pos": 11, "start": 12, "gap": -14.2, "best": base_lap_time_sec + 0.91, "ir": 2250, "lic": ("B", "B 4.1"), "cc": "JP", "comp": "M", "car": "Audi R8 LMS EVO II"},
            {"idx": 12, "name": "Oliver Smith", "num": "87", "pos": 12, "start": 9, "gap": -18.8, "best": base_lap_time_sec + 1.15, "ir": 1680, "lic": ("A", "A 4.5"), "cc": "GB", "comp": "S", "car": "McLaren 720S GT3 EVO"},
        ]
        self._player_name = "Erick Silva"
        self._player_num = "44"
        self._player_irating = 2350
        self._player_lic = ("B", "B 3.4")
        self._player_cc = "BR"
        self._player_start_pos = 7
        self.simulate_rejoin_event = False
        self.simulate_spotter_lr: int | None = None
        self._pit_sv_tire_compound: int | None = 0

    @property
    def is_connected(self) -> bool:
        return self._connected

    def connect(self) -> bool:
        self._connected = True
        self._last_tick = time.monotonic()
        return True

    def disconnect(self) -> None:
        self._connected = False

    def apply_mock_pit_command(self, mode_name: str, value: int = 0) -> None:
        """Simula fielmente o comportamento do Black Box de pit do iRacing (PitSvFlags/PitSvFuel)."""
        m = mode_name.lower()
        if m == "clear":
            self._pit_sv_flags = 0
            self._pit_sv_fuel_l = 0.0
        elif m == "clear_tires":
            self._pit_sv_flags &= ~(0x01 | 0x02 | 0x04 | 0x08)
        elif m == "clear_fuel":
            self._pit_sv_flags &= ~0x10
            self._pit_sv_fuel_l = 0.0
        elif m == "fuel":
            if value > 0:
                self._pit_sv_flags |= 0x10
                self._pit_sv_fuel_l = float(value)
            else:
                self._pit_sv_flags &= ~0x10
                self._pit_sv_fuel_l = 0.0
        elif m == "lf":
            self._pit_sv_flags |= 0x01
        elif m == "rf":
            self._pit_sv_flags |= 0x02
        elif m == "lr":
            self._pit_sv_flags |= 0x04
        elif m == "rr":
            self._pit_sv_flags |= 0x08
        elif m == "ws":
            self._pit_sv_flags |= 0x20
        elif m == "fr":
            self._pit_sv_flags |= 0x40
        elif m == "tc":
            self._pit_sv_tire_compound = int(value)

    def _advance_simulation(self) -> None:
        now = time.monotonic()
        dt_real = max(0.0, min(now - self._last_tick, 0.25))
        self._last_tick = now
        dt_sim = dt_real * self._speed_multiplier

        self._sim_elapsed_sec += dt_sim
        self._lap_elapsed_sec += dt_sim

        lap_progress_delta = dt_sim / self._base_lap_time
        self._lap_dist_pct += lap_progress_delta
        fuel_burned = self._fuel_per_lap_l * lap_progress_delta * (0.97 + 0.06 * math.sin(self._sim_elapsed_sec * 0.2))
        self._fuel_l = max(0.0, self._fuel_l - fuel_burned)

        if self._lap_dist_pct >= 1.0:
            self._lap_dist_pct -= 1.0
            lap_noise = self._rng.uniform(-0.45, 0.55)
            tire_deg = max(0, self._stint_laps - 5) * 0.12
            lap_time = self._base_lap_time + lap_noise + tire_deg

            self._last_lap_time = lap_time
            self._recent_laps.append(lap_time)
            if self._best_lap_time is None or lap_time < self._best_lap_time:
                self._best_lap_time = lap_time

            used_this_lap = self._fuel_per_lap_l * self._rng.uniform(0.97, 1.03)
            self._last_lap_fuel_used = used_this_lap
            self._lap_fuel_history.append(used_this_lap)

            self._laps_completed += 1
            self._current_lap += 1
            self._stint_laps += 1
            self._lap_elapsed_sec = self._lap_dist_pct * self._base_lap_time

            if self._current_lap == 3 and self._incidents == 0:
                self._incidents += 1
            if self._current_lap == 4 and self._rival_ahead_in_pit_until == 0.0:
                self._rival_ahead_in_pit_until = self._sim_elapsed_sec + 32.0

            if self._fuel_l < 0.8:
                self._fuel_l = self._initial_fuel_l
                self._stint_laps = 1
                self._pit_stops += 1

    def read_state(self) -> RaceState:
        if not self._connected:
            self.connect()

        self._advance_simulation()

        avg_fuel = (
            sum(self._lap_fuel_history) / len(self._lap_fuel_history)
            if self._lap_fuel_history
            else self._fuel_per_lap_l
        )
        laps_remaining = self._fuel_l / avg_fuel if avg_fuel > 0 else 0.0
        fuel_use_hr = avg_fuel * (3600.0 / self._base_lap_time)

        rain_phase = max(0.0, (self._sim_elapsed_sec - 240.0) / 180.0)
        precip_pct = min(45.0, rain_phase * 35.0)
        if precip_pct < 2.0:
            wetness = TrackWetness.DRY
        elif precip_pct < 15.0:
            wetness = TrackWetness.VERY_LIGHTLY_WET
        elif precip_pct < 30.0:
            wetness = TrackWetness.LIGHTLY_WET
        else:
            wetness = TrackWetness.MODERATELY_WET

        track_temp = 34.5 - min(5.0, rain_phase * 3.5)

        # Velocidade e ABS simulados conforme setor da volta
        phase = self._lap_dist_pct * 2.0 * math.pi
        speed_kph = 185.0 + 75.0 * math.sin(phase * 3.0)
        brake_abs = math.sin(phase * 3.0) < -0.92
        gear = max(1, min(6, int(speed_kph / 42.0)))
        rpm = 5200.0 + (speed_kph % 42.0) * 65.0

        delta_best = 0.25 * math.sin(self._sim_elapsed_sec * 0.15) if self._best_lap_time else None
        delta_opt = (delta_best + 0.18) if delta_best is not None else None
        delta_sess = (delta_best + 0.35) if delta_best is not None else None

        rivals: list[RivalInfo] = []
        rival_ahead_pitting = self._sim_elapsed_sec < self._rival_ahead_in_pit_until
        leader_gap_base = 7.4  # distancia do P1 ao player (P4)
        for r in self._rivals_seed:
            in_pit = rival_ahead_pitting and r["pos"] == 3
            gap_drift = 0.12 * math.sin(self._sim_elapsed_sec * 0.08 + r["idx"])
            gap_to_player = r["gap"] + gap_drift
            gap_to_leader = max(0.0, leader_gap_base - gap_to_player)
            rivals.append(
                RivalInfo(
                    car_idx=r["idx"],
                    driver_name=r["name"],
                    car_number=r["num"],
                    position=r["pos"],
                    class_position=r["pos"],
                    start_position=r["start"],
                    pos_delta=r["start"] - r["pos"],
                    lap_dist_pct=(self._lap_dist_pct + (gap_to_player / self._base_lap_time)) % 1.0,
                    on_pit_road=in_pit,
                    last_lap_time_sec=r["best"] + 0.2,
                    best_lap_time_sec=r["best"],
                    gap_to_player_sec=gap_to_player,
                    gap_to_leader_sec=0.0 if r["pos"] == 1 else gap_to_leader,
                    irating=r["ir"],
                    is_player=False,
                    country_code=r["cc"],
                    license_letter=r["lic"][0],
                    license_str=r["lic"][1],
                    car_class_id=1,
                    car_class_name="GT3 Class",
                    car_class_color="#ffffff",
                    car_screen_name=r["car"],
                    lap=self._current_lap,
                    laps_completed=self._laps_completed,
                    stint_laps=self._stint_laps,
                    tire_compound="W" if precip_pct >= 20.0 else r["comp"],
                    is_towing=(r["pos"] == 12 and self._current_lap >= 2),
                    has_meatball=(r["pos"] == 7 and self._current_lap >= 2),
                )
            )

        player_entry = RivalInfo(
            car_idx=4,
            driver_name=self._player_name,
            car_number=self._player_num,
            position=4,
            class_position=4,
            start_position=self._player_start_pos,
            pos_delta=self._player_start_pos - 4,
            lap_dist_pct=self._lap_dist_pct,
            on_pit_road=False,
            last_lap_time_sec=self._last_lap_time,
            best_lap_time_sec=self._best_lap_time,
            gap_to_player_sec=0.0,
            gap_to_leader_sec=leader_gap_base,
            irating=self._player_irating,
            is_player=True,
            country_code=self._player_cc,
            license_letter=self._player_lic[0],
            license_str=self._player_lic[1],
            car_class_id=1,
            car_class_name="GT3 Class",
            car_class_color="#ffffff",
            car_screen_name=self._car_name,
            lap=self._current_lap,
            laps_completed=self._laps_completed,
            stint_laps=self._stint_laps,
            tire_compound="W" if precip_pct >= 20.0 else "S",
        )

        standings = sorted(rivals + [player_entry], key=lambda x: x.position)
        triples = [(e.car_idx, e.position, e.irating or 0) for e in standings if e.irating]
        deltas = compute_live_irating_deltas(triples)
        for i, entry in enumerate(standings):
            entry.irating_delta = deltas.get(entry.car_idx)
            if i == 0:
                entry.interval_sec = 0.0
            else:
                prev = standings[i - 1]
                if entry.gap_to_leader_sec is not None and prev.gap_to_leader_sec is not None:
                    entry.interval_sec = max(0.0, entry.gap_to_leader_sec - prev.gap_to_leader_sec)

        sof = compute_sof([e.irating for e in standings if e.irating])

        relative: list[RivalInfo] = []
        for entry in standings:
            rel_gap = entry.gap_to_player_sec if entry.gap_to_player_sec is not None else 0.0
            lap_rel = -1 if entry.position == 12 else 0
            relative.append(
                RivalInfo(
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
            )
        relative.sort(key=lambda x: -(x.gap_to_player_sec if x.gap_to_player_sec is not None else -9999.0))

        rival_ahead = next((r for r in rivals if r.position == 3), None)
        rival_behind = next((r for r in rivals if r.position == 5), None)

        time_remain = max(0.0, self._session_duration_sec - self._sim_elapsed_sec)
        laps_remain = int(time_remain // self._base_lap_time) + 1

        active_flags = ["green"]
        raw_flags = 0x00000004
        if self._current_lap == 2 and 0.35 <= self._lap_dist_pct <= 0.55:
            active_flags = ["yellow"]
            raw_flags = 0x00000008

        # Spotter + Rejoin em modo mock
        if self.simulate_spotter_lr is not None:
            car_lr = self.simulate_spotter_lr
        elif 0.72 <= self._lap_dist_pct <= 0.80:
            car_lr = 3  # Car Right breve para visualizacao em mock
        else:
            car_lr = 1  # Clear

        track_surface = TrackSurface.OFF_TRACK if self.simulate_rejoin_event else TrackSurface.ON_TRACK
        eff_speed = 8.0 if self.simulate_rejoin_event else speed_kph
        rejoin_active, rejoin_gap, rejoin_cnt, rejoin_status = compute_rejoin_status(
            player_lap_dist_pct=self._lap_dist_pct,
            player_speed_kph=eff_speed,
            player_off_track=(track_surface == TrackSurface.OFF_TRACK),
            player_on_pit_road=False,
            player_in_world=True,
            other_cars=[(r.lap_dist_pct, r.on_pit_road, 1.0) for r in rivals],
            ref_lap_time_sec=self._base_lap_time,
        )

        return RaceState(
            timestamp_sec=time.time(),
            source="mock",
            connected=True,
            is_on_track=True,
            session_type="Race",
            session_environment="mock",
            is_official=False,
            subsession_id=0,
            track_name=self._track_name,
            car_name=self._car_name,
            player_car_idx=4,
            player_position=4,
            total_cars=len(standings),
            session_time_remain_sec=time_remain,
            session_laps_remain=laps_remain,
            session_flags=raw_flags,
            active_flags=active_flags,
            speed_kph=eff_speed,
            gear=gear,
            rpm=rpm,
            rpm_redline=8200.0,
            rpm_shift=7600.0,
            sof=sof,
            player_irating=self._player_irating,
            player_irating_delta=player_entry.irating_delta,
            player_license_str=self._player_lic[1],
            player_country_code=self._player_cc,
            car_left_right=car_lr,
            rejoin_active=rejoin_active,
            rejoin_gap_sec=rejoin_gap,
            rejoin_cars_approaching=rejoin_cnt,
            rejoin_status=rejoin_status,
            fuel=FuelState(
                level_l=self._fuel_l,
                level_pct=self._fuel_l / self._fuel_max_l,
                use_per_hour_l=fuel_use_hr,
                avg_per_lap_l=avg_fuel,
                last_lap_used_l=self._last_lap_fuel_used,
                laps_remaining=laps_remaining,
                max_capacity_l=self._fuel_max_l,
            ),
            timing=TimingState(
                current_lap=self._current_lap,
                laps_completed=self._laps_completed,
                lap_dist_pct=self._lap_dist_pct,
                current_lap_time_sec=self._lap_elapsed_sec,
                last_lap_time_sec=self._last_lap_time,
                best_lap_time_sec=self._best_lap_time,
                delta_to_best_sec=delta_best,
                delta_to_optimal_sec=delta_opt,
                delta_to_session_best_sec=delta_sess,
                recent_lap_times_sec=list(self._recent_laps),
            ),
            incidents=IncidentState(
                my_incident_count=self._incidents,
                incident_limit=17,
                track_surface=track_surface,
                brake_abs_active=brake_abs,
            ),
            weather=TrackWeatherState(
                track_temp_c=track_temp,
                air_temp_c=24.0,
                track_wetness=wetness,
                precipitation_pct=precip_pct,
                wind_vel_kph=14.0,
                wind_dir_deg=45.0,
                track_rubber_state="Borracha média",
                skies_label="Parcialmente nublado",
            ),
            pit=PitState(
                on_pit_road=False,
                in_pit_stall=False,
                stint_laps=self._stint_laps,
                pit_stops_count=self._pit_stops,
                fast_repairs_remaining=1,
                pit_sv_flags=self._pit_sv_flags,
                pit_sv_fuel_l=self._pit_sv_fuel_l,
                pit_sv_tire_compound=self._pit_sv_tire_compound,
                pit_speed_limit_kph=60.0,
                pit_limiter_on=False,
            ),
            inputs=DriverInputState(
                throttle=max(0.0, min(1.0, 0.5 + 0.5 * math.sin(phase * 3.0 + 0.4))),
                brake=max(0.0, min(1.0, -math.sin(phase * 3.0))) if math.sin(phase * 3.0) < -0.5 else 0.0,
                clutch=0.0,
                steering_rad=0.45 * math.cos(phase * 3.0),
            ),
            diagnostics=CarDiagnosticsState(
                water_temp_c=round(88.5 + 3.0 * math.sin(self._sim_elapsed_sec * 0.05), 1),
                oil_temp_c=round(96.0 + 4.0 * math.sin(self._sim_elapsed_sec * 0.04), 1),
                brake_bias_pct=54.2,
                tc_level=4.0,
                tc2_level=2.0,
                abs_level=5.0,
                pit_repair_left_sec=0.0,
                pit_opt_repair_left_sec=0.0,
                engine_warnings=0,
                engine_warning_labels=[],
            ),
            tires=TiresState(
                fl=TireCornerState(
                    cold_pressure_bar=1.52,
                    last_pit_temp_c=91.0 if self._pit_stops > 0 else None,
                    last_pit_wear_pct=max(55.0, 92.0 - self._stint_laps * 3.0) if self._pit_stops > 0 else None,
                ),
                fr=TireCornerState(
                    cold_pressure_bar=1.52,
                    last_pit_temp_c=93.0 if self._pit_stops > 0 else None,
                    last_pit_wear_pct=max(52.0, 90.0 - self._stint_laps * 3.0) if self._pit_stops > 0 else None,
                ),
                rl=TireCornerState(
                    cold_pressure_bar=1.55,
                    last_pit_temp_c=88.0 if self._pit_stops > 0 else None,
                    last_pit_wear_pct=max(58.0, 94.0 - self._stint_laps * 2.5) if self._pit_stops > 0 else None,
                ),
                rr=TireCornerState(
                    cold_pressure_bar=1.55,
                    last_pit_temp_c=89.0 if self._pit_stops > 0 else None,
                    last_pit_wear_pct=max(57.0, 93.0 - self._stint_laps * 2.5) if self._pit_stops > 0 else None,
                ),
                compound_label="W" if precip_pct >= 20.0 else "D",
                has_pit_measurement=self._pit_stops > 0,
            ),
            rival_ahead=rival_ahead,
            rival_behind=rival_behind,
            rivals=rivals,
            standings=standings,
            relative=relative,
        )
