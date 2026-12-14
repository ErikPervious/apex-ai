from __future__ import annotations

from abc import ABC, abstractmethod

from src.telemetry.state import RaceState


class TelemetryClient(ABC):
    """Interface comum para leitura de telemetria (iRacing real ou Mock)."""

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """Indica se a fonte de telemetria esta ativa e conectada."""

    @abstractmethod
    def connect(self) -> bool:
        """Tenta iniciar a conexao com a fonte de telemetria."""

    @abstractmethod
    def disconnect(self) -> None:
        """Encerra a conexao de forma limpa."""

    @abstractmethod
    def read_state(self) -> RaceState:
        """Le o snapshot mais recente de telemetria e retorna um RaceState."""
