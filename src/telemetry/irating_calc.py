from __future__ import annotations

import math
from typing import Iterable

# Constante oficial usada na estimativa Elo de SOF e ganho de iRating do iRacing
_IRATING_BR1 = 1600.0 / math.log(2.0)  # ~2308.312


_COUNTRY_NAME_TO_ISO: dict[str, str] = {
    "brazil": "BR",
    "brasil": "BR",
    "hispanoamerica": "AR",
    "hispanic": "ES",
    "argentina": "AR",
    "chile": "CL",
    "colombia": "CO",
    "uruguay": "UY",
    "mexico": "MX",
    "united states": "US",
    "usa": "US",
    "america": "US",
    "canada": "CA",
    "germany": "DE",
    "de-at-ch": "DE",
    "austria": "AT",
    "switzerland": "CH",
    "spain": "ES",
    "iberia": "ES",
    "portugal": "PT",
    "united kingdom": "GB",
    "uk and i": "GB",
    "uk & i": "GB",
    "great britain": "GB",
    "england": "GB",
    "scotland": "GB",
    "wales": "GB",
    "ireland": "IE",
    "france": "FR",
    "italy": "IT",
    "netherlands": "NL",
    "benelux": "NL",
    "belgium": "BE",
    "luxembourg": "LU",
    "sweden": "SE",
    "finland": "FI",
    "norway": "NO",
    "denmark": "DK",
    "scandinavia": "SE",
    "poland": "PL",
    "czech republic": "CZ",
    "czechia": "CZ",
    "hungary": "HU",
    "romania": "RO",
    "greece": "GR",
    "turkey": "TR",
    "ukraine": "UA",
    "russia": "RU",
    "japan": "JP",
    "south korea": "KR",
    "korea": "KR",
    "china": "CN",
    "taiwan": "TW",
    "australia": "AU",
    "australia/nz": "AU",
    "new zealand": "NZ",
    "south africa": "ZA",
    "africa/south africa": "ZA",
    "israel": "IL",
    "united arab emirates": "AE",
    "saudi arabia": "SA",
    "india": "IN",
    "singapore": "SG",
    "thailand": "TH",
    "indonesia": "ID",
    "malaysia": "MY",
    "philippines": "PH",
    "venezuela": "VE",
    "peru": "PE",
    "ecuador": "EC",
    "croatia": "HR",
    "serbia": "RS",
    "bulgaria": "BG",
    "slovakia": "SK",
    "slovenia": "SI",
    "estonia": "EE",
    "latvia": "LV",
    "lithuania": "LT",
    "iceland": "IS",
}

_US_CLUB_KEYWORDS = (
    "california",
    "texas",
    "florida",
    "new york",
    "new england",
    "midwest",
    "mid-south",
    "atlantic",
    "carolina",
    "michigan",
    "ohio",
    "illinois",
    "indiana",
    "pennsylvania",
    "virginia",
    "northwest",
    "west",
    "plains",
    "georgia",
    "tennessee",
    "arizona",
    "colorado",
    "massachusetts",
    "new jersey",
)


def resolve_country_iso(flair_name: str | None, club_name: str | None = None) -> str:
    """Converte FlairName ou ClubName da SDK do iRacing em codigo ISO-2 (ou 'IR' como fallback)."""
    for raw in (flair_name, club_name):
        if not raw:
            continue
        cleaned = str(raw).strip().lower()
        if not cleaned or cleaned in ("none", "iracing", "unaffiliated", "international"):
            continue
        if len(cleaned) == 2 and cleaned.isalpha():
            return cleaned.upper()
        if cleaned in _COUNTRY_NAME_TO_ISO:
            return _COUNTRY_NAME_TO_ISO[cleaned]
        for key, iso in _COUNTRY_NAME_TO_ISO.items():
            if key in cleaned:
                return iso
        for us_kw in _US_CLUB_KEYWORDS:
            if us_kw in cleaned:
                return "US"
    return "IR"


def parse_license_compact(lic_string: str | None, lic_sub_level: int | None = None) -> tuple[str, str]:
    """Retorna (letra_licenca, texto_compacto) no estilo bo2: ex. ('A', 'A 4.9')."""
    raw = (lic_string or "").strip()
    if not raw:
        return "R", "R 2.5"
    parts = raw.split()
    letter = parts[0][0].upper() if parts and parts[0] else "R"
    if letter not in ("P", "W", "A", "B", "C", "D", "R"):
        letter = "R"
    if letter == "W":
        letter = "P"
    sr_val: float | None = None
    if len(parts) >= 2:
        try:
            sr_val = float(parts[1])
        except ValueError:
            sr_val = None
    if sr_val is None and isinstance(lic_sub_level, (int, float)) and lic_sub_level > 0:
        sr_val = float(lic_sub_level) / 100.0
    if sr_val is None:
        return letter, f"{letter} 2.5"
    return letter, f"{letter} {sr_val:.1f}"


def compute_sof(iratings: Iterable[int]) -> int:
    """Calcula o Strength of Field (SOF) oficial exponencial do iRacing."""
    valid = [int(ir) for ir in iratings if ir is not None and int(ir) > 0]
    if not valid:
        return 0
    try:
        denom = sum(math.exp(-ir / _IRATING_BR1) for ir in valid)
        if denom <= 0:
            return int(round(sum(valid) / len(valid)))
        sof = _IRATING_BR1 * math.log(len(valid) / denom)
        return max(0, int(round(sof)))
    except (OverflowError, ValueError):
        return int(round(sum(valid) / len(valid)))


def compute_live_irating_deltas(
    entries: list[tuple[int, int, int]],
) -> dict[int, int]:
    """Calcula o ganho/perda estimado de iRating (±iR) para uma classe.

    Args:
        entries: lista de (car_idx, finish_position, current_irating) ordenada ou nao.

    Returns:
        dict[car_idx, delta_ir] usando modelo Elo par-a-par fiel ao iRacing.
    """
    valid = [(idx, pos, max(1, int(ir))) for idx, pos, ir in entries if pos > 0 and ir is not None and int(ir) > 0]
    n = len(valid)
    if n < 2:
        return {idx: 0 for idx, _, _ in valid}

    valid.sort(key=lambda item: item[1])
    k_factor = 1600.0 / math.log(2.0)
    fudge_scale = 200.0 / float(n)

    exps = [math.exp(-ir / k_factor) for _, _, ir in valid]
    deltas: dict[int, int] = {}

    for i, (idx_i, _pos_i, _ir_i) in enumerate(valid):
        finish_rank = i + 1  # 1-based rank dentro da classe
        expected_score = 0.0
        exp_i = exps[i]
        for j in range(n):
            if i == j:
                continue
            exp_j = exps[j]
            num = (1.0 - exp_i) * exp_j
            den = (1.0 - exp_j) * exp_i + (1.0 - exp_i) * exp_j
            prob_beat = (num / den) if den > 1e-12 else 0.5
            expected_score += prob_beat

        actual_score = float(n - finish_rank)
        raw_delta = (actual_score - expected_score) * fudge_scale
        deltas[idx_i] = int(round(raw_delta))

    return deltas


def format_irating_k(irating: int | None) -> str:
    """Formata iRating no padrao compacto do bo2: ex. 2450 -> '2.5k', 780 -> '0.8k'."""
    if irating is None or irating <= 0:
        return "-.-k"
    return f"{irating / 1000.0:.1f}k"


def compute_rejoin_status(
    player_lap_dist_pct: float,
    player_speed_kph: float,
    player_off_track: bool,
    player_on_pit_road: bool,
    player_in_world: bool,
    other_cars: list[tuple[float, bool, float]],
    ref_lap_time_sec: float,
) -> tuple[bool, float | None, int, str]:
    """Calcula status do Rejoin Helper (ativo quando parado ou fora da pista).

    Args:
        other_cars: lista de (lap_dist_pct, on_pit_road, speed_est_factor)

    Returns:
        (active, nearest_gap_sec, cars_approaching, status)
        status in {'inactive', 'clear', 'caution', 'hold'}
    """
    if not player_in_world or player_on_pit_road:
        return False, None, 0, "inactive"

    is_stopped_or_slow = player_speed_kph < 22.0
    active = player_off_track or is_stopped_or_slow
    if not active:
        return False, None, 0, "inactive"

    ref_lap = max(35.0, float(ref_lap_time_sec or 90.0))
    nearest_gap: float | None = None
    approaching_count = 0

    for car_dist, car_in_pit, _ in other_cars:
        if car_in_pit or car_dist < 0.0:
            continue
        behind_pct = (player_lap_dist_pct - car_dist) % 1.0
        if 0.0005 <= behind_pct <= 0.22:
            gap_sec = behind_pct * ref_lap
            if gap_sec <= 12.0:
                approaching_count += 1
            if nearest_gap is None or gap_sec < nearest_gap:
                nearest_gap = gap_sec

    if nearest_gap is None or nearest_gap >= 5.0:
        return True, nearest_gap, approaching_count, "clear"
    if nearest_gap >= 2.5:
        return True, nearest_gap, approaching_count, "caution"
    return True, nearest_gap, approaching_count, "hold"
