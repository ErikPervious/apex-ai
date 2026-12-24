from __future__ import annotations

from dataclasses import dataclass
import math
import threading
import time
from typing import Literal

from src.actions.pit_controller import PitController
from src.telemetry.state import RaceState

TriggerMode = Literal["on_pit_entry", "continuous"]


@dataclass(slots=True)
class AutoFuelConfig:
    enabled: bool = False
    safety_margin_laps: float = 0.7
    trigger_mode: TriggerMode = "on_pit_entry"


class AutoFuelController:
    """Ajusta automaticamente o combustivel no Black Box oficial (PitCommand) com margem segura.

    Opera apenas em sessoes de corrida ("race") e respeita intervencoes manuais do piloto
    (voz, UI ou alteracao direta no F4 Black Box do iRacing) ate o fim da proxima parada no box.
    """

    def __init__(
        self,
        pit_controller: PitController,
        config: AutoFuelConfig | None = None,
        hysteresis_l: float = 1.5,
        sdk_sync_grace_sec: float = 2.0,
    ) -> None:
        self._pit = pit_controller
        self._config = config or AutoFuelConfig()
        self._hysteresis_l = max(0.5, float(hysteresis_l))
        self._sdk_sync_grace_sec = max(0.0, float(sdk_sync_grace_sec))
        self._lock = threading.Lock()
        self._manual_override: bool = False
        self._was_on_pit_road: bool = False
        self._was_in_pit_stall: bool = False
        self._last_sent_liters: int | None = None
        self._last_sent_needed: float | None = None
        self._last_sent_at: float = 0.0
        self._last_continuous_lap: int = -1

    @property
    def config(self) -> AutoFuelConfig:
        with self._lock:
            return AutoFuelConfig(
                enabled=self._config.enabled,
                safety_margin_laps=self._config.safety_margin_laps,
                trigger_mode=self._config.trigger_mode,
            )

    @property
    def manual_override_active(self) -> bool:
        with self._lock:
            return self._manual_override

    def update_config(
        self,
        *,
        enabled: bool | None = None,
        safety_margin_laps: float | None = None,
        trigger_mode: str | None = None,
    ) -> AutoFuelConfig:
        with self._lock:
            was_enabled = self._config.enabled
            prev_margin = self._config.safety_margin_laps
            prev_mode = self._config.trigger_mode
            if enabled is not None:
                self._config.enabled = bool(enabled)
            if safety_margin_laps is not None:
                self._config.safety_margin_laps = round(max(0.0, min(5.0, float(safety_margin_laps))), 2)
            if trigger_mode in ("on_pit_entry", "continuous"):
                self._config.trigger_mode = trigger_mode  # type: ignore[assignment]

            if self._config.enabled and not was_enabled:
                self._manual_override = False
                self._last_sent_liters = None
                self._last_sent_needed = None
                self._last_continuous_lap = -1
            elif self._config.safety_margin_laps != prev_margin or self._config.trigger_mode != prev_mode:
                self._last_continuous_lap = -1
                self._last_sent_needed = None

            return AutoFuelConfig(
                enabled=self._config.enabled,
                safety_margin_laps=self._config.safety_margin_laps,
                trigger_mode=self._config.trigger_mode,
            )

    def notify_manual_override(self) -> None:
        """Pausa ajustes automaticos ate a conclusao da proxima parada nos boxes."""
        with self._lock:
            self._manual_override = True

    def reset(self) -> None:
        with self._lock:
            self._manual_override = False
            self._was_on_pit_road = False
            self._was_in_pit_stall = False
            self._last_sent_liters = None
            self._last_sent_needed = None
            self._last_sent_at = 0.0
            self._last_continuous_lap = -1

    def evaluate(self, state: RaceState) -> float | None:
        """Avalia o estado atual e retorna litros enviados (ou None se nenhuma acao ocorreu)."""
        if not state.connected or not state.is_on_track:
            return None
        if "race" not in (state.session_type or "").strip().lower():
            return None

        now = time.monotonic()
        with self._lock:
            entered_pit = state.pit.on_pit_road and not self._was_on_pit_road and not state.pit.in_pit_stall
            exited_stall = self._was_in_pit_stall and not state.pit.in_pit_stall
            self._was_on_pit_road = state.pit.on_pit_road
            self._was_in_pit_stall = state.pit.in_pit_stall

            if exited_stall:
                self._manual_override = False
                self._last_sent_liters = None
                self._last_sent_needed = None
                self._last_continuous_lap = -1

            cfg = self._config
            if not cfg.enabled or self._manual_override:
                return None

            current_scheduled = int(round(state.pit.pit_sv_fuel_l)) if (state.pit.pit_sv_flags & 0x10) else 0
            # Detecta alteracao manual feita diretamente no F4 Black Box do iRacing
            if (
                self._last_sent_liters is not None
                and (now - self._last_sent_at) >= self._sdk_sync_grace_sec
                and current_scheduled != self._last_sent_liters
            ):
                self._manual_override = True
                return None

            should_run = False
            if cfg.trigger_mode == "on_pit_entry":
                should_run = entered_pit
            else:
                if entered_pit or state.timing.current_lap != self._last_continuous_lap:
                    should_run = True

            if not should_run:
                return None

            if state.fuel.avg_per_lap_l is None or state.fuel.avg_per_lap_l <= 0:
                return None

            needed = self._pit.calculate_fuel_to_finish(
                state,
                extra_laps_margin=cfg.safety_margin_laps,
            )
            if needed is None:
                return None

            target_int = max(0, min(200, int(math.ceil(needed)))) if needed > 0.05 else 0
            if self._last_sent_needed is not None and abs(needed - self._last_sent_needed) < self._hysteresis_l:
                self._last_continuous_lap = state.timing.current_lap
                return None
            if (
                self._last_sent_liters is None
                and abs(target_int - current_scheduled) < self._hysteresis_l
                and not (entered_pit and target_int != current_scheduled)
            ):
                self._last_continuous_lap = state.timing.current_lap
                return None

            self._last_sent_liters = target_int
            self._last_sent_needed = needed
            self._last_sent_at = now
            self._last_continuous_lap = state.timing.current_lap
            quiet = cfg.trigger_mode == "continuous" and not entered_pit

        self._pit.set_fuel(float(target_int), announce=not quiet)
        return float(target_int)
