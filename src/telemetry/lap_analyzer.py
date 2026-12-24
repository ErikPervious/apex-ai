from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
import json
from pathlib import Path
import statistics
import threading
import time
from typing import Any

from src.telemetry.session_store import SessionStore
from src.telemetry.state import RaceState, TrackSurface


@dataclass(slots=True)
class TelemetrySample:
    dist_pct: float
    lap_time_sec: float
    speed_kph: float
    throttle: float
    brake: float
    steering_rad: float
    gear: int
    abs_active: bool
    on_track: bool


@dataclass(frozen=True, slots=True)
class CornerDef:
    corner_id: int
    entry_start_pct: float
    apex_pct: float
    exit_end_pct: float
    ref_entry_speed_kph: float
    ref_apex_speed_kph: float
    ref_exit_speed_kph: float


@dataclass(frozen=True, slots=True)
class CornerPass:
    corner_id: int
    lap: int
    segment_time_sec: float
    entry_speed_kph: float
    brake_start_pct: float | None
    peak_brake: float
    abs_ratio: float
    apex_pct: float
    apex_speed_kph: float
    min_gear: int
    throttle_pickup_pct: float | None
    exit_speed_kph: float
    clean: bool


@dataclass(frozen=True, slots=True)
class CoachingCallout:
    corner_id: int
    kind: str  # "gain" | "loss"
    delta_sec: float
    message: str
    timestamp_sec: float


@dataclass(slots=True)
class LapRecord:
    lap: int
    lap_time_sec: float | None
    clean: bool
    in_pit: bool
    max_speed_kph: float
    abs_ratio: float
    fuel_used_l: float | None
    corners: list[CornerPass] = field(default_factory=list)


class LapCornerAnalyzer:
    """Gravador de telemetria 60 Hz + detector automatico de curvas/apex + coach anti-spam.

    - Aprende automaticamente as curvas de qualquer pista a partir da 1a volta limpa.
    - Mede entrada (ponto de frenagem, ABS, vel. entrada), apex (vel. minima, marcha) e saida (retomada de acelerador, vel. saida).
    - So dispara aviso no radio quando o piloto foge MUITO do proprio padrao (grande erro ou grande ganho),
      sempre na reta de saida e com cooldown rigoroso para nunca ficar falando sem parar.
    """

    def __init__(
        self,
        output_dir: Path = Path("data/sessions"),
        session_store: SessionStore | None = None,
        enabled: bool = True,
        min_callout_interval_sec: float = 35.0,
        gain_threshold_sec: float = -0.25,
        loss_threshold_sec: float = 0.42,
        min_baseline_laps: int = 2,
    ) -> None:
        self.output_dir = output_dir
        self.store = session_store or SessionStore(base_dir=output_dir)
        self.enabled = enabled
        self.min_callout_interval_sec = max(10.0, min_callout_interval_sec)
        self.gain_threshold_sec = gain_threshold_sec
        self.loss_threshold_sec = loss_threshold_sec
        self.min_baseline_laps = max(1, min_baseline_laps)

        self._lock = threading.Lock()
        self._track_name: str = "Unknown"
        self._car_name: str = "Unknown"
        self._session_type: str = "Unknown"
        self._session_environment: str = "offline"
        self._last_incidents: int = 0
        self._last_position: int = 0
        self._last_total_cars: int = 0
        self._session_file: Path | None = None
        self._radio_file: Path | None = None

        self._current_lap: int = -1
        self._virtual_lap: int = 0
        self._current_samples: list[TelemetrySample] = []
        self._current_lap_had_pit: bool = False
        self._current_lap_had_offtrack: bool = False
        self._current_lap_had_reset: bool = False
        self._lap_start_fuel: float | None = None
        self._lap_wall_start: float = 0.0
        self._last_dist_pct: float = 0.0
        self._last_lap_time_sample: float = 0.0

        self._corners: list[CornerDef] = []
        self._evaluated_corners_this_lap: set[int] = set()
        self._history_by_corner: dict[int, list[CornerPass]] = {}
        self._laps: list[LapRecord] = []

        self._last_callout_time: float = 0.0
        self._last_callout_corner: int = -1
        self._recent_callouts: list[CoachingCallout] = []

    @property
    def corners(self) -> list[CornerDef]:
        with self._lock:
            return list(self._corners)

    @property
    def laps(self) -> list[LapRecord]:
        with self._lock:
            return list(self._laps)

    @property
    def session_file(self) -> Path | None:
        return self._session_file

    @property
    def radio_file(self) -> Path | None:
        return self._radio_file

    def ensure_session_files(self, state: RaceState) -> tuple[Path, Path]:
        with self._lock:
            changed = (
                (self._track_name not in ("Unknown", state.track_name) and state.track_name != "Unknown")
                or (self._car_name not in ("Unknown", state.car_name) and state.car_name != "Unknown")
                or (self._session_type not in ("Unknown", state.session_type) and state.session_type != "Unknown")
            )
            if changed:
                self._session_file = None
                self._radio_file = None
            if state.track_name != "Unknown":
                self._track_name = state.track_name
            if state.car_name != "Unknown":
                self._car_name = state.car_name
            if state.session_type != "Unknown":
                self._session_type = state.session_type
            if state.subsession_id > 0:
                self._subsession_id = state.subsession_id
            self._session_environment = state.session_environment
            if self._session_file is None or self._radio_file is None:
                self._session_file, self._radio_file = self.store.create_session_paths(
                    car_name=self._car_name,
                    track_name=self._track_name,
                    environment=self._session_environment,
                    session_type=self._session_type,
                )
            return self._session_file, self._radio_file

    def reset(self) -> None:
        with self._lock:
            self._current_lap = -1
            self._virtual_lap = 0
            self._current_samples.clear()
            self._current_lap_had_pit = False
            self._current_lap_had_offtrack = False
            self._current_lap_had_reset = False
            self._lap_start_fuel = None
            self._lap_wall_start = 0.0
            self._last_dist_pct = 0.0
            self._last_lap_time_sample = 0.0
            self._corners.clear()
            self._evaluated_corners_this_lap.clear()
            self._history_by_corner.clear()
            self._laps.clear()
            self._recent_callouts.clear()
            self._track_name = "Unknown"
            self._car_name = "Unknown"
            self._session_type = "Unknown"
            self._session_environment = "offline"
            self._subsession_id = 0
            self._session_file = None
            self._radio_file = None

    def record_frame(self, state: RaceState, *, suppress_callout: bool = False) -> CoachingCallout | None:
        """Registra um frame (60 Hz) e retorna um CoachingCallout apenas em desvios relevantes."""
        if not state.connected:
            return None

        with self._lock:
            track_changed = self._track_name not in ("Unknown", state.track_name) and state.track_name != "Unknown"
            car_changed = self._car_name not in ("Unknown", state.car_name) and state.car_name != "Unknown"
            session_changed = self._session_type not in ("Unknown", state.session_type) and state.session_type != "Unknown"
            subsession_changed = (
                getattr(self, "_subsession_id", 0) > 0
                and state.subsession_id > 0
                and state.subsession_id != getattr(self, "_subsession_id", 0)
            )
            if track_changed or car_changed:
                self._corners.clear()
                self._history_by_corner.clear()
                self._laps.clear()
                self._session_file = None
                self._radio_file = None
                self._current_lap = -1
                self._virtual_lap = 0
                self._current_samples = []
                self._current_lap_had_reset = False
                self._evaluated_corners_this_lap.clear()
            elif session_changed or subsession_changed:
                self._history_by_corner.clear()
                self._laps.clear()
                self._session_file = None
                self._radio_file = None
                self._current_lap = -1
                self._virtual_lap = 0
                self._current_samples = []
                self._current_lap_had_reset = False
                self._evaluated_corners_this_lap.clear()
            if state.track_name != "Unknown":
                self._track_name = state.track_name
            if state.car_name != "Unknown":
                self._car_name = state.car_name
            if state.session_type != "Unknown":
                self._session_type = state.session_type
            if state.subsession_id > 0:
                self._subsession_id = state.subsession_id
            self._session_environment = state.session_environment
            self._last_incidents = state.incidents.my_incident_count
            self._last_position = state.player_position
            self._last_total_cars = state.total_cars

            lap = state.timing.current_lap
            dist = state.timing.lap_dist_pct
            cur_lt = state.timing.current_lap_time_sec
            in_pit = state.pit.on_pit_road or state.pit.in_pit_stall
            on_track = state.incidents.track_surface == TrackSurface.ON_TRACK and not in_pit
            now_mono = time.monotonic()

            if self._current_lap == -1:
                self._current_lap = lap
                self._virtual_lap = max(1, lap) if lap > 0 else 1
                self._lap_start_fuel = state.fuel.level_l
                self._lap_wall_start = now_mono
                self._last_dist_pct = dist
                self._last_lap_time_sample = cur_lt
                self._current_lap_had_reset = False

            # Detecta cruzamento normal da linha de chegada mesmo quando SDK mantem Lap == 0 (ex.: Lone Qualify)
            crossed_finish_same_lap = (
                lap == self._current_lap
                and self._last_dist_pct > 0.85
                and dist < 0.15
                and len(self._current_samples) >= 40
            )

            if lap > self._current_lap or crossed_finish_same_lap:
                self._finalize_lap(state)
                self._current_lap = lap
                self._virtual_lap = lap if lap > 0 else (self._virtual_lap + 1)
                self._current_samples = []
                self._current_lap_had_pit = in_pit
                self._current_lap_had_offtrack = False
                self._current_lap_had_reset = False
                self._evaluated_corners_this_lap.clear()
                self._lap_start_fuel = state.fuel.level_l
                self._lap_wall_start = now_mono
                self._last_lap_time_sample = cur_lt
            elif lap < self._current_lap:
                self._current_lap = lap
                self._virtual_lap = max(1, lap) if lap > 0 else 1
                self._current_samples = []
                self._current_lap_had_reset = True
                self._evaluated_corners_this_lap.clear()
                self._lap_start_fuel = state.fuel.level_l
                self._lap_wall_start = now_mono
                self._last_lap_time_sample = cur_lt
            else:
                # Detecta Active Reset / teleporte no meio da volta (salto brusco de distancia ou relogio voltando).
                # Nao trata reinicio de LapCurrentLapTime perto da linha de chegada como reset, pois o iRacing
                # frequentemente zera o cronometro 1-2 ticks antes de incrementar o contador de volta (Lap).
                dist_delta = dist - self._last_dist_pct
                is_normal_wrap = self._last_dist_pct > 0.85 and dist < 0.15
                near_finish_line = self._last_dist_pct > 0.85 or dist < 0.15
                if not is_normal_wrap and (dist_delta < -0.02 or dist_delta > 0.08):
                    self._current_lap_had_reset = True
                    # Descarta amostras anteriores ao teleporte para nao contaminar curvas com tempo falso
                    self._current_samples = []
                    self._evaluated_corners_this_lap.clear()
                    self._lap_wall_start = now_mono
                elif (
                    not near_finish_line
                    and self._last_lap_time_sample > 2.0
                    and cur_lt > 0.0
                    and cur_lt < self._last_lap_time_sample - 0.5
                ):
                    self._current_lap_had_reset = True
                    self._current_samples = []
                    self._evaluated_corners_this_lap.clear()
                    self._lap_wall_start = now_mono

            if in_pit:
                self._current_lap_had_pit = True
            if state.incidents.track_surface == TrackSurface.OFF_TRACK:
                self._current_lap_had_offtrack = True

            if state.speed_kph > 2.0 or self._current_samples:
                eff_lt = cur_lt if cur_lt > 0.0 else max(0.0, now_mono - self._lap_wall_start)
                self._current_samples.append(
                    TelemetrySample(
                        dist_pct=dist,
                        lap_time_sec=eff_lt,
                        speed_kph=state.speed_kph,
                        throttle=state.inputs.throttle,
                        brake=state.inputs.brake,
                        steering_rad=state.inputs.steering_rad,
                        gear=state.gear,
                        abs_active=state.incidents.brake_abs_active,
                        on_track=on_track,
                    )
                )

            callout: CoachingCallout | None = None
            eff_lap_num = lap if lap > 0 else self._virtual_lap
            if self._corners and not in_pit and not self._current_lap_had_reset:
                prev_d = self._last_dist_pct
                for corner in self._corners:
                    if corner.corner_id in self._evaluated_corners_this_lap:
                        continue
                    if prev_d < corner.exit_end_pct <= dist and (dist - prev_d) < 0.15:
                        self._evaluated_corners_this_lap.add(corner.corner_id)
                        cpass = self._analyze_corner_pass(corner, self._current_samples, eff_lap_num)
                        if cpass is not None:
                            if not suppress_callout:
                                callout = self._evaluate_live_callout(cpass, state)
                            self._record_corner_history(corner.corner_id, cpass)
                            break

            self._last_dist_pct = dist
            self._last_lap_time_sample = cur_lt
            return callout

    def _finalize_lap(self, next_state: RaceState) -> None:
        samples = self._current_samples
        if len(samples) < 40:
            return

        min_d = min(s.dist_pct for s in samples)
        max_d = max(s.dist_pct for s in samples)
        covered_deciles = len({min(9, max(0, int(s.dist_pct * 10))) for s in samples})
        full_lap = min_d < 0.08 and max_d > 0.90 and covered_deciles >= 9 and not self._current_lap_had_reset

        # Tempo real da volta recem-finalizada: usa o pico de lap_time_sec das amostras da volta
        # (evita perder o tempo quando o iRacing zera LapCurrentLapTime 1-2 ticks antes de incrementar Lap)
        max_lt = max(s.lap_time_sec for s in samples)
        t_span = max_lt - samples[0].lap_time_sec
        wall_span = time.monotonic() - self._lap_wall_start if self._lap_wall_start > 0 else 0.0
        if max_lt > 15.0 and min_d < 0.08:
            lap_time: float | None = round(max_lt, 3)
        elif t_span > 15.0:
            lap_time = round(t_span, 3)
        elif full_lap and 15.0 < wall_span < 600.0:
            lap_time = round(wall_span, 3)
        else:
            lap_time = None

        # Filtra voltas impossivelmente curtas contra a mediana ja conhecida da sessao (protecao extra contra reset)
        known_clean_times = [l.lap_time_sec for l in self._laps if l.clean and l.lap_time_sec and l.lap_time_sec > 15.0]
        if lap_time is not None and len(known_clean_times) >= 2:
            med_t = statistics.median(known_clean_times)
            if lap_time < med_t * 0.65:
                full_lap = False

        clean_lap = full_lap and lap_time is not None and not self._current_lap_had_pit and not self._current_lap_had_offtrack

        if not self._corners and full_lap and not self._current_lap_had_pit:
            detected = self._detect_corners_from_lap(samples)
            if detected:
                self._corners = detected

        eff_lap_num = self._current_lap if self._current_lap > 0 else max(1, self._virtual_lap)
        lap_corners: list[CornerPass] = []
        if not self._current_lap_had_reset:
            for corner in self._corners:
                cpass = self._analyze_corner_pass(corner, samples, eff_lap_num)
                if cpass is not None:
                    lap_corners.append(cpass)
                    if corner.corner_id not in self._evaluated_corners_this_lap and cpass.clean and not self._current_lap_had_pit:
                        self._record_corner_history(corner.corner_id, cpass, lap_time_sec=lap_time if full_lap else None)

        fuel_used = None
        if self._lap_start_fuel is not None and not self._current_lap_had_pit and full_lap:
            diff = self._lap_start_fuel - next_state.fuel.level_l
            if 0.05 < diff < 25.0:
                fuel_used = round(diff, 3)

        abs_ratio = sum(1 for s in samples if s.abs_active) / len(samples)
        rec = LapRecord(
            lap=eff_lap_num,
            lap_time_sec=round(lap_time, 3) if (lap_time and full_lap) else None,
            clean=clean_lap,
            in_pit=self._current_lap_had_pit,
            max_speed_kph=round(max(s.speed_kph for s in samples), 1),
            abs_ratio=round(abs_ratio, 3),
            fuel_used_l=fuel_used,
            corners=lap_corners,
        )
        self._laps.append(rec)
        self._save_session_report_unlocked()

    @staticmethod
    def _detect_corners_from_lap(samples: list[TelemetrySample]) -> list[CornerDef]:
        """Detecta curvas de frenagem (vales de velocidade) e curvas de alta (picos de esterco)."""
        bins = 200  # resolucao de 0.5% da pista
        speed_buckets: list[list[float]] = [[] for _ in range(bins)]
        steer_buckets: list[list[float]] = [[] for _ in range(bins)]
        for s in samples:
            idx = min(bins - 1, max(0, int(s.dist_pct * bins)))
            speed_buckets[idx].append(s.speed_kph)
            steer_buckets[idx].append(abs(s.steering_rad))

        raw = [sum(b) / len(b) if b else -1.0 for b in speed_buckets]
        raw_steer = [sum(b) / len(b) if b else -1.0 for b in steer_buckets]
        valid_indices = [i for i, v in enumerate(raw) if v >= 0]
        if len(valid_indices) < 40:
            return []
        for i in range(bins):
            if raw[i] < 0:
                nearest = min(valid_indices, key=lambda vi: abs(vi - i))
                raw[i] = raw[nearest]
                raw_steer[i] = raw_steer[nearest]

        # Suavizacao circular (janela de 5 bins = 2.5% da pista)
        smooth = []
        smooth_steer = []
        for i in range(bins):
            vals = [raw[(i + d) % bins] for d in (-2, -1, 0, 1, 2)]
            svals = [raw_steer[(i + d) % bins] for d in (-2, -1, 0, 1, 2)]
            smooth.append(sum(vals) / len(vals))
            smooth_steer.append(sum(svals) / len(svals))

        # 1. Curvas com queda de velocidade (frenagem / media velocidade)
        apex_indices: list[int] = []
        win = 6  # +-3% da pista
        for i in range(4, bins - 4):
            v = smooth[i]
            left_max = max(smooth[max(0, i - 16) : i])
            right_max = max(smooth[i + 1 : min(bins, i + 17)])
            local_min = min(smooth[max(0, i - win) : min(bins, i + win + 1)])
            if v <= local_min + 0.05 and (left_max - v) >= 16.0 and (right_max - v) >= 10.0:
                if not apex_indices or (i - apex_indices[-1]) >= 8:  # separacao minima de 4%
                    apex_indices.append(i)
                elif v < smooth[apex_indices[-1]]:
                    apex_indices[-1] = i

        # 2. Curvas de alta velocidade (picos claros de esterco >= 0.16 rad / ~9 graus sem frenagem forte)
        for i in range(6, bins - 6):
            st = smooth_steer[i]
            if st < 0.16 or smooth[i] < 75.0:
                continue
            local_max = max(smooth_steer[max(0, i - win) : min(bins, i + win + 1)])
            if st >= local_max - 0.005:
                if all(abs(i - existing) >= 9 for existing in apex_indices):
                    apex_indices.append(i)

        apex_indices.sort()

        corners: list[CornerDef] = []
        for cid, m_idx in enumerate(apex_indices, start=1):
            # Ponto de entrada: recua ate o pico de velocidade anterior (max 9% da pista)
            entry_idx = max(1, m_idx - 6)
            best_v = smooth[m_idx]
            for back in range(1, 19):
                j = m_idx - back
                if j < 1:
                    break
                if smooth[j] >= best_v:
                    best_v = smooth[j]
                    entry_idx = j
                elif smooth[j] < best_v - 4.0:
                    break
            if m_idx - entry_idx < 3:
                entry_idx = max(1, m_idx - 5)

            # Ponto de saida curto apos o apex (~1-2s) para feedback imediato logo ao sair da curva
            exit_idx = min(bins - 2, m_idx + 6)
            for fwd in range(2, 7):
                j = m_idx + fwd
                if j >= bins - 1:
                    break
                exit_idx = j
                if smooth[j] >= smooth[m_idx] + 22.0 or (j + 1 < bins and smooth[j + 1] < smooth[j] - 2.0):
                    break

            if corners and (entry_idx / bins) < corners[-1].exit_end_pct:
                clamped_entry = round(corners[-1].exit_end_pct * bins)
                entry_idx = min(m_idx - 1, clamped_entry)
            entry_idx = max(0, min(entry_idx, m_idx - 1))
            if exit_idx <= m_idx:
                exit_idx = min(bins - 1, m_idx + 1)
            if exit_idx <= entry_idx + 1:
                exit_idx = min(bins - 1, entry_idx + 2)
            # Invariante estrita: entry_idx < m_idx < exit_idx
            if not (entry_idx < m_idx < exit_idx):
                continue

            corners.append(
                CornerDef(
                    corner_id=cid,
                    entry_start_pct=round(entry_idx / bins, 3),
                    apex_pct=round(m_idx / bins, 3),
                    exit_end_pct=round(exit_idx / bins, 3),
                    ref_entry_speed_kph=round(smooth[entry_idx], 1),
                    ref_apex_speed_kph=round(smooth[m_idx], 1),
                    ref_exit_speed_kph=round(smooth[exit_idx], 1),
                )
            )
        # Renumera de forma continua caso algum pico de borda tenha sido ignorado
        return [
            CornerDef(
                corner_id=idx,
                entry_start_pct=c.entry_start_pct,
                apex_pct=c.apex_pct,
                exit_end_pct=c.exit_end_pct,
                ref_entry_speed_kph=c.ref_entry_speed_kph,
                ref_apex_speed_kph=c.ref_apex_speed_kph,
                ref_exit_speed_kph=c.ref_exit_speed_kph,
            )
            for idx, c in enumerate(corners, start=1)
        ]

    @staticmethod
    def _analyze_corner_pass(
        corner: CornerDef,
        samples: list[TelemetrySample],
        lap: int,
    ) -> CornerPass | None:
        seg = [s for s in samples if corner.entry_start_pct <= s.dist_pct <= corner.exit_end_pct]
        if len(seg) < 5:
            return None

        # Exige cobertura real da entrada ate a saida da curva (evita passagens abortadas por Active Reset)
        span_needed = max(0.015, (corner.exit_end_pct - corner.entry_start_pct) * 0.65)
        if (seg[-1].dist_pct - seg[0].dist_pct) < span_needed:
            return None
        for idx in range(1, len(seg)):
            step_d = seg[idx].dist_pct - seg[idx - 1].dist_pct
            if step_d < -0.01 or step_d > 0.06:
                return None

        seg_time = seg[-1].lap_time_sec - seg[0].lap_time_sec
        if seg_time <= 0.4 or seg_time > 35.0:
            return None

        apex_sample = min(seg, key=lambda s: s.speed_kph)
        apex_idx = seg.index(apex_sample)

        entry_seg = seg[: max(1, apex_idx + 1)]
        exit_seg = seg[apex_idx:]

        brake_sample = next((s for s in entry_seg if s.brake >= 0.08), None)
        peak_brake = max((s.brake for s in entry_seg), default=0.0)
        abs_ratio = sum(1 for s in entry_seg if s.abs_active) / len(entry_seg)

        throttle_sample = next((s for s in exit_seg if s.throttle >= 0.30), None)
        min_gear = min((s.gear for s in seg if s.gear > 0), default=1)
        clean = all(s.on_track for s in seg)

        return CornerPass(
            corner_id=corner.corner_id,
            lap=lap,
            segment_time_sec=round(seg_time, 3),
            entry_speed_kph=round(seg[0].speed_kph, 1),
            brake_start_pct=round(brake_sample.dist_pct * 100.0, 2) if brake_sample else None,
            peak_brake=round(peak_brake, 2),
            abs_ratio=round(abs_ratio, 2),
            apex_pct=round(apex_sample.dist_pct * 100.0, 2),
            apex_speed_kph=round(apex_sample.speed_kph, 1),
            min_gear=min_gear,
            throttle_pickup_pct=round(throttle_sample.dist_pct * 100.0, 2) if throttle_sample else None,
            exit_speed_kph=round(seg[-1].speed_kph, 1),
            clean=clean,
        )

    def _record_corner_history(self, corner_id: int, cpass: CornerPass, lap_time_sec: float | None = None) -> None:
        """Adiciona passagem limpa a baseline ignorando outliers de incidente/trafego."""
        if not cpass.clean:
            return
        if lap_time_sec is not None:
            known_best = [l.lap_time_sec for l in self._laps if l.clean and l.lap_time_sec and l.lap_time_sec > 15.0]
            if known_best and lap_time_sec > min(known_best) * 1.12:
                return
        hist = self._history_by_corner.get(corner_id, [])
        if len(hist) >= 1:
            fastest_seg = min(h.segment_time_sec for h in hist)
            if cpass.segment_time_sec > fastest_seg * 1.35:
                return
        self._history_by_corner.setdefault(corner_id, []).append(cpass)

    def _evaluate_live_callout(self, cpass: CornerPass, state: RaceState) -> CoachingCallout | None:
        """Dispara aviso no radio APENAS se fugir muito do padrao (com cooldown e filtro de trafego)."""
        if not self.enabled or not cpass.clean:
            return None

        # Ignora Volta 1 (largada parada / trafego do pelotao)
        if cpass.lap <= 1:
            return None

        if set(state.active_flags) & {"yellow", "yellow_waving", "caution", "caution_waving"}:
            return None

        history = self._history_by_corner.get(cpass.corner_id, [])
        if len(history) < self.min_baseline_laps:
            return None

        now = time.monotonic()
        if (now - self._last_callout_time) < self.min_callout_interval_sec:
            return None
        if cpass.corner_id == self._last_callout_corner:
            return None

        base_time = statistics.median(h.segment_time_sec for h in history[-5:])
        base_apex = statistics.median(h.apex_speed_kph for h in history[-5:])
        base_exit = statistics.median(h.exit_speed_kph for h in history[-5:])
        delta = round(cpass.segment_time_sec - base_time, 2)

        in_close_traffic = bool(
            state.rival_ahead
            and state.rival_ahead.gap_to_player_sec is not None
            and abs(state.rival_ahead.gap_to_player_sec) < 1.0
        )

        callout: CoachingCallout | None = None

        if delta <= self.gain_threshold_sec or (cpass.exit_speed_kph >= base_exit + 6.0 and delta <= -0.15):
            dec = abs(delta)
            if cpass.exit_speed_kph >= base_exit + 4.0:
                msg = f"Ótima passagem nessa curva! Ganhou {dec:.1f} segundos saindo a {cpass.exit_speed_kph:.0f} por hora."
            else:
                msg = f"Boa passagem nessa curva! {dec:.1f} segundos mais rápido que o seu padrão."
            callout = CoachingCallout(cpass.corner_id, "gain", delta, msg, time.time())

        elif delta >= self.loss_threshold_sec and not in_close_traffic:
            if cpass.abs_ratio >= 0.25:
                msg = f"Nessa última curva perdeu {delta:.1f} segundos, entrou forte no ABS na freada."
            elif cpass.apex_speed_kph <= base_apex - 7.0:
                msg = f"Nessa última curva perdeu {delta:.1f} segundos no apex, dá para carregar mais velocidade."
            elif cpass.exit_speed_kph <= base_exit - 6.0:
                msg = f"Nessa última curva perdeu {delta:.1f} segundos na saída, atrase menos o acelerador."
            else:
                msg = f"Nessa última curva saiu do seu padrão, perdeu {delta:.1f} segundos."
            callout = CoachingCallout(cpass.corner_id, "loss", delta, msg, time.time())

        if callout is not None:
            self._last_callout_time = now
            self._last_callout_corner = cpass.corner_id
            self._recent_callouts.append(callout)
        return callout

    def build_corner_summary(self) -> list[dict[str, Any]]:
        """Retorna resumo curva por curva: melhor entrada, melhor apex, melhor saida e consistencia."""
        with self._lock:
            return self._build_corner_summary_unlocked()

    def _build_corner_summary_unlocked(self) -> list[dict[str, Any]]:
        summary: list[dict[str, Any]] = []
        for cdef in self._corners:
            hist = self._history_by_corner.get(cdef.corner_id, [])
            if not hist:
                continue
            best_seg = min(hist, key=lambda x: x.segment_time_sec)
            best_apex = max(hist, key=lambda x: x.apex_speed_kph)
            best_exit = max(hist, key=lambda x: x.exit_speed_kph)
            # Melhor entrada: menor ABS com maior velocidade de entrada/apex
            best_entry = max(hist, key=lambda x: (x.apex_speed_kph - x.abs_ratio * 25.0))
            med_time = statistics.median(x.segment_time_sec for x in hist)
            avg_abs = sum(x.abs_ratio for x in hist) / len(hist)
            summary.append(
                {
                    "corner_id": cdef.corner_id,
                    "apex_dist_pct": round(cdef.apex_pct * 100.0, 1),
                    "passes": len(hist),
                    "median_time_sec": round(med_time, 3),
                    "best_time_sec": best_seg.segment_time_sec,
                    "best_time_lap": best_seg.lap,
                    "potential_gain_sec": round(max(0.0, med_time - best_seg.segment_time_sec), 3),
                    "best_entry": {
                        "lap": best_entry.lap,
                        "brake_pct": best_entry.brake_start_pct,
                        "entry_kph": best_entry.entry_speed_kph,
                        "abs_pct": round(best_entry.abs_ratio * 100.0, 0),
                    },
                    "best_apex": {
                        "lap": best_apex.lap,
                        "apex_kph": best_apex.apex_speed_kph,
                        "gear": best_apex.min_gear,
                    },
                    "best_exit": {
                        "lap": best_exit.lap,
                        "throttle_pct": best_exit.throttle_pickup_pct,
                        "exit_kph": best_exit.exit_speed_kph,
                    },
                    "avg_abs_pct": round(avg_abs * 100.0, 0),
                }
            )
        return summary

    def to_ai_summary(self) -> dict[str, Any]:
        """Resumo compacto (~250 bytes) para o Gemini Flash e fallback local responderem sobre curvas/apex."""
        with self._lock:
            corners = self._build_corner_summary_unlocked()
            if not corners:
                return {"corners_detected": len(self._corners), "clean_laps": sum(1 for l in self._laps if l.clean)}

            weakest = sorted(corners, key=lambda c: c["potential_gain_sec"], reverse=True)[:2]
            strongest = max(corners, key=lambda c: c["best_exit"]["exit_kph"])
            return {
                "corners_detected": len(self._corners),
                "mapped_corner_zones_only": True,
                "clean_laps": sum(1 for l in self._laps if l.clean),
                "top_gain_opportunities": [
                    {
                        "curva": c["corner_id"],
                        "ganho_possivel_s": c["potential_gain_sec"],
                        "melhor_apex_kph": c["best_apex"]["apex_kph"],
                        "melhor_saida_kph": c["best_exit"]["exit_kph"],
                        "abs_medio_pct": c["avg_abs_pct"],
                    }
                    for c in weakest
                ],
                "strongest_exit_corner": strongest["corner_id"],
            }

    def _save_session_report_unlocked(self) -> None:
        try:
            if self._session_file is None or self._radio_file is None:
                self._session_file, self._radio_file = self.store.create_session_paths(
                    car_name=self._car_name,
                    track_name=self._track_name,
                    environment=self._session_environment,
                    session_type=self._session_type,
                )

            corner_summary = self._build_corner_summary_unlocked()
            laps_dicts = [asdict(l) for l in self._laps]
            payload = {
                "track": self._track_name,
                "car": self._car_name,
                "session_type": self._session_type,
                "environment": self._session_environment,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
                "incidents": self._last_incidents,
                "final_position": self._last_position,
                "total_cars": self._last_total_cars,
                "corners": [asdict(c) for c in self._corners],
                "corner_summary": corner_summary,
                "laps": laps_dicts,
            }
            self._session_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

            self.store.update_profile_from_session(
                car_name=self._car_name,
                track_name=self._track_name,
                environment=self._session_environment,
                session_type=self._session_type,
                session_file=self._session_file,
                laps=laps_dicts,
                corner_summary=corner_summary,
                incidents=self._last_incidents,
                final_position=self._last_position,
                total_cars=self._last_total_cars,
            )
        except Exception:
            pass
