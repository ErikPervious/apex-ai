from __future__ import annotations

import argparse
from pathlib import Path
import time
from typing import Any

from src.telemetry.base import TelemetryClient
from src.telemetry.iracing_client import IRacingClient
from src.telemetry.mock_client import MockTelemetryClient
from src.telemetry.state import RaceState, format_lap_time

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

try:
    from rich.console import Console
    from rich.live import Live
    from rich.panel import Panel
    from rich.table import Table
except ImportError:  # pragma: no cover
    Console = None
    Live = None
    Panel = None
    Table = None


def load_settings(config_path: Path) -> dict[str, Any]:
    if yaml is None or not config_path.exists():
        return {}
    with config_path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def create_client(mode: str, settings: dict[str, Any]) -> TelemetryClient:
    tel_cfg = settings.get("telemetry", {})
    mock_cfg = settings.get("mock", {})

    if mode == "mock":
        client: TelemetryClient = MockTelemetryClient(
            track_name=mock_cfg.get("track_name", "Autodromo Jose Carlos Pace (Interlagos)"),
            car_name=mock_cfg.get("car_name", "Ferrari 296 GT3"),
            base_lap_time_sec=float(mock_cfg.get("base_lap_time_sec", 93.5)),
            speed_multiplier=float(mock_cfg.get("speed_multiplier", 6.0)),
            initial_fuel_l=float(mock_cfg.get("initial_fuel_l", 22.0)),
            fuel_per_lap_l=float(mock_cfg.get("fuel_per_lap_l", 2.85)),
        )
        client.connect()
        return client

    ir_client = IRacingClient(
        reconnect_interval_sec=float(tel_cfg.get("reconnect_interval_sec", 2.0)),
        fuel_avg_window_laps=int(tel_cfg.get("fuel_avg_window_laps", 5)),
    )
    if mode == "iracing":
        ir_client.connect()
        return ir_client

    if ir_client.connect():
        return ir_client
    return create_client("mock", settings)


def _format_gap(gap: float | None) -> str:
    if gap is None:
        return "--"
    sign = "+" if gap >= 0 else ""
    return f"{sign}{gap:.2f}s"


def render_plain(state: RaceState) -> str:
    if not state.connected:
        return f"[{state.source.upper()}] Aguardando conexao com o iRacing..."

    fuel_laps = f"{state.fuel.laps_remaining:.1f}" if state.fuel.laps_remaining is not None else "--"
    fuel_avg = f"{state.fuel.avg_per_lap_l:.2f} L/v" if state.fuel.avg_per_lap_l is not None else "--"
    inc_limit = f"/{state.incidents.incident_limit}x" if state.incidents.incident_limit else "x"

    lines = [
        f"=== ENGENHEIRO DE CORRIDA [{state.source.upper()}] ===",
        f"Pista: {state.track_name} | Carro: {state.car_name} | Sessao: {state.session_type}",
        f"Pos: P{state.player_position}/{state.total_cars} | Volta: {state.timing.current_lap} ({state.timing.lap_dist_pct * 100:4.1f}%) | Vel: {state.speed_kph:5.1f} km/h (M{state.gear})",
        f"Combustivel: {state.fuel.level_l:5.2f} L | Media: {fuel_avg} | Restam: {fuel_laps} voltas",
        f"Ritmo: Melhor {format_lap_time(state.timing.best_lap_time_sec)} | Ultima {format_lap_time(state.timing.last_lap_time_sec)} | Delta {_format_gap(state.timing.delta_to_best_sec)}",
        f"Incidentes: {state.incidents.my_incident_count}{inc_limit} | Superficie: {state.incidents.track_surface.label_pt} | ABS: {'ATIVO' if state.incidents.brake_abs_active else 'off'}",
        f"Clima: Pista {state.weather.track_temp_c:.1f}C | {state.weather.track_wetness.label_pt} | Chuva {state.weather.precipitation_pct:.0f}% | Stint: {state.pit.stint_laps}v",
        "Rivais proximos:",
    ]
    for label, rival in (("Frente", state.rival_ahead), ("Atras ", state.rival_behind)):
        if rival:
            pit_tag = " [PIT]" if rival.on_pit_road else ""
            lines.append(
                f"  {label}: P{rival.position} #{rival.car_number} {rival.driver_name} | Gap {_format_gap(rival.gap_to_player_sec)} | Melhor {format_lap_time(rival.best_lap_time_sec)}{pit_tag}"
            )
        else:
            lines.append(f"  {label}: --")
    return "\n".join(lines)


def render_rich(state: RaceState) -> Any:
    assert Table is not None and Panel is not None

    if not state.connected:
        return Panel(
            "Aguardando sessao ativa no iRacing (pyirsdk)...\nDica: rode com --mode mock para testar offline.",
            title="Engenheiro de Corrida [iRacing]",
            border_style="yellow",
        )

    fuel_laps = f"{state.fuel.laps_remaining:.1f} voltas" if state.fuel.laps_remaining is not None else "--"
    fuel_avg = f"{state.fuel.avg_per_lap_l:.2f} L/volta" if state.fuel.avg_per_lap_l is not None else "--"
    inc_limit = f"/{state.incidents.incident_limit}x" if state.incidents.incident_limit else "x"

    summary = Table.grid(expand=True, padding=(0, 2))
    summary.add_column(style="bold cyan", ratio=1)
    summary.add_column(ratio=2)
    summary.add_row("Pista / Carro", f"{state.track_name}  |  {state.car_name} ({state.session_type})")
    summary.add_row(
        "Posicao / Volta",
        f"P{state.player_position}/{state.total_cars}  |  Volta {state.timing.current_lap} ({state.timing.lap_dist_pct * 100:4.1f}%)  |  {state.speed_kph:5.1f} km/h (M{state.gear})",
    )
    summary.add_row(
        "Combustivel",
        f"{state.fuel.level_l:5.2f} L  |  Media: {fuel_avg}  |  Autonomia: [bold]{fuel_laps}[/bold]",
    )
    summary.add_row(
        "Ritmo",
        f"Melhor: {format_lap_time(state.timing.best_lap_time_sec)}  |  Ultima: {format_lap_time(state.timing.last_lap_time_sec)}  |  Delta: {_format_gap(state.timing.delta_to_best_sec)}",
    )
    summary.add_row(
        "Incidentes / Pista",
        f"{state.incidents.my_incident_count}{inc_limit}  |  {state.incidents.track_surface.label_pt}  |  ABS: {'[red]ATIVO[/red]' if state.incidents.brake_abs_active else 'off'}",
    )
    summary.add_row(
        "Clima / Stint",
        f"Pista {state.weather.track_temp_c:.1f} C  |  {state.weather.track_wetness.label_pt} ({state.weather.precipitation_pct:.0f}%)  |  Voltas no stint: {state.pit.stint_laps}",
    )

    rivals_table = Table(title="Rivais Proximos", expand=True)
    rivals_table.add_column("Pos", justify="right", style="bold")
    rivals_table.add_column("#", justify="right")
    rivals_table.add_column("Piloto")
    rivals_table.add_column("Gap", justify="right")
    rivals_table.add_column("Melhor Volta", justify="right")
    rivals_table.add_column("Status", justify="center")

    nearby = [r for r in (state.rival_ahead, state.rival_behind) if r is not None]
    if not nearby:
        rivals_table.add_row("-", "-", "Sem carros proximos", "-", "-", "-")
    else:
        for rival in nearby:
            status = "[bold yellow]PIT[/bold yellow]" if rival.on_pit_road else "[green]Pista[/green]"
            rivals_table.add_row(
                f"P{rival.position}",
                rival.car_number or "-",
                rival.driver_name,
                _format_gap(rival.gap_to_player_sec),
                format_lap_time(rival.best_lap_time_sec),
                status,
            )

    outer = Table.grid(expand=True)
    outer.add_row(summary)
    outer.add_row(rivals_table)

    return Panel(
        outer,
        title=f"Engenheiro de Corrida iRacing  [{state.source.upper()}]",
        border_style="green" if state.source == "iracing" else "blue",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Monitor de telemetria em tempo real")
    parser.add_argument(
        "--mode",
        choices=("auto", "iracing", "mock"),
        default=None,
        help="Fonte de telemetria (padrao: settings.yaml)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config/settings.yaml"),
        help="Caminho para o arquivo settings.yaml",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=0.0,
        help="Se > 0, encerra automaticamente apos N segundos (util para testes)",
    )
    parser.add_argument(
        "--hz",
        type=float,
        default=4.0,
        help="Frequencia de atualizacao do terminal em Hz (padrao: 4)",
    )
    args = parser.parse_args()

    settings = load_settings(args.config)
    mode = args.mode or settings.get("telemetry", {}).get("mode", "auto")
    client = create_client(mode, settings)
    interval = 1.0 / max(1.0, args.hz)
    start = time.monotonic()

    try:
        if Console is not None and Live is not None:
            console = Console()
            with Live(render_rich(client.read_state()), console=console, refresh_per_second=max(1, int(args.hz))) as live:
                while True:
                    state = client.read_state()
                    live.update(render_rich(state))
                    if args.duration > 0 and (time.monotonic() - start) >= args.duration:
                        break
                    time.sleep(interval)
        else:
            while True:
                state = client.read_state()
                print("\033[2J\033[H" + render_plain(state), flush=True)
                if args.duration > 0 and (time.monotonic() - start) >= args.duration:
                    break
                time.sleep(interval)
    except KeyboardInterrupt:
        pass
    finally:
        client.disconnect()


if __name__ == "__main__":
    main()
