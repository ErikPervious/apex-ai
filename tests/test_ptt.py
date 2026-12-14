from __future__ import annotations

from unittest.mock import patch

from src.input.ptt import (
    PttInput,
    PushToTalkMonitor,
    capture_next_ptt_binding,
    format_ptt_binding,
    parse_ptt_binding,
    parse_ptt_combo,
)


def test_parse_and_format_single_ptt_bindings() -> None:
    assert parse_ptt_binding("joy:0:btn:5") == ("joy", 0, 5)
    assert format_ptt_binding("joy:0:btn:5") == "Volante #1 · Botão 5"

    assert parse_ptt_combo("joy:0:pov:up") == (PttInput("joy_pov", 0, "up"),)
    assert format_ptt_binding("joy:0:pov:up") == "Volante #1 · D-Pad ↑"

    assert parse_ptt_binding("key:v") == ("key", "v", 0)
    assert format_ptt_binding("key:v") == "Tecla V"

    assert parse_ptt_binding("key:alt_r") == ("key", "alt_r", 0)
    assert format_ptt_binding("key:alt_r") == "Tecla ALT R"

    assert parse_ptt_binding(None) == ("none", "", 0)
    assert format_ptt_binding(None) == "Nenhum botão configurado"
    assert parse_ptt_binding("joy:0:btn:99") == ("none", "", 0)


def test_parse_and_format_combo_ptt_bindings() -> None:
    combo = parse_ptt_combo("joy:0:btn:11+joy:0:btn:1")
    assert combo == (PttInput("joy_btn", 0, 11), PttInput("joy_btn", 0, 1))
    assert parse_ptt_binding("joy:0:btn:11+joy:0:btn:1") == ("combo", "joy:0:btn:11+joy:0:btn:1", 2)
    assert format_ptt_binding("joy:0:btn:11+joy:0:btn:1") == "Volante #1 · Botão 11 + Botão 1"

    assert format_ptt_binding("joy:0:btn:11+joy:0:btn:1+joy:0:pov:up") == "Volante #1 · Botão 11 + Botão 1 + D-Pad ↑"
    assert format_ptt_binding("key:ctrl_l+key:space") == "Teclas CTRL L + SPACE"
    assert format_ptt_binding("joy:0:btn:11+key:v") == "Volante #1 B11 + Tecla V"

    # Qualquer token invalido invalida o combo inteiro
    assert parse_ptt_combo("joy:0:btn:11+joy:0:btn:99") == ()


def test_ptt_monitor_combo_requires_all_buttons() -> None:
    events: list[str] = []
    mon = PushToTalkMonitor(
        binding="joy:0:btn:11+joy:0:btn:1",
        on_press=lambda: events.append("down"),
        on_release=lambda: events.append("up"),
    )
    rsb = PttInput("joy_btn", 0, 11)
    btn_a = PttInput("joy_btn", 0, 1)
    mon._required = frozenset((rsb, btn_a))

    # Segurar so RSB nao dispara
    mon._set_input_state(rsb, True)
    assert events == []
    assert not mon.is_held

    # Segurar so A nao dispara
    mon._set_input_state(rsb, False)
    mon._set_input_state(btn_a, True)
    assert events == []

    # Segurar RSB + A dispara down uma unica vez
    mon._set_input_state(rsb, True)
    mon._set_input_state(btn_a, True)
    assert events == ["down"]
    assert mon.is_held

    # Soltar A encerra o PTT (envia fala) mesmo se RSB continuar segurado
    mon._set_input_state(btn_a, False)
    assert events == ["down", "up"]
    assert not mon.is_held

    # Pressionar A novamente com RSB segurado reativa o PTT
    mon._set_input_state(btn_a, True)
    assert events == ["down", "up", "down"]

    # Soltar os dois dispara up uma unica vez
    mon._apply_batch_states(((rsb, False), (btn_a, False)))
    assert events == ["down", "up", "down", "up"]


def test_capture_combo_sequence_wheel() -> None:
    class _FakeWinMM:
        @staticmethod
        def joyGetNumDevs() -> int:
            return 1

    # Sequencia simulando usuario segurando RSB (btn 11), depois A (btn 1), depois soltando ambos.
    bit_rsb = 1 << 10
    bit_a = 1 << 0
    frames = iter(
        [
            (0, None),  # baseline
            (0, None),
            (bit_rsb, None),  # aperta RSB
            (bit_rsb, None),
            (bit_rsb | bit_a, None),  # aperta A junto com RSB
            (bit_rsb | bit_a, None),
            (bit_rsb, None),  # solta A
            (0, None),  # solta RSB -> confirma combo
        ]
    )
    progress: list[str] = []

    def _fake_read(_winmm, _jid: int):
        return next(frames, (0, None))

    with (
        patch("src.input.ptt._get_winmm", return_value=_FakeWinMM()),
        patch("src.input.ptt._read_joy_state", side_effect=_fake_read),
        patch("src.input.ptt.pynput_kb", None),
    ):
        captured = capture_next_ptt_binding(timeout_sec=3.0, on_progress=progress.append)

    assert captured == "joy:0:btn:11+joy:0:btn:1"
    assert progress == ["joy:0:btn:11", "joy:0:btn:11+joy:0:btn:1"]
