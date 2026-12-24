from __future__ import annotations

from dataclasses import dataclass
import logging
import math
import threading
import time
from typing import Any

from src.audio.player import AudioPlayer
from src.telemetry.base import TelemetryClient
from src.telemetry.iracing_client import IRacingClient
from src.telemetry.state import RaceState

try:
    import irsdk  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover
    irsdk = None

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PitCommandRecord:
    timestamp_sec: float
    command_type: str  # "pit" | "chat_macro"
    action: str
    value: int
    sent_to_sim: bool


class PitController:
    """Controlador de comandos oficiais de box e chat via irsdk_BroadcastMsg.

    Utiliza exclusivamente PitCommand e ChatCommand da SDK oficial do iRacing.
    No modo mock (ou desconectado), registra todos os comandos em historico para teste seguro.
    """

    def __init__(
        self,
        telemetry_client: TelemetryClient,
        audio_player: AudioPlayer | None = None,
        chat_cooldown_sec: float = 3.0,
        announce_confirmations: bool = True,
    ) -> None:
        self._client = telemetry_client
        self._audio = audio_player
        self._chat_cooldown_sec = max(0.5, chat_cooldown_sec)
        self._announce_confirmations = announce_confirmations
        self._last_chat_time: float = 0.0
        self._lock = threading.Lock()
        self._history: list[PitCommandRecord] = []

    @property
    def history(self) -> list[PitCommandRecord]:
        with self._lock:
            return list(self._history)

    def _get_live_sdk(self) -> Any | None:
        if isinstance(self._client, IRacingClient) and self._client.is_connected:
            return self._client.raw_sdk
        return None

    def _send_pit_command(self, mode_name: str, value: int = 0) -> PitCommandRecord:
        with self._lock:
            sdk = self._get_live_sdk()
            sent = False
            if sdk is not None and irsdk is not None:
                mode = getattr(irsdk.PitCommandMode, mode_name)
                sdk.pit_command(mode, int(value))
                sent = True
            else:
                if hasattr(self._client, "apply_mock_pit_command"):
                    self._client.apply_mock_pit_command(mode_name, int(value))
                logger.info("[MOCK PIT] pit_command(%s, %d)", mode_name, value)

            rec = PitCommandRecord(
                timestamp_sec=time.time(),
                command_type="pit",
                action=mode_name,
                value=int(value),
                sent_to_sim=sent,
            )
            self._history.append(rec)
            return rec

    def _announce(self, alert_id: str, announce: bool | None = None) -> None:
        should = self._announce_confirmations if announce is None else bool(announce)
        if should and self._audio is not None:
            self._audio.enqueue_alert(alert_id)

    def clear_all(self, *, announce: bool | None = None) -> PitCommandRecord:
        """Limpa todas as selecoes de servico de box (combustivel, pneus, WS, FR)."""
        rec = self._send_pit_command("clear", 0)
        self._announce("pit_cleared", announce=announce)
        return rec

    def clear_tires(self) -> PitCommandRecord:
        """Desmarca todas as trocas de pneus."""
        return self._send_pit_command("clear_tires", 0)

    def clear_fuel(self) -> PitCommandRecord:
        """Desmarca o reabastecimento."""
        return self._send_pit_command("clear_fuel", 0)

    def set_fuel(self, liters: float, *, announce: bool | None = None) -> PitCommandRecord:
        """Define a quantidade de combustivel a abastecer em litros (inteiro)."""
        clamped = max(0, min(200, int(math.ceil(liters))))
        if clamped == 0:
            rec = self.clear_fuel()
        else:
            rec = self._send_pit_command("fuel", clamped)
        self._announce("pit_confirmed", announce=announce)
        return rec

    def calculate_fuel_to_finish(
        self,
        state: RaceState,
        extra_laps_margin: float = 0.8,
    ) -> float | None:
        """Calcula litros necessarios para terminar a corrida com margem de seguranca."""
        avg = state.fuel.avg_per_lap_l
        if avg is None or avg <= 0:
            return None

        laps_to_go: float | None = None
        if state.session_laps_remain is not None and state.session_laps_remain > 0:
            laps_to_go = float(state.session_laps_remain)
        elif state.session_time_remain_sec is not None and state.session_time_remain_sec > 0:
            ref_lap = state.timing.last_lap_time_sec or state.timing.best_lap_time_sec
            if ref_lap and ref_lap > 10.0:
                laps_to_go = math.ceil(state.session_time_remain_sec / ref_lap)

        if laps_to_go is None:
            return None

        total_needed = (laps_to_go + extra_laps_margin) * avg
        to_add = max(0.0, total_needed - state.fuel.level_l)
        if state.fuel.max_capacity_l is not None:
            max_addable = max(0.0, state.fuel.max_capacity_l - state.fuel.level_l)
            to_add = min(to_add, max_addable)
        return round(to_add, 2)

    def set_fuel_to_finish(self, state: RaceState, extra_laps_margin: float = 0.8) -> float | None:
        """Calcula e envia automaticamente o abastecimento necessario ate o fim da corrida."""
        liters = self.calculate_fuel_to_finish(state, extra_laps_margin=extra_laps_margin)
        if liters is None:
            return None
        self.set_fuel(liters)
        return liters

    def change_tires(
        self,
        *,
        lf: bool = False,
        rf: bool = False,
        lr: bool = False,
        rr: bool = False,
        clear_first: bool = True,
        pressure_kpa: dict[str, int] | None = None,
    ) -> list[PitCommandRecord]:
        """Seleciona troca de pneus individual ou completa (LF, RF, LR, RR).

        pressao em kPa e opcional (0 mantem a pressao atual configurada no carro).
        """
        records: list[PitCommandRecord] = []
        if clear_first:
            records.append(self.clear_tires())

        pressures = pressure_kpa or {}
        selected = [("lf", lf), ("rf", rf), ("lr", lr), ("rr", rr)]
        for wheel, enabled in selected:
            if enabled:
                val = max(0, int(pressures.get(wheel, 0)))
                records.append(self._send_pit_command(wheel, val))

        if any(enabled for _, enabled in selected):
            self._announce("pit_confirmed")
        else:
            self._announce("pit_cleared")
        return records

    def change_all_tires(self, pressure_kpa: dict[str, int] | None = None) -> list[PitCommandRecord]:
        return self.change_tires(lf=True, rf=True, lr=True, rr=True, clear_first=True, pressure_kpa=pressure_kpa)

    def change_left_tires(self) -> list[PitCommandRecord]:
        return self.change_tires(lf=True, lr=True, clear_first=True)

    def change_right_tires(self) -> list[PitCommandRecord]:
        return self.change_tires(rf=True, rr=True, clear_first=True)

    def set_tire_compound(self, compound: str | int) -> PitCommandRecord:
        """Seleciona o composto de pneu no box via irsdk_PitCommand_TC (0=Dry/Slick, 1=Wet/Chuva)."""
        if isinstance(compound, int):
            idx = max(0, min(5, compound))
        else:
            key = str(compound).strip().lower()
            compound_map = {
                "dry": 0,
                "seco": 0,
                "slick": 0,
                "soft": 0,
                "wet": 1,
                "chuva": 1,
                "rain": 1,
                "medium": 1,
                "hard": 2,
            }
            idx = compound_map.get(key, 0)
        rec = self._send_pit_command("tc", idx)
        self._announce("pit_confirmed")
        return rec

    def tearoff_windshield(self) -> PitCommandRecord:
        """Ativa limpeza do para-brisa (tearoff)."""
        rec = self._send_pit_command("ws", 0)
        self._announce("pit_confirmed")
        return rec

    def fast_repair(self) -> PitCommandRecord:
        """Ativa reparo rapido (Fast Repair), se disponivel na sessao."""
        rec = self._send_pit_command("fr", 0)
        self._announce("pit_confirmed")
        return rec

    def send_chat_macro(self, macro_index: int) -> PitCommandRecord | None:
        """Dispara uma macro de chat pre-configurada no iRacing (1 a 15) com protecao anti-spam."""
        if not 1 <= macro_index <= 15:
            raise ValueError("macro_index deve estar entre 1 e 15.")

        now = time.monotonic()
        with self._lock:
            if (now - self._last_chat_time) < self._chat_cooldown_sec:
                return None
            self._last_chat_time = now

            sdk = self._get_live_sdk()
            sent = False
            if sdk is not None and irsdk is not None:
                sdk.chat_command_macro(int(macro_index))
                sent = True
            else:
                logger.info("[MOCK CHAT] chat_command_macro(%d)", macro_index)

            rec = PitCommandRecord(
                timestamp_sec=time.time(),
                command_type="chat_macro",
                action=f"macro_{macro_index}",
                value=int(macro_index),
                sent_to_sim=sent,
            )
            self._history.append(rec)
            return rec
