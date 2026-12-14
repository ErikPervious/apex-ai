from __future__ import annotations

from src.actions.command_router import CommandRouter
from src.actions.pit_controller import PitController
from src.telemetry.mock_client import MockTelemetryClient
from src.telemetry.state import decode_pit_service_plan


def _make_harness() -> tuple[MockTelemetryClient, PitController, CommandRouter]:
    client = MockTelemetryClient()
    client.connect()
    pit = PitController(telemetry_client=client, audio_player=None, announce_confirmations=False)
    router = CommandRouter()
    return client, pit, router


def test_exclusive_fuel_clears_default_tires_and_windshield() -> None:
    client, pit, router = _make_harness()
    state = client.read_state()
    initial_plan = decode_pit_service_plan(state.pit.pit_sv_flags, state.pit.pit_sv_fuel_l)
    assert len(initial_plan["tires"]) == 4
    assert initial_plan["windshield_tearoff"] is True

    res = router.try_handle_local("Quero entrar no box e apenas abastecer 50", state, pit)
    assert res.handled

    after = client.read_state()
    plan = decode_pit_service_plan(after.pit.pit_sv_flags, after.pit.pit_sv_fuel_l)
    assert plan["fuel_enabled"] is True
    assert plan["fuel_liters"] == 50.0
    assert plan["tires"] == []
    assert plan["windshield_tearoff"] is False
    assert plan["fast_repair"] is False


def test_additive_front_tires_preserves_scheduled_fuel() -> None:
    client, pit, router = _make_harness()
    router.try_handle_local("apenas abastecer 50", client.read_state(), pit)
    res = router.try_handle_local("Troca só os dois pneus dianteiros", client.read_state(), pit)
    assert res.handled

    after = client.read_state()
    plan = decode_pit_service_plan(after.pit.pit_sv_flags, after.pit.pit_sv_fuel_l)
    assert plan["fuel_enabled"] is True
    assert plan["fuel_liters"] == 50.0
    assert plan["tires"] == ["LF", "RF"]


def test_fuel_safety_cap_limits_to_tank_capacity() -> None:
    client, pit, router = _make_harness()
    res = router.try_handle_local("Coloca 200 litros e ativa reparo rápido", client.read_state(), pit)
    assert res.handled

    after = client.read_state()
    plan = decode_pit_service_plan(after.pit.pit_sv_flags, after.pit.pit_sv_fuel_l)
    assert plan["fuel_liters"] == 100.0
    assert plan["fast_repair"] is True


def test_pit_schedule_question_never_executes_actions() -> None:
    client, pit, router = _make_harness()
    for question in (
        "O que vamos fazer no box?",
        "O que está programado para o box agora?",
        "O que tem marcado no pit?",
    ):
        res = router.try_handle_local(question, client.read_state(), pit)
        assert not res.handled
    assert pit.history == []


def test_chat_macro_and_clear_all() -> None:
    client, pit, router = _make_harness()
    res_chat = router.try_handle_local("Avisa no chat que estou entrando nos boxes", client.read_state(), pit)
    assert res_chat.handled
    assert pit.history[-1].action == "macro_1"

    res_clear = router.try_handle_local("Limpa todas as seleções do box", client.read_state(), pit)
    assert res_clear.handled
    after = client.read_state()
    plan = decode_pit_service_plan(after.pit.pit_sv_flags, after.pit.pit_sv_fuel_l)
    assert plan["has_any_service"] is False
