"""Regressoes: alerta falso/perdido de combustivel, classificacao de erros de IA e validacao de entradas."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.actions.command_router import CommandRouter
from src.ai.env_config import is_valid_api_key
from src.ai.providers import ProviderHTTPStatusError, classify_provider_error
from src.audio.alerts import AlertPriority
from src.audio.player import AudioPlayer
from src.rules.engine import RulesEngine
from src.telemetry.state import RaceState, TrackSurface
from src.ui.web_bridge import _build_banner

FUEL_PER_LAP_L = 3.0


def _race_state(
    *,
    level_l: float,
    laps_remain: int | None = None,
    time_remain_sec: float | None = None,
    lap_dist_pct: float = 0.3,
    session_type: str = "Race",
) -> RaceState:
    s = RaceState(
        connected=True,
        is_on_track=True,
        session_type=session_type,
        session_laps_remain=laps_remain,
        session_time_remain_sec=time_remain_sec,
        speed_kph=180.0,
    )
    s.incidents.track_surface = TrackSurface.ON_TRACK
    s.fuel.level_l = level_l
    s.fuel.avg_per_lap_l = FUEL_PER_LAP_L
    s.fuel.laps_remaining = level_l / FUEL_PER_LAP_L
    s.timing.current_lap = 20
    s.timing.lap_dist_pct = lap_dist_pct
    s.timing.best_lap_time_sec = 90.0
    return s


def _started_engine(audio: AudioPlayer | None = None) -> RulesEngine:
    engine = RulesEngine(audio_player=audio)
    engine.evaluate(_race_state(level_l=60.0, laps_remain=15))
    return engine


def _alert_ids(engine: RulesEngine, state: RaceState) -> list[str]:
    return [e.alert_id for e in engine.evaluate(state)]


# --- 1. Combustivel suficiente ate a bandeirada -------------------------------------------------


@pytest.mark.parametrize(
    "state",
    [
        pytest.param(_race_state(level_l=4.4, laps_remain=1), id="ultima-volta"),
        pytest.param(_race_state(level_l=8.0, laps_remain=2), id="faixa-de-aviso"),
        pytest.param(_race_state(level_l=4.4, time_remain_sec=20.0), id="corrida-por-tempo"),
    ],
)
def test_no_fuel_alert_when_tank_reaches_the_finish(state: RaceState) -> None:
    assert _alert_ids(_started_engine(), state) == []
    assert _build_banner(state)["level"] == "clear"


@pytest.mark.parametrize(
    ("state", "alert_id", "level"),
    [
        pytest.param(_race_state(level_l=4.4, laps_remain=5), "fuel_critical", "critical", id="critico"),
        pytest.param(_race_state(level_l=8.0, laps_remain=5), "fuel_low", "warning", id="baixo"),
        pytest.param(_race_state(level_l=4.4), "fuel_critical", "critical", id="fim-desconhecido"),
        pytest.param(
            _race_state(level_l=4.4, laps_remain=1, session_type="Practice"), "fuel_critical", "critical", id="treino"
        ),
    ],
)
def test_fuel_alert_still_fires_when_fuel_is_needed(state: RaceState, alert_id: str, level: str) -> None:
    assert _alert_ids(_started_engine(), state) == [alert_id]
    assert _build_banner(state)["level"] == level


def test_suppressed_fuel_alert_is_not_consumed() -> None:
    engine = _started_engine()
    assert _alert_ids(engine, _race_state(level_l=4.4, laps_remain=1)) == []
    # Corrida estendida: o mesmo tanque deixa de ser suficiente
    assert _alert_ids(engine, _race_state(level_l=4.4, laps_remain=3)) == ["fuel_critical"]


# --- 2. Cooldown global nao pode engolir alertas importantes ------------------------------------


def test_high_priority_alert_survives_global_cooldown(tmp_path: Path) -> None:
    with AudioPlayer(dry_run=True, global_cooldown_sec=60.0, cache_dir=tmp_path) as player:
        engine = _started_engine(player)
        assert player.enqueue_pcm(b"", key="coach_c1", priority=AlertPriority.LOW)
        assert player.wait_until_idle(timeout=5.0)

        assert _alert_ids(engine, _race_state(level_l=8.0, laps_remain=9)) == ["fuel_low"]
        assert player.wait_until_idle(timeout=5.0)
        assert [key for _, key, _ in player.played_history] == ["coach_c1", "fuel_low"]

        # O filtro anti-tagarelice continua valendo para o resto e para repeticoes
        assert player.enqueue_alert("best_lap") is False
        assert player.enqueue_alert("rival_ahead_pit") is False
        assert player.enqueue_alert("fuel_low") is False


# --- 3. Erros de IA classificados pelo codigo HTTP ----------------------------------------------


class _SdkError(Exception):
    """Mesmo formato de google.genai.errors.APIError: atributo code + texto 'codigo STATUS. detalhes'."""

    def __init__(self, code: int, details: str) -> None:
        self.code = code
        super().__init__(f"{code} {details}")


GEMINI_QUOTA = (
    "RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check "
    "your plan and billing details. Please retry in 34.07s.'}}"
)


@pytest.mark.parametrize(
    ("exc", "kind", "cooldown"),
    [
        pytest.param(_SdkError(429, GEMINI_QUOTA), "rate_limit", 34.07, id="gemini-429-cita-billing"),
        pytest.param(RuntimeError(f"429 {GEMINI_QUOTA}"), "rate_limit", 34.07, id="429-so-no-texto"),
        pytest.param(ProviderHTTPStatusError(429, "Limit 6000, Used 5401"), "rate_limit", 60.0, id="429-com-5401"),
        pytest.param(ProviderHTTPStatusError(503, "request 4021 unavailable"), "transient", 20.0, id="503-com-4021"),
        pytest.param(ProviderHTTPStatusError(500, "billing backend down"), "transient", 20.0, id="500-cita-billing"),
        pytest.param(ProviderHTTPStatusError(429, "insufficient_quota"), "fatal", 300.0, id="429-sem-saldo"),
        pytest.param(ProviderHTTPStatusError(402, "x"), "fatal", 300.0, id="402"),
        pytest.param(ProviderHTTPStatusError(401, "x"), "fatal", 300.0, id="401"),
        pytest.param(ProviderHTTPStatusError(403, "x"), "fatal", 300.0, id="403"),
        pytest.param(_SdkError(400, "INVALID_ARGUMENT. API key not valid."), "fatal", 300.0, id="gemini-400-chave"),
        pytest.param(TimeoutError("Read timed out. (read timeout=7.5)"), "transient", 20.0, id="timeout"),
        pytest.param(ValueError("resposta 401 estranha"), "other", 15.0, id="numero-solto"),
    ],
)
def test_provider_errors_are_classified_by_http_status(exc: Exception, kind: str, cooldown: float) -> None:
    got_kind, _msg, got_cooldown = classify_provider_error("Provedor", exc)
    assert (got_kind, got_cooldown) == (kind, cooldown)


# --- 4. Placeholder do .env.example -------------------------------------------------------------


def test_env_example_values_are_never_accepted_as_api_keys() -> None:
    values = dict(
        line.split("=", 1)
        for line in Path(".env.example").read_text(encoding="utf-8").splitlines()
        if "_API_KEY=" in line and not line.startswith("#")
    )
    assert "GEMINI_API_KEY" in values
    assert [name for name, value in values.items() if is_valid_api_key(value)] == []
    assert is_valid_api_key("AIzaSyFakeGemKey1234567890")


# --- 5. Booleanos em texto vindos da IA ---------------------------------------------------------


def test_textual_booleans_from_ai_are_parsed() -> None:
    tires, overlay, lock = CommandRouter.validate_raw_actions(
        [
            {"name": "change_tires", "params": {"lf": "false", "rf": "False", "lr": "true", "rr": True}},
            {"name": "set_overlay", "params": {"target": "radar", "enabled": "false"}},
            {"name": "set_overlays_locked", "params": {"locked": "não"}},
        ]
    )
    assert tires.params == {"lf": False, "rf": False, "lr": True, "rr": True}
    assert overlay.params == {"target": "radar", "enabled": False}
    assert lock.params == {"locked": False}


def test_missing_or_unknown_booleans_use_safe_defaults() -> None:
    tires, overlay = CommandRouter.validate_raw_actions(
        [
            {"name": "change_tires", "params": {"lf": "talvez"}},
            {"name": "set_overlay", "params": {"target": "radar"}},
        ]
    )
    assert tires.params == {"lf": False, "rf": False, "lr": False, "rr": False}
    assert overlay.params["enabled"] is True
