"""Rodizio de chaves e modelos: varias chaves por provedor, espera real e ordem de failover."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import time
from types import SimpleNamespace

import pytest
import requests

from src.ai import strategist as strategist_mod
from src.ai.env_config import api_key_id, get_env_api_keys, save_env_api_key, save_env_api_keys
from src.ai.providers import (
    PROVIDER_MAP,
    OpenAICompatClient,
    ProviderHTTPStatusError,
    classify_provider_error,
    parse_retry_delay,
)
from src.ai.strategist import RaceStrategist
from src.audio.voice_listener import WakeWordVoiceListener
from src.diagnostics.crash_reporter import sanitize_text
from src.main import RaceEngineerApp
from src.telemetry.mock_client import MockTelemetryClient
from src.telemetry.monitor import load_settings

G1, G2 = "gsk_PrimeiraChave1234567890aaaa", "gsk_SegundaChave1234567890bbbb"
A1, A2 = "AIzaPrimeiraChave1234567890cccc", "AIzaSegundaChave1234567890dddd"
R1, R2 = "sk-or-v1-PrimeiraChave1234567890eeee", "sk-or-v1-SegundaChave1234567890ffff"
GROQ_MODELS = list(PROVIDER_MAP["groq"].suggested_models)
QUESTION = "vale a pena forcar agora?"
OK = '{"reply":"Na escuta.","actions":[]}'


@pytest.fixture(autouse=True)
def _clean_env():
    def _ours() -> dict[str, str]:
        return {k: v for k, v in os.environ.items() if re.search(r"_API_KEY(_\d+)?$", k)}

    saved = _ours()
    for name in saved:
        del os.environ[name]
    yield
    for name in _ours():
        del os.environ[name]
    os.environ.update(saved)


class _Clock:
    """Substitui o modulo time do estrategista com um relogio que so anda quando o teste manda."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def __getattr__(self, name: str):
        return getattr(time, name)


class _Radio:
    """Estrategista com provedores falsos: registra cada chamada e responde conforme `rule`."""

    def __init__(self, monkeypatch, keys: dict[str, list[str]], priority: list[str]) -> None:
        self.clock = _Clock()
        monkeypatch.setattr(strategist_mod, "time", self.clock)
        monkeypatch.setattr(strategist_mod, "_has_gemini_sdk", lambda: True)
        self.strat = RaceStrategist(provider_priority=priority, provider_keys=keys)
        self.calls: list[tuple[str, str, str]] = []
        self.rule = lambda pid, key, model: None
        self.state = MockTelemetryClient().read_state()
        monkeypatch.setattr(self.strat._openai_client, "chat_completion", self._openai)
        monkeypatch.setattr(self.strat, "_call_gemini_structured", self._gemini)

    def _hit(self, pid: str, key: str, model: str) -> None:
        self.calls.append((pid, key, model))
        exc = self.rule(pid, key, model)
        if exc is not None:
            raise exc

    def _openai(self, *, provider_id: str, api_key: str, model: str, **_kwargs) -> str:
        self._hit(provider_id, api_key, model)
        return OK

    def _gemini(self, _question: str, _context: str):
        self._hit("gemini", self.strat._gemini_call.key, "gemini")
        return "Na escuta.", []

    def ask(self) -> str:
        self.calls.clear()
        return self.strat.ask(QUESTION, self.state, speak=False).source

    def provider(self, pid: str) -> dict:
        return next(p for p in self.strat.get_providers_public_state()["providers"] if p["id"] == pid)


def _limit(wait: str = "10m0s") -> ProviderHTTPStatusError:
    return ProviderHTTPStatusError(429, f"Rate limit reached. Please try again in {wait}.")


# --- Armazenamento -----------------------------------------------------------------------------


def test_env_keeps_any_number_of_keys_and_other_lines(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("# meu\nGROQ_API_KEY=gsk_antiga_1234567890\nOUTRA=1\nXAI_API_KEY=xai-fica-1234567890\n", encoding="utf-8")
    many = [f"gsk_chave_{i:02d}_1234567890" for i in range(1, 13)]

    assert save_env_api_keys("GROQ_API_KEY", [*many, many[0], "  ", "your_groq_api_key_here"], env) == many
    lines = env.read_text(encoding="utf-8").splitlines()
    assert lines[:3] == ["# meu", f"GROQ_API_KEY={many[0]}", f"GROQ_API_KEY_2={many[1]}"]
    assert lines[-2:] == ["OUTRA=1", "XAI_API_KEY=xai-fica-1234567890"]
    assert get_env_api_keys("GROQ_API_KEY") == many  # _10 vem depois de _9, nao de _1

    # Remover do meio renumera e nao deixa chave orfa no arquivo nem no ambiente
    save_env_api_keys("GROQ_API_KEY", [many[0], many[5]], env)
    assert get_env_api_keys("GROQ_API_KEY") == [many[0], many[5]]
    assert env.read_text(encoding="utf-8").count("GROQ_API_KEY") == 2

    save_env_api_keys("GROQ_API_KEY", [], env)
    assert get_env_api_keys("GROQ_API_KEY") == []
    assert "GROQ_API_KEY=\n" in env.read_text(encoding="utf-8")


def test_single_key_env_still_works(tmp_path: Path) -> None:
    save_env_api_key("GROQ_API_KEY", G1, tmp_path / ".env")
    assert RaceStrategist(env_path=tmp_path / ".env").get_provider_keys("groq") == [G1]


# --- Tempo de espera ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("Please try again in 3.75s.", 3.75),
        ("Please try again in 14m24.5s. Need more tokens?", 864.5),
        ("try again in 1h2m3s", 3723.0),
        ("try again in 750ms", 0.75),
        ("quota exceeded, please retry in 45.2s", 45.2),
        ("'retryDelay': '34s'", 34.0),
        ("Rate limit reached", None),
    ],
)
def test_reads_wait_time_from_provider_message(text: str, seconds: float | None) -> None:
    assert parse_retry_delay(text) == (pytest.approx(seconds) if seconds is not None else None)


def test_rate_limit_waits_what_the_provider_asked() -> None:
    def _wait(exc: Exception) -> float:
        kind, _msg, sec = classify_provider_error("X", exc)
        assert kind == "rate_limit"
        return sec

    assert _wait(_limit("3.75s")) == pytest.approx(3.75)
    assert _wait(_limit("14m24s")) == pytest.approx(864.0)
    assert _wait(_limit("20h")) == 3600.0  # reavalia pelo menos de hora em hora
    assert _wait(ProviderHTTPStatusError(429, "limite", retry_after="7")) == 7.0
    assert _wait(ProviderHTTPStatusError(429, "limite", retry_after="Wed, 21 Oct 2026 07:28:00 GMT")) == 60.0
    # O tempo aparece depois do trecho que guardamos do corpo
    assert _wait(ProviderHTTPStatusError(429, "x" * 400 + " try again in 9s")) == 9.0
    # Cota diaria do Gemini vem com retryDelay de segundos
    assert _wait(RuntimeError("429 RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProject 'retryDelay': '12s'")) == 900.0


def test_http_client_forwards_retry_after_header(monkeypatch) -> None:
    resp = requests.Response()
    resp.status_code = 429
    resp._content = json.dumps({"error": {"message": "limite"}}).encode()
    resp.headers["Retry-After"] = "12"
    client = OpenAICompatClient()
    monkeypatch.setattr(client, "_get_session", lambda _pid: SimpleNamespace(post=lambda *_a, **_k: resp))
    with pytest.raises(ProviderHTTPStatusError) as err:
        client.chat_completion(
            provider_id="groq", base_url="http://x", api_key=G1, model="m", system_prompt="", user_prompt="oi"
        )
    assert err.value.retry_after_sec == 12.0


# --- Ordem do rodizio --------------------------------------------------------------------------


def test_uses_every_model_and_key_before_next_provider(monkeypatch) -> None:
    radio = _Radio(monkeypatch, {"groq": [G1, G2], "gemini": [A1, A2]}, ["groq", "gemini"])
    radio.rule = lambda pid, key, model: _limit() if (pid, key) != ("gemini", A2) else None

    assert radio.ask() == "gemini"
    assert radio.calls == [
        *(("groq", G1, m) for m in GROQ_MODELS),
        *(("groq", G2, m) for m in GROQ_MODELS),
        ("gemini", A1, "gemini"),
        ("gemini", A2, "gemini"),
    ]
    # Na pergunta seguinte ninguem em espera e chamado de novo
    assert radio.ask() == "gemini"
    assert radio.calls == [("gemini", A2, "gemini")]
    assert radio.strat.last_api_error is None


def test_next_question_continues_on_the_key_that_still_has_quota(monkeypatch) -> None:
    radio = _Radio(monkeypatch, {"groq": [G1, G2]}, ["groq"])
    radio.rule = lambda _pid, key, _model: _limit("5m0s") if key == G1 else None
    assert radio.ask() == "groq"
    assert radio.ask() == "groq"
    assert radio.calls == [("groq", G2, GROQ_MODELS[0])]
    assert radio.provider("groq")["status"] == "ok"

    radio.clock.now += 301  # a espera da 1a chave terminou: volta a ter prioridade
    radio.rule = lambda *_a: None
    radio.ask()
    assert radio.calls == [("groq", G1, GROQ_MODELS[0])]


def test_returns_to_groq_after_gemini_before_other_providers(monkeypatch) -> None:
    keys = {"groq": [G1], "gemini": [A1], "openrouter": [R1]}
    radio = _Radio(monkeypatch, keys, ["groq", "gemini", "openrouter"])

    def _rule(pid: str, _key: str, _model: str):
        if pid == "gemini":
            radio.clock.now += 5  # enquanto o Gemini falha, a espera de 3 s da Groq termina
        return _limit("3s") if pid == "groq" else _limit() if pid == "gemini" else None

    radio.rule = _rule
    assert radio.ask() == "openrouter"
    assert [pid for pid, _k, _m in radio.calls] == ["groq"] * 3 + ["gemini"] + ["groq"] * 3 + ["openrouter"]


def test_skips_groq_retry_while_it_is_still_waiting(monkeypatch) -> None:
    keys = {"groq": [G1], "gemini": [A1], "openrouter": [R1]}
    radio = _Radio(monkeypatch, keys, ["groq", "gemini", "openrouter"])
    radio.rule = lambda pid, *_a: _limit() if pid != "openrouter" else None
    assert radio.ask() == "openrouter"
    assert [pid for pid, _k, _m in radio.calls] == ["groq"] * 3 + ["gemini", "openrouter"]


def test_stops_when_every_option_keeps_failing(monkeypatch) -> None:
    radio = _Radio(monkeypatch, {"groq": [G1, G2]}, ["groq"])

    def _rule(*_a):
        radio.clock.now += 60  # toda espera ja terminou quando a proxima chamada e escolhida
        return _limit("1s")

    radio.rule = _rule
    assert radio.ask() == "local_fallback"
    assert len(radio.calls) == 2 * len(GROQ_MODELS) * 2


def test_refused_key_skips_its_other_models(monkeypatch) -> None:
    radio = _Radio(monkeypatch, {"groq": [G1, G2]}, ["groq"])
    radio.rule = lambda _pid, key, _m: ProviderHTTPStatusError(401, "invalid_api_key") if key == G1 else None
    assert radio.ask() == "groq"
    assert radio.calls == [("groq", G1, GROQ_MODELS[0]), ("groq", G2, GROQ_MODELS[0])]
    first, second = radio.provider("groq")["keys"]
    assert (first["status"], second["status"]) == ("error", "ready")
    assert "401" in first["error"] and second["active_model"] == GROQ_MODELS[0]


def test_unavailable_model_is_skipped_for_all_keys(monkeypatch) -> None:
    radio = _Radio(monkeypatch, {"groq": [G1, G2]}, ["groq"])
    radio.rule = lambda _pid, _key, model: (
        ProviderHTTPStatusError(404, "model does not exist") if model == GROQ_MODELS[0] else None
    )
    assert radio.ask() == "groq"
    assert radio.calls == [("groq", G1, GROQ_MODELS[0]), ("groq", G1, GROQ_MODELS[1])]


def test_no_connection_does_not_waste_time_on_other_keys(monkeypatch) -> None:
    radio = _Radio(monkeypatch, {"groq": [G1, G2], "gemini": [A1]}, ["groq", "gemini"])
    radio.rule = lambda pid, *_a: requests.ConnectTimeout("connection timed out") if pid == "groq" else None
    assert radio.ask() == "gemini"
    assert len(radio.calls) == 2


def test_openrouter_limit_is_shared_but_refused_key_moves_on(monkeypatch) -> None:
    radio = _Radio(monkeypatch, {"openrouter": [R1, R2]}, ["openrouter"])
    radio.rule = lambda *_a: _limit()
    assert radio.ask() == "local_fallback"
    assert [key for _p, key, _m in radio.calls] == [R1]

    radio.clock.now += 3600
    radio.rule = lambda _p, key, _m: ProviderHTTPStatusError(402, "payment required") if key == R1 else None
    assert radio.ask() == "openrouter"
    assert [key for _p, key, _m in radio.calls] == [R1, R2]


def test_debrief_uses_the_same_rotation(monkeypatch) -> None:
    radio = _Radio(monkeypatch, {"groq": [G1, G2]}, ["groq"])
    radio.rule = lambda _pid, key, _model: _limit() if key == G1 else None
    session = {"car": "GT3", "track": "Interlagos", "session_type": "Race", "laps": [], "corner_summary": []}
    assert radio.strat.generate_post_race_debrief(session) == OK
    assert radio.calls[-1] == ("groq", G2, GROQ_MODELS[0])


def test_gemini_client_is_built_with_the_key_in_use(monkeypatch) -> None:
    fake = SimpleNamespace(Client=type("Client", (), {"__init__": lambda self, api_key, **_k: setattr(self, "k", api_key)}))
    monkeypatch.setattr(strategist_mod, "_load_gemini_sdk", lambda: (fake, SimpleNamespace()))
    strat = RaceStrategist(provider_keys={"gemini": [A1, A2]})
    assert strat._get_client().k == A1
    strat._gemini_call.key = A2
    assert strat._get_client().k == A2
    assert strat._get_client() is strat._get_client()


# --- Interface ---------------------------------------------------------------------------------


def test_public_state_shows_waits_and_never_the_keys(monkeypatch) -> None:
    radio = _Radio(monkeypatch, {"groq": [G1, G2]}, ["groq"])
    radio.rule = lambda _pid, key, model: _limit("2m0s") if (key, model) == (G1, GROQ_MODELS[0]) else None
    radio.ask()
    groq = radio.provider("groq")
    first = groq["keys"][0]
    assert first["masked"] == "gsk_••••aaaa" and first["active_model"] == GROQ_MODELS[1]
    assert [m["status"] for m in first["models"]] == ["cooldown", "ready", "ready"]
    assert first["models"][0]["cooldown_remaining_sec"] == 120
    dumped = json.dumps(radio.strat.get_providers_public_state())
    assert G1 not in dumped and G2 not in dumped


def test_settings_add_and_remove_keys_by_id(tmp_path: Path) -> None:
    settings = load_settings(Path("config/settings.default.yaml"))
    settings["obs"] = {"enabled": False, "port": 14757}
    settings["companion"] = {"enabled": False, "port": 14787, "allow_controls": False, "pin": ""}
    settings["voice"]["enabled"] = False
    cfg_path, env_path = tmp_path / "settings.yaml", tmp_path / ".env"
    app = RaceEngineerApp(
        settings=settings, config_path=cfg_path, env_path=env_path, mode="mock", dry_run_audio=True, enable_voice=False
    )

    def _patch(**groq: object) -> list[str]:
        app.apply_settings_update({"ai": {"providers": {"groq": groq}}})
        saved = app.strategist.get_provider_keys("groq")
        assert saved == get_env_api_keys("GROQ_API_KEY")
        return saved

    assert _patch(add_keys=[G1, G2]) == [G1, G2]
    assert _patch(add_keys=[G1, ""]) == [G1, G2]  # repetida ou vazia nao entra
    assert _patch(enabled=True) == [G1, G2]  # salvar outra opcao nao mexe nas chaves
    assert app.strategist.test_provider("groq", key_id="nao-existe")["ok"] is False
    assert _patch(remove_key_ids=[api_key_id(G1)], add_keys=["gsk_Terceira1234567890"]) == [G2, "gsk_Terceira1234567890"]
    assert _patch(api_key=G1) == [G1, "gsk_Terceira1234567890"]  # campo antigo troca so a 1a
    yaml_text = cfg_path.read_text(encoding="utf-8")
    assert "gsk_" not in yaml_text and "add_keys" not in yaml_text
    assert G1 in env_path.read_text(encoding="utf-8") and G2 not in env_path.read_text(encoding="utf-8")


def test_testing_a_saved_key_uses_that_key(monkeypatch) -> None:
    radio = _Radio(monkeypatch, {"groq": [G1, G2]}, ["groq"])
    assert radio.strat.test_provider("groq", key_id=api_key_id(G2))["ok"] is True
    assert radio.calls == [("groq", G2, GROQ_MODELS[0])]


def test_crash_report_redacts_numbered_and_new_format_keys() -> None:
    clean = sanitize_text("GROQ_API_KEY_12=segredo-curto\nerro com AQ.Ab8RN6SegredoGemini1234567890")
    assert "segredo-curto" not in clean and "SegredoGemini" not in clean


def test_voz_groq_recebe_uma_chave_valida_e_nao_a_lista():
    strat = RaceStrategist(provider_priority=["groq"], provider_keys={"groq": [G1, G2]})
    assert strat.get_provider_key(" GROQ ") == G1
    assert strat.get_provider_key("gemini") == ""
    assert strat.get_provider_key("desconhecido") == ""

    voice = WakeWordVoiceListener(get_groq_api_key=lambda: strat.get_provider_key("groq"))
    assert voice._get_valid_groq_key() == G1

    strat.configure_providers(provider_keys={"groq": []})
    assert strat.get_provider_key("groq") == ""
    assert voice.groq_key_available is False
