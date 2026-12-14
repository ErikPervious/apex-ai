from __future__ import annotations

from src.telemetry.irating_calc import (
    compute_live_irating_deltas,
    compute_rejoin_status,
    compute_sof,
    format_irating_k,
    parse_license_compact,
    resolve_country_iso,
)


def test_resolve_country_iso() -> None:
    assert resolve_country_iso("Brazil") == "BR"
    assert resolve_country_iso("United States") == "US"
    assert resolve_country_iso("Germany") == "DE"
    assert resolve_country_iso(None, "Iberia") == "ES"
    assert resolve_country_iso(None, "California Club") == "US"
    assert resolve_country_iso("None", "Unaffiliated") == "IR"


def test_parse_license_and_irating_format() -> None:
    assert parse_license_compact("A 4.99") == ("A", "A 5.0")
    assert parse_license_compact("C 3.62") == ("C", "C 3.6")
    assert parse_license_compact("R", 250) == ("R", "R 2.5")
    assert format_irating_k(2450) == "2.5k"
    assert format_irating_k(None) == "-.-k"


def test_sof_and_elo_deltas() -> None:
    grid = [
        (1, 1, 3800),
        (2, 2, 2400),
        (3, 3, 2100),
        (4, 4, 2350),
        (5, 5, 1800),
        (6, 6, 2800),
        (7, 7, 1200),
        (8, 8, 3200),
    ]
    sof = compute_sof([ir for _, _, ir in grid])
    assert 2000 <= sof <= 2800

    deltas = compute_live_irating_deltas(grid)
    assert deltas[2] > deltas[8]
    assert abs(sum(deltas.values())) <= 4


def test_rejoin_helper_transitions() -> None:
    active, gap, count, status = compute_rejoin_status(0.50, 5.0, True, False, True, [(0.485, False, 1.0)], 90.0)
    assert active and status == "hold" and count == 1 and gap is not None and gap < 2.5

    active, gap, _, status = compute_rejoin_status(0.50, 5.0, True, False, True, [(0.46, False, 1.0)], 90.0)
    assert active and status == "caution" and gap is not None and 2.5 <= gap < 5.0

    active, _, _, status = compute_rejoin_status(0.50, 5.0, True, False, True, [(0.40, False, 1.0)], 90.0)
    assert active and status == "clear"

    active, _, _, status = compute_rejoin_status(0.50, 140.0, False, False, True, [(0.49, False, 1.0)], 90.0)
    assert not active and status == "inactive"
