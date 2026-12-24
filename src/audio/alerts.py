from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum


class AlertPriority(IntEnum):
    """Prioridade na fila de radio (menor numero = maior prioridade)."""

    CRITICAL = 0  # Combustivel critico, aviso de box imediato
    HIGH = 1      # Combustivel baixo, chuva, limite de incidentes, confirmacao de pit
    NORMAL = 2    # Rival nos boxes, resposta sob demanda da IA
    LOW = 3       # Melhor volta pessoal, dicas de ritmo/ABS


@dataclass(frozen=True, slots=True)
class FixedAlert:
    alert_id: str
    text: str
    priority: AlertPriority
    cooldown_sec: float = 20.0
    category: str = "general"


FIXED_ALERTS: dict[str, FixedAlert] = {
    "fuel_low": FixedAlert(
        alert_id="fuel_low",
        text="Atenção, combustível baixo. Três voltas restantes.",
        priority=AlertPriority.HIGH,
        cooldown_sec=45.0,
        category="fuel",
    ),
    "fuel_critical": FixedAlert(
        alert_id="fuel_critical",
        text="Combustível crítico! Box nesta volta.",
        priority=AlertPriority.CRITICAL,
        cooldown_sec=25.0,
        category="fuel",
    ),
    "best_lap": FixedAlert(
        alert_id="best_lap",
        text="Melhor volta pessoal! Excelente ritmo.",
        priority=AlertPriority.LOW,
        cooldown_sec=30.0,
        category="pace",
    ),
    "incident_warning": FixedAlert(
        alert_id="incident_warning",
        text="Mais um incidente registrado. Mantenha o carro limpo.",
        priority=AlertPriority.NORMAL,
        cooldown_sec=20.0,
        category="incidents",
    ),
    "incident_near_limit": FixedAlert(
        alert_id="incident_near_limit",
        text="Atenção, você está perto do limite de incidentes. Evite off-tracks.",
        priority=AlertPriority.CRITICAL,
        cooldown_sec=45.0,
        category="incidents",
    ),
    "rain_starting": FixedAlert(
        alert_id="rain_starting",
        text="Começando a garoar na pista. Atenção à aderência.",
        priority=AlertPriority.HIGH,
        cooldown_sec=60.0,
        category="weather",
    ),
    "track_wet": FixedAlert(
        alert_id="track_wet",
        text="Pista ficando molhada. Avalie troca para pneus de chuva.",
        priority=AlertPriority.HIGH,
        cooldown_sec=60.0,
        category="weather",
    ),
    "track_drying": FixedAlert(
        alert_id="track_drying",
        text="Pista secando. Fique atento ao momento de voltar para slicks.",
        priority=AlertPriority.NORMAL,
        cooldown_sec=60.0,
        category="weather",
    ),
    "rival_ahead_pit": FixedAlert(
        alert_id="rival_ahead_pit",
        text="Carro da frente entrou nos boxes. Ar limpo, acelera!",
        priority=AlertPriority.NORMAL,
        cooldown_sec=45.0,
        category="rivals",
    ),
    "rival_behind_pit": FixedAlert(
        alert_id="rival_behind_pit",
        text="Carro de trás entrou nos boxes.",
        priority=AlertPriority.LOW,
        cooldown_sec=45.0,
        category="rivals",
    ),
    "pit_confirmed": FixedAlert(
        alert_id="pit_confirmed",
        text="Configuração de box confirmada.",
        priority=AlertPriority.HIGH,
        cooldown_sec=5.0,
        category="pit",
    ),
    "pit_cleared": FixedAlert(
        alert_id="pit_cleared",
        text="Serviços de box limpos.",
        priority=AlertPriority.HIGH,
        cooldown_sec=5.0,
        category="pit",
    ),
    "abs_heavy": FixedAlert(
        alert_id="abs_heavy",
        text="ABS atuando forte nas freadas. Cuide dos pneus dianteiros.",
        priority=AlertPriority.LOW,
        cooldown_sec=45.0,
        category="pace",
    ),
    "yellow_flag": FixedAlert(
        alert_id="yellow_flag",
        text="Bandeira amarela à frente. Atenção na pista.",
        priority=AlertPriority.HIGH,
        cooldown_sec=20.0,
        category="flags",
    ),
    "blue_flag": FixedAlert(
        alert_id="blue_flag",
        text="Bandeira azul. Carro mais rápido se aproximando.",
        priority=AlertPriority.NORMAL,
        cooldown_sec=25.0,
        category="flags",
    ),
    "white_flag": FixedAlert(
        alert_id="white_flag",
        text="Última volta! Mantenha o foco até a bandeirada.",
        priority=AlertPriority.HIGH,
        cooldown_sec=120.0,
        category="flags",
    ),
    "black_flag": FixedAlert(
        alert_id="black_flag",
        text="Atenção, bandeira preta recebida! Verifique a penalidade.",
        priority=AlertPriority.CRITICAL,
        cooldown_sec=30.0,
        category="flags",
    ),
    "pit_limiter_off": FixedAlert(
        alert_id="pit_limiter_off",
        text="Atenção! Limitador de box desligado, reduza a velocidade!",
        priority=AlertPriority.CRITICAL,
        cooldown_sec=12.0,
        category="pit",
    ),
}
