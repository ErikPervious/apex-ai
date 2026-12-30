from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import time

from src.audio.alerts import AlertPriority, FIXED_ALERTS
from src.audio.player import AudioPlayer
from src.telemetry.state import RaceState, TrackSurface, TrackWetness, fuel_lasts_to_finish


DEFAULT_ENABLED_RULES: dict[str, bool] = {
    "fuel_low": True,
    "fuel_critical": True,
    "best_lap": False,
    "incident_warning": True,
    "incident_near_limit": True,
    "rain_starting": True,
    "track_wet": True,
    "track_drying": True,
    "rival_ahead_pit": True,
    "rival_behind_pit": False,
    "abs_heavy": False,
    "yellow_flag": True,
    "blue_flag": False,
    "white_flag": False,
    "black_flag": True,
    "pit_limiter_off": True,
    "corner_coaching": True,
    "rejoin_voice": True,
}


@dataclass(slots=True)
class RulesConfig:
    low_fuel_laps_warning: float = 3.0
    low_fuel_laps_critical: float = 1.5
    incident_warning_delta: int = 1
    incident_near_limit_margin: int = 3
    abs_window_ticks: int = 20
    abs_trigger_ratio: float = 0.35
    enabled_rules: dict[str, bool] = field(default_factory=lambda: dict(DEFAULT_ENABLED_RULES))


@dataclass(frozen=True, slots=True)
class RuleEvent:
    alert_id: str
    priority: AlertPriority
    reason: str
    timestamp_sec: float


@dataclass(frozen=True, slots=True)
class StintEstimate:
    """Estimativa indireta de desgaste/degradacao de pneus (a SDK nao expoe desgaste ao vivo)."""

    stint_laps: int
    pace_drop_sec: float | None
    track_temp_c: float
    wear_level: str  # "baixo" | "moderado" | "alto"
    estimated_wear_pct: int = 100


class RulesEngine:
    """Motor deterministico local latencia zero e custo zero de API."""

    def __init__(
        self,
        config: RulesConfig | None = None,
        audio_player: AudioPlayer | None = None,
    ) -> None:
        self.config = config or RulesConfig()
        self._audio = audio_player

        self._initialized = False
        self._last_best_lap: float | None = None
        self._last_incidents: int = 0
        self._last_wetness: TrackWetness = TrackWetness.UNKNOWN
        self._was_wet: bool = False
        self._rain_starting_fired: bool = False
        self._last_precip_pct: float = 0.0
        self._last_rival_ahead_in_pit: bool = False
        self._last_rival_behind_in_pit: bool = False
        self._cars_in_pit: set[int] = set()
        self._fuel_low_fired: bool = False
        self._fuel_critical_fired: bool = False
        self._last_flags: set[str] = set()
        self._abs_samples: deque[bool] = deque(maxlen=self.config.abs_window_ticks)
        self._last_rejoin_status: str = "inactive"
        self._rejoin_active_since: float | None = None
        self._pit_limiter_warned: bool = False

    def set_rule_enabled(self, rule_id: str, enabled: bool) -> None:
        self.config.enabled_rules[rule_id] = bool(enabled)

    def is_rule_enabled(self, rule_id: str) -> bool:
        return bool(self.config.enabled_rules.get(rule_id, True))

    def reset(self) -> None:
        self._initialized = False
        self._last_best_lap = None
        self._last_incidents = 0
        self._last_wetness = TrackWetness.UNKNOWN
        self._was_wet = False
        self._rain_starting_fired = False
        self._last_precip_pct = 0.0
        self._last_rival_ahead_in_pit = False
        self._last_rival_behind_in_pit = False
        self._cars_in_pit.clear()
        self._fuel_low_fired = False
        self._fuel_critical_fired = False
        self._last_flags.clear()
        self._abs_samples.clear()
        self._last_rejoin_status = "inactive"
        self._rejoin_active_since = None
        self._pit_limiter_warned = False

    def _emit(self, events: list[RuleEvent], alert_id: str, reason: str) -> None:
        if not self.is_rule_enabled(alert_id):
            return
        alert = FIXED_ALERTS[alert_id]
        ev = RuleEvent(
            alert_id=alert_id,
            priority=alert.priority,
            reason=reason,
            timestamp_sec=time.time(),
        )
        events.append(ev)
        if self._audio is not None:
            self._audio.enqueue_alert(alert_id)

    def evaluate(self, state: RaceState) -> list[RuleEvent]:
        """Avalia um RaceState e dispara alertas deterministicos aplicaveis."""
        if not state.connected:
            return []

        events: list[RuleEvent] = []

        if not self._initialized:
            self._initialized = True
            self._last_best_lap = state.timing.best_lap_time_sec
            self._last_incidents = state.incidents.my_incident_count
            self._last_wetness = state.weather.track_wetness
            self._was_wet = state.weather.track_wetness >= TrackWetness.LIGHTLY_WET
            self._last_precip_pct = state.weather.precipitation_pct
            self._last_rival_ahead_in_pit = bool(state.rival_ahead and state.rival_ahead.on_pit_road)
            self._last_rival_behind_in_pit = bool(state.rival_behind and state.rival_behind.on_pit_road)
            self._cars_in_pit = {r.car_idx for r in state.rivals if r.on_pit_road}
            if state.rival_ahead and state.rival_ahead.on_pit_road:
                self._cars_in_pit.add(state.rival_ahead.car_idx)
            if state.rival_behind and state.rival_behind.on_pit_road:
                self._cars_in_pit.add(state.rival_behind.car_idx)
            self._last_flags = set(state.active_flags)
            return events

        cur_flags = set(state.active_flags)
        if state.race_finished or state.session_state == 6 or "checkered" in cur_flags:
            self._last_flags = cur_flags
            self._last_incidents = state.incidents.my_incident_count
            self._rejoin_active_since = None
            self._last_rejoin_status = "inactive"
            return []

        on_track = state.is_on_track and state.incidents.track_surface == TrackSurface.ON_TRACK and not state.pit.on_pit_road
        is_driving = state.is_on_track and not state.pit.on_pit_road and state.speed_kph >= 25.0
        is_race_session = state.session_type.strip().lower() == "race"

        laps_rem = state.fuel.laps_remaining
        if on_track and laps_rem is not None:
            if laps_rem <= self.config.low_fuel_laps_warning and fuel_lasts_to_finish(state):
                pass  # Tanque chega a bandeirada: nao arma o alerta, que ainda dispara se a conta mudar
            elif laps_rem <= self.config.low_fuel_laps_critical:
                if not self._fuel_critical_fired:
                    self._fuel_critical_fired = True
                    self._fuel_low_fired = True
                    self._emit(events, "fuel_critical", f"Autonomia critica: {laps_rem:.2f} voltas")
            elif laps_rem <= self.config.low_fuel_laps_warning:
                if not self._fuel_low_fired:
                    self._fuel_low_fired = True
                    self._emit(events, "fuel_low", f"Autonomia baixa: {laps_rem:.2f} voltas")
            elif laps_rem > (self.config.low_fuel_laps_warning + 1.0):
                self._fuel_low_fired = False
                self._fuel_critical_fired = False

        best = state.timing.best_lap_time_sec
        if best is not None and best > 0:
            if self._last_best_lap is not None and best < (self._last_best_lap - 0.005):
                self._emit(events, "best_lap", f"Nova melhor volta: {best:.3f}s")
            self._last_best_lap = best

        inc = state.incidents.my_incident_count
        if state.is_on_track and inc >= self._last_incidents + self.config.incident_warning_delta:
            limit = state.incidents.incident_limit
            if limit is not None and (limit - inc) <= self.config.incident_near_limit_margin:
                self._emit(events, "incident_near_limit", f"Incidentes: {inc}/{limit}x")
            else:
                self._emit(events, "incident_warning", f"Incidentes subiram para {inc}x")
        self._last_incidents = inc

        wetness = state.weather.track_wetness
        precip = state.weather.precipitation_pct
        if not self._rain_starting_fired and (
            (
                self._last_wetness in (TrackWetness.DRY, TrackWetness.MOSTLY_DRY, TrackWetness.UNKNOWN)
                and wetness == TrackWetness.VERY_LIGHTLY_WET
            )
            or (self._last_precip_pct < 5.0 <= precip)
        ):
            self._rain_starting_fired = True
            self._emit(events, "rain_starting", f"Chuva iniciando ({precip:.0f}%, {wetness.label_pt})")

        if not self._was_wet and wetness >= TrackWetness.LIGHTLY_WET:
            self._was_wet = True
            self._emit(events, "track_wet", f"Pista molhada ({wetness.label_pt})")
        elif self._was_wet and wetness in (TrackWetness.DRY, TrackWetness.MOSTLY_DRY):
            self._was_wet = False
            self._rain_starting_fired = False
            self._emit(events, "track_drying", f"Pista secando ({wetness.label_pt})")

        self._last_wetness = wetness
        self._last_precip_pct = precip

        cur_cars_in_pit = {r.car_idx for r in state.rivals if r.on_pit_road}
        if state.rival_ahead and state.rival_ahead.on_pit_road:
            cur_cars_in_pit.add(state.rival_ahead.car_idx)
        if state.rival_behind and state.rival_behind.on_pit_road:
            cur_cars_in_pit.add(state.rival_behind.car_idx)
        newly_in_pit = cur_cars_in_pit - self._cars_in_pit

        ahead_in_pit = bool(state.rival_ahead and state.rival_ahead.on_pit_road)
        if (
            is_driving
            and is_race_session
            and state.rival_ahead is not None
            and ahead_in_pit
            and state.rival_ahead.car_idx in newly_in_pit
        ):
            self._emit(events, "rival_ahead_pit", f"Rival P{state.rival_ahead.position} entrou nos boxes")
        self._last_rival_ahead_in_pit = ahead_in_pit

        behind_in_pit = bool(state.rival_behind and state.rival_behind.on_pit_road)
        if (
            is_driving
            and is_race_session
            and state.rival_behind is not None
            and behind_in_pit
            and state.rival_behind.car_idx in newly_in_pit
        ):
            self._emit(events, "rival_behind_pit", f"Rival P{state.rival_behind.position} entrou nos boxes")
        self._last_rival_behind_in_pit = behind_in_pit
        self._cars_in_pit = cur_cars_in_pit

        new_flags = cur_flags - self._last_flags
        blue_gate_open = not is_race_session or state.timing.laps_completed >= 1
        if is_driving:
            if new_flags & {"yellow", "yellow_waving", "caution", "caution_waving"}:
                self._emit(events, "yellow_flag", "Bandeira amarela na pista")
            if "blue" in new_flags and blue_gate_open:
                self._emit(events, "blue_flag", "Bandeira azul ativa")
            if "white" in new_flags:
                self._emit(events, "white_flag", "Bandeira branca (ultima volta)")
        if state.is_on_track and "black" in new_flags:
            self._emit(events, "black_flag", "Bandeira preta recebida")
        committed_flags = set(cur_flags)
        if not blue_gate_open:
            committed_flags.discard("blue")
        self._last_flags = committed_flags

        # Alerta critico se entrar/andar no pit road acima do limite sem limitador ligado
        pit_limit = state.pit.pit_speed_limit_kph
        if (
            state.is_on_track
            and state.pit.on_pit_road
            and not state.pit.in_pit_stall
            and pit_limit is not None
            and pit_limit > 0
            and not state.pit.pit_limiter_on
            and state.speed_kph > (pit_limit + 2.0)
        ):
            if not self._pit_limiter_warned:
                self._pit_limiter_warned = True
                self._emit(
                    events,
                    "pit_limiter_off",
                    f"Acima do limite no pit ({state.speed_kph:.0f}/{pit_limit:.0f} km/h) sem limitador",
                )
        elif not state.pit.on_pit_road or state.pit.pit_limiter_on or state.pit.in_pit_stall:
            self._pit_limiter_warned = False

        if on_track:
            self._abs_samples.append(state.incidents.brake_abs_active)
            if len(self._abs_samples) == self.config.abs_window_ticks:
                ratio = sum(self._abs_samples) / len(self._abs_samples)
                if ratio >= self.config.abs_trigger_ratio:
                    self._emit(events, "abs_heavy", f"ABS ativo em {ratio * 100:.0f}% dos ultimos ticks")
                    self._abs_samples.clear()

        # Silencia Rejoin por voz apos bandeira quadriculada e exige off-track sustentado (>=0.7s) ou baixa velocidade (<65 km/h)
        is_post_finish = "checkered" in cur_flags
        now_mono = time.monotonic()
        if state.is_on_track and state.rejoin_active and not is_post_finish:
            if self._rejoin_active_since is None:
                self._rejoin_active_since = now_mono
            sustained = (
                self._last_rejoin_status != "inactive"
                or (now_mono - self._rejoin_active_since) >= 0.7
                or state.speed_kph < 65.0
            )
            cur_rejoin = state.rejoin_status if sustained else "inactive"
        else:
            self._rejoin_active_since = None
            cur_rejoin = "inactive"

        if cur_rejoin != self._last_rejoin_status:
            if self.is_rule_enabled("rejoin_voice") and cur_rejoin != "inactive":
                if cur_rejoin == "hold":
                    gap_s = f"{state.rejoin_gap_sec:.1f} segundos" if state.rejoin_gap_sec is not None else "perto"
                    msg = f"Aguarde! Tráfego chegando em {gap_s}. Segure fora da pista."
                    events.append(RuleEvent("rejoin_hold", AlertPriority.CRITICAL, f"REJOIN HOLD · tráfego em {gap_s}", time.time()))
                    if self._audio is not None:
                        self._audio.enqueue_tts(msg, key="rejoin_hold", priority=AlertPriority.CRITICAL, cooldown_sec=5.0, category="rejoin")
                elif cur_rejoin == "caution" and self._last_rejoin_status == "inactive":
                    gap_s = f"{state.rejoin_gap_sec:.1f} segundos" if state.rejoin_gap_sec is not None else "aproximando"
                    msg = f"Atenção ao retornar, carro chegando em {gap_s}."
                    events.append(RuleEvent("rejoin_caution", AlertPriority.HIGH, f"REJOIN CAUTION · carro em {gap_s}", time.time()))
                    if self._audio is not None:
                        self._audio.enqueue_tts(msg, key="rejoin_caution", priority=AlertPriority.HIGH, cooldown_sec=6.0, category="rejoin")
                elif cur_rejoin == "clear" and self._last_rejoin_status in ("hold", "caution"):
                    msg = "Pista livre, pode retornar com segurança."
                    events.append(RuleEvent("rejoin_clear", AlertPriority.HIGH, "REJOIN CLEAR · pista livre para retorno", time.time()))
                    if self._audio is not None:
                        self._audio.enqueue_tts(msg, key="rejoin_clear", priority=AlertPriority.HIGH, cooldown_sec=5.0, category="rejoin")
            self._last_rejoin_status = cur_rejoin

        return events

    @staticmethod
    def estimate_stint_status(state: RaceState) -> StintEstimate:
        """Estima desgaste indiretamente cruzando voltas no stint, queda de ritmo e temperatura."""
        pace_drop: float | None = None
        best = state.timing.best_lap_time_sec
        recent = state.timing.recent_lap_times_sec
        if best and best > 0 and recent:
            clean_recent = [t for t in recent if best * 0.98 <= t <= best * 1.07]
            if len(clean_recent) >= 2:
                tail = clean_recent[-3:]
                pace_drop = round(max(0.0, (sum(tail) / len(tail)) - best), 3)

        stint_laps = state.pit.stint_laps
        temp = state.weather.track_temp_c

        score = stint_laps
        if temp >= 38.0:
            score += 4
        if pace_drop is not None and pace_drop >= 0.8:
            score += 6

        if score >= 18:
            wear = "alto"
        elif score >= 10:
            wear = "moderado"
        else:
            wear = "baixo"

        is_wet_tire = (state.tires.compound_label or "D").upper() == "W"
        if is_wet_tire and state.weather.track_wetness <= TrackWetness.MOSTLY_DRY:
            rate = 4.2
        elif is_wet_tire:
            rate = 1.9
        elif temp >= 38.0:
            rate = 3.4
        elif temp >= 28.0:
            rate = 2.6
        else:
            rate = 2.1

        pace_pen = min(22.0, max(0.0, (pace_drop - 0.25) * 14.0)) if pace_drop is not None else 0.0
        pit_wears = [
            float(t.last_pit_wear_pct)
            for t in (state.tires.fl, state.tires.fr, state.tires.rl, state.tires.rr)
            if t.last_pit_wear_pct is not None
        ]
        if stint_laps <= 0:
            est_pct = int(round(min(pit_wears))) if pit_wears else 100
        else:
            est_pct = max(15, min(100, int(round(100.0 - stint_laps * rate - pace_pen))))
            if pit_wears and min(pit_wears) < est_pct and stint_laps <= 1:
                est_pct = min(est_pct, int(round(min(pit_wears))))

        return StintEstimate(
            stint_laps=stint_laps,
            pace_drop_sec=pace_drop,
            track_temp_c=temp,
            wear_level=wear,
            estimated_wear_pct=est_pct,
        )
