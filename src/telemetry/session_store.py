from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import statistics
from typing import Any
import unicodedata


VALID_ENVS = ("online_official", "online_unofficial", "offline", "mock")


def slugify(text: str, max_len: int = 48) -> str:
    nfkd = unicodedata.normalize("NFKD", text.lower())
    ascii_txt = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_txt).strip("_")
    return (slug[:max_len].strip("_")) or "unknown"


class SessionStore:
    """Gerencia o historico persistente organizado por Carro / Pista / Ambiente (Online Oficial vs Offline).

    Estrutura:
      data/sessions/<carro>/<pista>/
        profile.json                              # PBs, consistencia, comparativo Online vs Offline
        online_official/<data>_<tipo>_telemetry.json
        online_official/<data>_<tipo>_radio.jsonl
        online_unofficial/...
        offline/...
    Sessoes em modo mock vao para cache/mock_sessions/ para nunca poluir o historico real.
    """

    def __init__(
        self,
        base_dir: Path = Path("data/sessions"),
        mock_dir: Path = Path("cache/mock_sessions"),
    ) -> None:
        self.base_dir = base_dir
        self.mock_dir = mock_dir

    def _root_for(self, environment: str) -> Path:
        return self.mock_dir if environment == "mock" else self.base_dir

    def car_track_dir(self, car_name: str, track_name: str, environment: str = "offline") -> Path:
        return self._root_for(environment) / slugify(car_name) / slugify(track_name)

    def env_dir(self, car_name: str, track_name: str, environment: str) -> Path:
        env = environment if environment in VALID_ENVS else "offline"
        if env == "mock":
            return self.car_track_dir(car_name, track_name, "mock")
        return self.car_track_dir(car_name, track_name, env) / env

    def create_session_paths(
        self,
        car_name: str,
        track_name: str,
        environment: str,
        session_type: str,
        timestamp: datetime | None = None,
    ) -> tuple[Path, Path]:
        """Retorna (telemetry_json_path, radio_jsonl_path) para uma nova sessao."""
        ts = (timestamp or datetime.now()).strftime("%Y%m%d_%H%M%S")
        s_slug = slugify(session_type, max_len=24)
        folder = self.env_dir(car_name, track_name, environment)
        folder.mkdir(parents=True, exist_ok=True)
        prefix = f"{ts}_{s_slug}"
        return folder / f"{prefix}_telemetry.json", folder / f"{prefix}_radio.jsonl"

    def load_profile(self, car_name: str, track_name: str, environment: str = "offline") -> dict[str, Any]:
        p_path = self.car_track_dir(car_name, track_name, environment) / "profile.json"
        if p_path.exists():
            try:
                return json.loads(p_path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {
            "car": car_name,
            "track": track_name,
            "updated_at": None,
            "buckets": {
                "online_official": self._empty_bucket(),
                "online_unofficial": self._empty_bucket(),
                "offline": self._empty_bucket(),
            },
            "pressure_comparison": {},
            "sessions": [],
        }

    @staticmethod
    def _empty_bucket() -> dict[str, Any]:
        return {
            "sessions_count": 0,
            "clean_laps_total": 0,
            "best_lap_sec": None,
            "avg_clean_lap_sec": None,
            "avg_abs_pct": None,
            "avg_fuel_per_lap_l": None,
            "avg_incidents": None,
        }

    def update_profile_from_session(
        self,
        *,
        car_name: str,
        track_name: str,
        environment: str,
        session_type: str,
        session_file: Path,
        laps: list[dict[str, Any]],
        corner_summary: list[dict[str, Any]],
        incidents: int = 0,
        final_position: int = 0,
        total_cars: int = 0,
    ) -> Path:
        """Atualiza profile.json do par Carro + Pista com estatisticas separadas Online vs Offline."""
        env = environment if environment in VALID_ENVS else "offline"
        ct_dir = self.car_track_dir(car_name, track_name, env)
        ct_dir.mkdir(parents=True, exist_ok=True)
        p_path = ct_dir / "profile.json"

        profile = self.load_profile(car_name, track_name, env)
        profile["car"] = car_name
        profile["track"] = track_name
        profile["updated_at"] = datetime.now().isoformat(timespec="seconds")

        clean_laps = [l for l in laps if l.get("clean") and l.get("lap_time_sec")]
        raw_times = [float(l["lap_time_sec"]) for l in clean_laps if float(l["lap_time_sec"]) > 15.0]

        # Protecao contra voltas anomalas (ex.: Active Reset) comparando contra mediana da sessao/perfil
        existing_avgs = [
            float(s["avg_clean_lap_sec"])
            for s in profile.get("sessions", [])
            if s.get("file") != f"{env}/{session_file.name}" and s.get("avg_clean_lap_sec")
        ]
        ref_pool = existing_avgs + raw_times
        ref_median = statistics.median(ref_pool) if ref_pool else None
        if ref_median is not None and ref_median > 20.0:
            min_valid_t = ref_median * 0.65
            clean_laps = [
                l for l in clean_laps if float(l["lap_time_sec"]) >= min_valid_t
            ]
            lap_times = [float(l["lap_time_sec"]) for l in clean_laps]
        else:
            lap_times = raw_times

        fuel_vals = [float(l["fuel_used_l"]) for l in laps if l.get("fuel_used_l")]
        abs_vals = [float(l.get("abs_ratio", 0.0)) * 100.0 for l in clean_laps]

        rel_key = f"{env}/{session_file.name}"
        session_entry = {
            "file": rel_key,
            "date": datetime.now().isoformat(timespec="seconds"),
            "environment": env,
            "session_type": session_type,
            "total_laps": len(laps),
            "clean_laps": len(clean_laps),
            "best_lap_sec": round(min(lap_times), 3) if lap_times else None,
            "avg_clean_lap_sec": round(statistics.mean(lap_times), 3) if lap_times else None,
            "avg_abs_pct": round(statistics.mean(abs_vals), 2) if abs_vals else None,
            "avg_fuel_per_lap_l": round(statistics.mean(fuel_vals), 3) if fuel_vals else None,
            "incidents": int(incidents),
            "final_position": int(final_position),
            "total_cars": int(total_cars),
        }

        sessions = [s for s in profile.get("sessions", []) if s.get("file") != rel_key]
        sessions.append(session_entry)
        sessions.sort(key=lambda s: s.get("date", ""))
        profile["sessions"] = sessions[-100:]

        buckets = profile.setdefault("buckets", {})
        for b_name in ("online_official", "online_unofficial", "offline"):
            b_sessions = [s for s in profile["sessions"] if s.get("environment") == b_name]
            if not b_sessions:
                buckets[b_name] = self._empty_bucket()
                continue
            b_bests = [s["best_lap_sec"] for s in b_sessions if s.get("best_lap_sec")]
            b_avgs = [s["avg_clean_lap_sec"] for s in b_sessions if s.get("avg_clean_lap_sec")]
            b_abs = [s["avg_abs_pct"] for s in b_sessions if s.get("avg_abs_pct") is not None]
            b_fuel = [s["avg_fuel_per_lap_l"] for s in b_sessions if s.get("avg_fuel_per_lap_l")]
            b_inc = [s["incidents"] for s in b_sessions if s.get("incidents") is not None]
            buckets[b_name] = {
                "sessions_count": len(b_sessions),
                "clean_laps_total": sum(int(s.get("clean_laps", 0)) for s in b_sessions),
                "best_lap_sec": round(min(b_bests), 3) if b_bests else None,
                "avg_clean_lap_sec": round(statistics.mean(b_avgs), 3) if b_avgs else None,
                "avg_abs_pct": round(statistics.mean(b_abs), 2) if b_abs else None,
                "avg_fuel_per_lap_l": round(statistics.mean(b_fuel), 3) if b_fuel else None,
                "avg_incidents": round(statistics.mean(b_inc), 2) if b_inc else None,
            }

        on_b = buckets.get("online_official", {})
        off_b = buckets.get("offline", {})
        pressure: dict[str, Any] = {}
        if on_b.get("best_lap_sec") and off_b.get("best_lap_sec"):
            pressure["best_lap_delta_online_vs_offline_sec"] = round(on_b["best_lap_sec"] - off_b["best_lap_sec"], 3)
        if on_b.get("avg_abs_pct") is not None and off_b.get("avg_abs_pct") is not None:
            pressure["abs_delta_online_vs_offline_pct"] = round(on_b["avg_abs_pct"] - off_b["avg_abs_pct"], 2)
        if on_b.get("avg_incidents") is not None and off_b.get("avg_incidents") is not None:
            pressure["incidents_delta_online_vs_offline"] = round(on_b["avg_incidents"] - off_b["avg_incidents"], 2)
        profile["pressure_comparison"] = pressure

        if corner_summary:
            profile["latest_corner_summary"] = corner_summary

        p_path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
        return p_path

    def get_ai_career_context(self, car_name: str, track_name: str, environment: str) -> dict[str, Any] | None:
        """Retorna resumo compacto do historico (PB Online vs Offline) para o Gemini."""
        if environment == "mock" or car_name == "Unknown" or track_name == "Unknown":
            return None
        profile = self.load_profile(car_name, track_name, environment)
        buckets = profile.get("buckets", {})
        on_b = buckets.get("online_official", {})
        off_b = buckets.get("offline", {})
        if not on_b.get("sessions_count") and not off_b.get("sessions_count"):
            return None
        return {
            "pb_online_official_sec": on_b.get("best_lap_sec"),
            "pb_offline_sec": off_b.get("best_lap_sec"),
            "online_sessions": on_b.get("sessions_count", 0),
            "offline_sessions": off_b.get("sessions_count", 0),
            "pressure_comparison": profile.get("pressure_comparison") or {},
        }

    def print_career_report(self) -> None:
        if not self.base_dir.exists():
            print("Nenhuma sessao salva ainda em data/sessions/.")
            return

        profiles = sorted(self.base_dir.glob("*/*/profile.json"))
        if not profiles:
            print("Nenhum perfil encontrado em data/sessions/.")
            return

        print("=== HISTORICO DE CARREIRA (CARRO / PISTA — ONLINE OFICIAL vs OFFLINE) ===")
        for p_path in profiles:
            prof = json.loads(p_path.read_text(encoding="utf-8"))
            print(f"\n[{prof['car']}] @ {prof['track']}")
            for b_key, b_label in (
                ("online_official", "Online Oficial  "),
                ("online_unofficial", "Online Nao-Ofic."),
                ("offline", "Offline / AI    "),
            ):
                b = prof.get("buckets", {}).get(b_key, {})
                if not b.get("sessions_count"):
                    continue
                pb = f"{int(b['best_lap_sec']//60)}:{b['best_lap_sec']%60:06.3f}" if b.get("best_lap_sec") else "--"
                avg = f"{int(b['avg_clean_lap_sec']//60)}:{b['avg_clean_lap_sec']%60:06.3f}" if b.get("avg_clean_lap_sec") else "--"
                print(
                    f"  {b_label}: {b['sessions_count']} sessoes | {b['clean_laps_total']} voltas limpas | "
                    f"PB={pb} | Media={avg} | ABS={b.get('avg_abs_pct')}% | Inc/sessao={b.get('avg_incidents')}"
                )
            pc = prof.get("pressure_comparison") or {}
            if pc:
                print(f"  Pressao (Online vs Offline): {pc}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Visualizador de historico por Carro / Pista (Online vs Offline)")
    parser.add_argument("--dir", type=Path, default=Path("data/sessions"), help="Diretorio de sessoes")
    args = parser.parse_args()
    SessionStore(base_dir=args.dir).print_career_report()


if __name__ == "__main__":
    main()
