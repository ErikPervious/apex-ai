from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any


class TrackSurface(IntEnum):
    """Mapeamento oficial do irsdk_TrkLoc."""

    NOT_IN_WORLD = -1
    OFF_TRACK = 0
    IN_PIT_STALL = 1
    APPROACHING_PITS = 2
    ON_TRACK = 3

    @classmethod
    def from_raw(cls, value: int | None) -> TrackSurface:
        if value is None:
            return cls.NOT_IN_WORLD
        try:
            return cls(int(value))
        except ValueError:
            return cls.NOT_IN_WORLD

    @property
    def label_pt(self) -> str:
        labels = {
            TrackSurface.NOT_IN_WORLD: "Fora do carro",
            TrackSurface.OFF_TRACK: "Fora da pista",
            TrackSurface.IN_PIT_STALL: "Box (parado)",
            TrackSurface.APPROACHING_PITS: "Pit road",
            TrackSurface.ON_TRACK: "Na pista",
        }
        return labels[self]


class TrackWetness(IntEnum):
    """Mapeamento oficial do irsdk_TrackWetness."""

    UNKNOWN = 0
    DRY = 1
    MOSTLY_DRY = 2
    VERY_LIGHTLY_WET = 3
    LIGHTLY_WET = 4
    MODERATELY_WET = 5
    VERY_WET = 6
    EXTREMELY_WET = 7

    @classmethod
    def from_raw(cls, value: int | None) -> TrackWetness:
        if value is None:
            return cls.UNKNOWN
        try:
            return cls(int(value))
        except ValueError:
            return cls.UNKNOWN

    @property
    def label_pt(self) -> str:
        labels = {
            TrackWetness.UNKNOWN: "Desconhecida",
            TrackWetness.DRY: "Seca",
            TrackWetness.MOSTLY_DRY: "Quase seca",
            TrackWetness.VERY_LIGHTLY_WET: "Umidade leve",
            TrackWetness.LIGHTLY_WET: "Levemente molhada",
            TrackWetness.MODERATELY_WET: "Molhada",
            TrackWetness.VERY_WET: "Muito molhada",
            TrackWetness.EXTREMELY_WET: "Encharcada",
        }
        return labels[self]


@dataclass(slots=True)
class FuelState:
    level_l: float = 0.0
    level_pct: float = 0.0
    use_per_hour_l: float = 0.0
    avg_per_lap_l: float | None = None
    last_lap_used_l: float | None = None
    laps_remaining: float | None = None
    max_capacity_l: float | None = None


@dataclass(slots=True)
class TimingState:
    current_lap: int = 0
    laps_completed: int = 0
    lap_dist_pct: float = 0.0
    current_lap_time_sec: float = 0.0
    last_lap_time_sec: float | None = None
    best_lap_time_sec: float | None = None
    delta_to_best_sec: float | None = None
    delta_to_optimal_sec: float | None = None
    delta_to_session_best_sec: float | None = None
    recent_lap_times_sec: list[float] = field(default_factory=list)


@dataclass(slots=True)
class IncidentState:
    my_incident_count: int = 0
    incident_limit: int | None = None
    track_surface: TrackSurface = TrackSurface.NOT_IN_WORLD
    brake_abs_active: bool = False


@dataclass(slots=True)
class TrackWeatherState:
    track_temp_c: float = 0.0
    air_temp_c: float = 0.0
    track_wetness: TrackWetness = TrackWetness.UNKNOWN
    precipitation_pct: float = 0.0
    wind_vel_kph: float | None = None
    wind_dir_deg: float | None = None
    track_rubber_state: str | None = None
    skies_label: str | None = None


@dataclass(slots=True)
class PitState:
    on_pit_road: bool = False
    in_pit_stall: bool = False
    stint_laps: int = 0
    pit_stops_count: int = 0
    fast_repairs_remaining: int = 0
    pit_sv_flags: int = 0
    pit_sv_fuel_l: float = 0.0
    pit_sv_tire_compound: int | None = None  # 0=Dry/Soft, 1=Wet/Medium (conforme carro)
    pit_speed_limit_kph: float | None = None
    pit_limiter_on: bool = False


@dataclass(slots=True)
class DriverInputState:
    """Inputs reais do piloto expostos pela SDK oficial (somente leitura)."""

    throttle: float = 0.0        # 0.0 .. 1.0
    brake: float = 0.0           # 0.0 .. 1.0
    clutch: float = 0.0          # 0.0 .. 1.0 (1.0 = pressionada)
    steering_rad: float = 0.0    # radianos


@dataclass(slots=True)
class CarDiagnosticsState:
    """Telemetria real de diagnostico exposta pela SDK oficial do iRacing."""

    water_temp_c: float | None = None
    oil_temp_c: float | None = None
    brake_bias_pct: float | None = None
    tc_level: float | None = None
    tc2_level: float | None = None
    abs_level: float | None = None
    ers_battery_pct: float | None = None
    drs_status: int | None = None
    p2p_remaining: int | None = None
    p2p_active: bool = False
    pit_repair_left_sec: float = 0.0
    pit_opt_repair_left_sec: float = 0.0
    engine_warnings: int = 0
    engine_warning_labels: list[str] = field(default_factory=list)


@dataclass(slots=True)
class TireCornerState:
    """Dados reais da SDK para um pneu (temp/desgaste atualizam apos parada nos boxes)."""

    cold_pressure_bar: float | None = None
    last_pit_temp_c: float | None = None
    last_pit_wear_pct: float | None = None


@dataclass(slots=True)
class TiresState:
    fl: TireCornerState = field(default_factory=TireCornerState)
    fr: TireCornerState = field(default_factory=TireCornerState)
    rl: TireCornerState = field(default_factory=TireCornerState)
    rr: TireCornerState = field(default_factory=TireCornerState)
    compound_label: str = "D"  # D=Dry, W=Wet (ou composto reportado)
    has_pit_measurement: bool = False


@dataclass(slots=True)
class RivalInfo:
    car_idx: int
    driver_name: str
    car_number: str
    position: int
    lap_dist_pct: float
    on_pit_road: bool
    last_lap_time_sec: float | None = None
    best_lap_time_sec: float | None = None
    gap_to_player_sec: float | None = None
    irating: int | None = None
    is_player: bool = False
    class_position: int = 0
    start_position: int = 0
    pos_delta: int = 0
    country_code: str = "IR"
    license_letter: str = "R"
    license_str: str = "R 2.5"
    irating_delta: int | None = None
    car_class_id: int = 0
    car_class_name: str = ""
    car_class_color: str = "#ffffff"
    car_screen_name: str = ""
    gap_to_leader_sec: float | None = None
    interval_sec: float | None = None
    lap: int = 0
    laps_completed: int = 0
    stint_laps: int = 1
    tire_compound: str = "D"  # S, M, H, W, D
    is_towing: bool = False
    has_meatball: bool = False
    out_lap: bool = False
    lap_rel: int = 0  # -1 = retardatario, 0 = mesma volta, +1 = volta a frente


@dataclass(slots=True)
class RaceState:
    timestamp_sec: float = 0.0
    source: str = "disconnected"  # "iracing" | "mock" | "disconnected"
    connected: bool = False
    is_on_track: bool = False
    session_type: str = "Unknown"
    session_environment: str = "offline"  # "online_official" | "online_unofficial" | "offline" | "mock"
    is_official: bool = False
    subsession_id: int = 0
    track_name: str = "Unknown"
    car_name: str = "Unknown"
    player_car_idx: int = -1
    player_position: int = 0
    total_cars: int = 0
    session_time_remain_sec: float | None = None
    session_laps_remain: int | None = None
    session_flags: int = 0
    active_flags: list[str] = field(default_factory=list)
    speed_kph: float = 0.0
    velocity_x: float = 0.0
    velocity_y: float = 0.0
    yaw_rad: float = 0.0
    gear: int = 0
    rpm: float = 0.0
    rpm_redline: float = 8200.0
    rpm_shift: float = 7600.0
    pit_exit_projection: dict[str, Any] | None = None

    # Dados oficiais de Rating / Split / Spotter / Rejoin
    sof: int = 0
    player_irating: int | None = None
    player_irating_delta: int | None = None
    player_license_str: str = "R 2.5"
    player_country_code: str = "BR"
    car_left_right: int = 0  # 0=Off, 1=Clear, 2=Left, 3=Right, 4=Both, 5=2Left, 6=2Right
    rejoin_active: bool = False
    rejoin_gap_sec: float | None = None
    rejoin_cars_approaching: int = 0
    rejoin_status: str = "inactive"  # "inactive" | "clear" | "caution" | "hold"

    fuel: FuelState = field(default_factory=FuelState)
    timing: TimingState = field(default_factory=TimingState)
    incidents: IncidentState = field(default_factory=IncidentState)
    weather: TrackWeatherState = field(default_factory=TrackWeatherState)
    pit: PitState = field(default_factory=PitState)
    inputs: DriverInputState = field(default_factory=DriverInputState)
    diagnostics: CarDiagnosticsState = field(default_factory=CarDiagnosticsState)
    tires: TiresState = field(default_factory=TiresState)

    rival_ahead: RivalInfo | None = None
    rival_behind: RivalInfo | None = None
    rivals: list[RivalInfo] = field(default_factory=list)
    standings: list[RivalInfo] = field(default_factory=list)
    relative: list[RivalInfo] = field(default_factory=list)

    def to_ai_snapshot(self) -> dict[str, Any]:
        """Retorna um JSON compacto com o contexto completo da corrida para o Estrategista IA."""
        def _fmt_rival(r: RivalInfo | None) -> dict[str, Any] | None:
            if r is None:
                return None
            return {
                "pos": r.position,
                "car_ref": f"P{r.position} (#{r.car_number})" if r.car_number else f"P{r.position}",
                "driver": r.driver_name,
                "car_model": r.car_screen_name or None,
                "country": r.country_code,
                "gap_sec": round(r.gap_to_player_sec, 2) if r.gap_to_player_sec is not None else None,
                "gap_leader_sec": round(r.gap_to_leader_sec, 2) if r.gap_to_leader_sec is not None else None,
                "last_lap": format_lap_time(r.last_lap_time_sec) if r.last_lap_time_sec else None,
                "best_lap": format_lap_time(r.best_lap_time_sec) if r.best_lap_time_sec else None,
                "in_pit": r.on_pit_road,
                "license": r.license_str,
                "irating": r.irating,
                "irating_delta": r.irating_delta,
                "pos_delta": r.pos_delta,
            }

        player_entry = next((e for e in self.standings if e.is_player), None)
        leader_entry = self.standings[0] if self.standings else None
        top3 = [
            {
                "pos": e.position,
                "driver": e.driver_name,
                "car_model": e.car_screen_name or None,
                "gap_leader_sec": round(e.gap_to_leader_sec, 2) if e.gap_to_leader_sec is not None else 0.0,
                "last_lap": format_lap_time(e.last_lap_time_sec) if e.last_lap_time_sec else None,
                "in_pit": e.on_pit_road,
            }
            for e in self.standings[:3]
        ]

        ahead_pack = [
            {
                "pos": e.position,
                "driver": e.driver_name,
                "car_model": e.car_screen_name or None,
                "gap_sec": round(e.gap_to_player_sec, 2) if e.gap_to_player_sec is not None else None,
                "last_lap": format_lap_time(e.last_lap_time_sec) if e.last_lap_time_sec else None,
                "in_pit": e.on_pit_road,
            }
            for e in self.standings
            if not e.is_player and self.player_position > 0 and 0 < (self.player_position - e.position) <= 5
        ]

        rel_traffic = [
            {
                "pos": r.position,
                "car_model": r.car_screen_name or None,
                "rel_gap_sec": round(r.gap_to_player_sec, 2) if r.gap_to_player_sec is not None else None,
                "lap_rel": "volta_a_frente" if r.lap_rel > 0 else ("retardatario" if r.lap_rel < 0 else "mesma_volta"),
            }
            for r in self.relative
            if not r.is_player and r.gap_to_player_sec is not None and abs(r.gap_to_player_sec) <= 4.0
        ][:4]

        return {
            "session": {
                "type": self.session_type,
                "environment": self.session_environment,
                "official": self.is_official,
                "is_on_track": self.is_on_track,
                "track": self.track_name,
                "car": self.car_name,
                "pos": self.player_position,
                "start_pos": player_entry.start_position if player_entry else None,
                "pos_delta": player_entry.pos_delta if player_entry else 0,
                "gap_to_leader_sec": round(player_entry.gap_to_leader_sec, 2)
                if (player_entry and player_entry.gap_to_leader_sec is not None)
                else None,
                "total_cars": self.total_cars,
                "sof": self.sof if self.sof > 0 else None,
                "player_irating": self.player_irating,
                "player_irating_delta_est": self.player_irating_delta,
                "player_license": self.player_license_str,
                "time_remain_sec": round(self.session_time_remain_sec, 1)
                if self.session_time_remain_sec is not None
                else None,
                "laps_remain": self.session_laps_remain,
                "flags": self.active_flags,
            },
            "top3": top3,
            "ahead_pack": ahead_pack,
            "leader": {
                "driver": leader_entry.driver_name,
                "car_model": leader_entry.car_screen_name or None,
                "last_lap": format_lap_time(leader_entry.last_lap_time_sec) if leader_entry.last_lap_time_sec else None,
            }
            if leader_entry
            else None,
            "relative_nearby": rel_traffic,
            "rejoin": {
                "active": self.rejoin_active,
                "status": self.rejoin_status,
                "nearest_car_sec": round(self.rejoin_gap_sec, 1) if self.rejoin_gap_sec is not None else None,
                "cars_approaching": self.rejoin_cars_approaching,
            },
            "fuel": {
                "level_l": round(self.fuel.level_l, 2),
                "avg_per_lap_l": round(self.fuel.avg_per_lap_l, 3)
                if self.fuel.avg_per_lap_l is not None
                else None,
                "laps_remaining": round(self.fuel.laps_remaining, 2)
                if self.fuel.laps_remaining is not None
                else None,
            },
            "timing": {
                "lap": self.timing.current_lap,
                "last_lap": format_lap_time(self.timing.last_lap_time_sec)
                if self.timing.last_lap_time_sec
                else None,
                "best_lap": format_lap_time(self.timing.best_lap_time_sec)
                if self.timing.best_lap_time_sec
                else None,
                "live_lap_delta_to_best_sec": round(self.timing.delta_to_best_sec, 3)
                if self.timing.delta_to_best_sec is not None
                else None,
                "live_lap_delta_to_optimal_sec": round(self.timing.delta_to_optimal_sec, 3)
                if self.timing.delta_to_optimal_sec is not None
                else None,
                "recent_laps_sec": [round(t, 3) for t in self.timing.recent_lap_times_sec[-5:]],
            },
            "pit_and_stint": {
                "on_pit_road": self.pit.on_pit_road,
                "pit_speed_limit_kph": round(self.pit.pit_speed_limit_kph, 1)
                if self.pit.pit_speed_limit_kph is not None
                else None,
                "pit_limiter_on": self.pit.pit_limiter_on,
                "stint_laps": self.pit.stint_laps,
                "pit_stops": self.pit.pit_stops_count,
                "fast_repairs": self.pit.fast_repairs_remaining,
                "tire_compound": self.tires.compound_label,
                "cold_pressure_bar": {
                    "fl": self.tires.fl.cold_pressure_bar,
                    "fr": self.tires.fr.cold_pressure_bar,
                    "rl": self.tires.rl.cold_pressure_bar,
                    "rr": self.tires.rr.cold_pressure_bar,
                },
                "scheduled_pit_service": decode_pit_service_plan(
                    self.pit.pit_sv_flags,
                    self.pit.pit_sv_fuel_l,
                    self.pit.pit_sv_tire_compound,
                ),
                "pit_exit_projection": self.pit_exit_projection,
            },
            "incidents": {
                "count": self.incidents.my_incident_count,
                "limit": self.incidents.incident_limit,
                "surface": self.incidents.track_surface.label_pt,
            },
            "diagnostics": {
                "speed_kph": round(self.speed_kph, 0),
                "gear": self.gear,
                "rpm": int(self.rpm),
                "water_temp_c": round(self.diagnostics.water_temp_c, 1) if self.diagnostics.water_temp_c is not None else None,
                "oil_temp_c": round(self.diagnostics.oil_temp_c, 1) if self.diagnostics.oil_temp_c is not None else None,
                "brake_bias_pct": round(self.diagnostics.brake_bias_pct, 2) if self.diagnostics.brake_bias_pct is not None else None,
                "tc_level": self.diagnostics.tc_level,
                "tc2_level": self.diagnostics.tc2_level,
                "abs_level": self.diagnostics.abs_level,
                "ers_battery_pct": round(self.diagnostics.ers_battery_pct, 1) if self.diagnostics.ers_battery_pct is not None else None,
                "drs_status": self.diagnostics.drs_status,
                "p2p_remaining": self.diagnostics.p2p_remaining,
                "p2p_active": self.diagnostics.p2p_active,
                "repair_mandatory_sec": round(self.diagnostics.pit_repair_left_sec, 1),
                "repair_optional_sec": round(self.diagnostics.pit_opt_repair_left_sec, 1),
                "warnings": self.diagnostics.engine_warning_labels,
            },
            "weather": {
                "track_temp_c": round(self.weather.track_temp_c, 1),
                "air_temp_c": round(self.weather.air_temp_c, 1),
                "wetness": self.weather.track_wetness.label_pt,
                "precip_pct": round(self.weather.precipitation_pct, 1),
                "wind_vel_kph": round(self.weather.wind_vel_kph, 1) if self.weather.wind_vel_kph is not None else None,
                "wind_dir_deg": round(self.weather.wind_dir_deg, 0) if self.weather.wind_dir_deg is not None else None,
                "track_rubber_state": self.weather.track_rubber_state,
                "skies": self.weather.skies_label,
            },
            "rival_ahead": _fmt_rival(self.rival_ahead),
            "rival_behind": _fmt_rival(self.rival_behind),
        }


def decode_pit_service_plan(
    pit_sv_flags: int,
    pit_sv_fuel_l: float,
    pit_sv_tire_compound: int | None = None,
) -> dict[str, Any]:
    """Decodifica a programacao oficial atual do Black Box de pit (irsdk_PitSvFlags + PitSvFuel + PitSvTireCompound)."""
    flags = int(pit_sv_flags or 0)
    lf = bool(flags & 0x01)
    rf = bool(flags & 0x02)
    lr = bool(flags & 0x04)
    rr = bool(flags & 0x08)
    fuel_on = bool(flags & 0x10)
    ws_on = bool(flags & 0x20)
    fr_on = bool(flags & 0x40)

    wheels = [w for w, on in (("LF", lf), ("RF", rf), ("LR", lr), ("RR", rr)) if on]
    if len(wheels) == 4:
        tires_summary = "4 pneus"
    elif wheels == ["LF", "RF"]:
        tires_summary = "pneus dianteiros"
    elif wheels == ["LR", "RR"]:
        tires_summary = "pneus traseiros"
    elif wheels == ["LF", "LR"]:
        tires_summary = "pneus esquerdos"
    elif wheels == ["RF", "RR"]:
        tires_summary = "pneus direitos"
    elif wheels:
        tires_summary = ", ".join(wheels)
    else:
        tires_summary = "nenhum pneu"

    compound_label: str | None = None
    if pit_sv_tire_compound is not None and pit_sv_tire_compound >= 0:
        compound_label = {0: "Dry (pista seca)", 1: "Wet (chuva)"}.get(
            int(pit_sv_tire_compound), f"composto #{int(pit_sv_tire_compound)}"
        )

    liters = round(max(0.0, float(pit_sv_fuel_l or 0.0)), 1) if fuel_on else 0.0
    return {
        "fuel_enabled": fuel_on,
        "fuel_liters": liters,
        "tires": wheels,
        "tires_summary": tires_summary,
        "tire_compound": compound_label,
        "windshield_tearoff": ws_on,
        "fast_repair": fr_on,
        "has_any_service": bool(fuel_on or wheels or ws_on or fr_on),
    }


def decode_engine_warnings(raw_warnings: int) -> list[str]:
    """Decodifica bits oficiais de irsdk_EngineWarnings."""
    labels: list[str] = []
    bits = [
        (0x01, "temp_agua_alta"),
        (0x02, "pressao_combustivel"),
        (0x04, "pressao_oleo"),
        (0x08, "motor_apagado"),
        (0x10, "pit_limiter"),
        (0x20, "limitador_rpm"),
        (0x40, "temp_oleo_alta"),
    ]
    for bit, name in bits:
        if raw_warnings & bit:
            labels.append(name)
    return labels


def decode_session_flags(raw_flags: int) -> list[str]:
    """Decodifica bits oficiais de irsdk_Flags relevantes para corrida."""
    flags: list[str] = []
    flag_bits = [
        (0x00000001, "checkered"),
        (0x00000002, "white"),
        (0x00000004, "green"),
        (0x00000008, "yellow"),
        (0x00000010, "red"),
        (0x00000020, "blue"),
        (0x00000040, "debris"),
        (0x00000100, "yellow_waving"),
        (0x00004000, "caution"),
        (0x00008000, "caution_waving"),
        (0x00010000, "black"),
        (0x00020000, "disqualify"),
        (0x00100000, "repair"),
    ]
    for bit, name in flag_bits:
        if raw_flags & bit:
            flags.append(name)
    return flags


def format_lap_time(seconds: float | None) -> str:
    """Formata tempo de volta em M:SS.mmm."""
    if seconds is None or seconds <= 0:
        return "--:--.---"
    minutes = int(seconds // 60)
    rem = seconds - (minutes * 60)
    return f"{minutes}:{rem:06.3f}"
