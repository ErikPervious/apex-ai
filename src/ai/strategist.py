from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
import itertools
import json
import logging
import os
import threading
import time
from typing import Any

from dotenv import load_dotenv

from src.actions.command_router import CommandRouter
from src.actions.pit_controller import PitController
from src.ai.env_config import is_valid_api_key, mask_api_key, normalize_api_key
from src.audio.alerts import AlertPriority
from src.audio.player import AudioPlayer
from src.rules.engine import RulesEngine
from src.telemetry.lap_analyzer import LapCornerAnalyzer
from src.telemetry.session_store import SessionStore
from src.telemetry.state import RaceState, decode_pit_service_plan, format_lap_time

try:
    from google import genai
    from google.genai import types
except ImportError:  # pragma: no cover
    genai = None
    types = None

logger = logging.getLogger(__name__)


ENGINEER_SYSTEM_PROMPT = """Você é um Engenheiro de Corrida experiente falando ao vivo pelo rádio com o piloto no simulador iRacing.

REGRAS ESTRITAS (ZERO ALUCINAÇÃO):
- Responda SEMPRE em JSON válido no formato exato:
  {"reply": "frase curta falada no radio", "actions": []}
- O campo "reply" deve estar em Português do Brasil (pt-BR), com no máximo 2 frases curtas (até 35 palavras), sem markdown, asteriscos ou emojis.
- Baseie-se EXCLUSIVAMENTE nos números do JSON de telemetria fornecido. Se um dado for null ou ausente, diga objetivamente que ainda não está disponível — NUNCA invente números, combustível ou pneus de adversários.
- Se houver "HISTÓRICO RECENTE DO RÁDIO", use-o para entender continuidade e referências do piloto (ex.: "eles", "ele", "isso", "e quanto aguenta?", "e no box?"), mas para QUALQUER número atual (combustível, posição, volta, gap, desgaste) use SEMPRE a TELEMETRIA ATUAL — nunca repita valores antigos do histórico se já mudaram.
- Para desgaste dos seus pneus, use apenas "tire_stint_estimate". ATENÇÃO: "voltas_ja_rodadas_no_stint" significa quantas voltas você JÁ rodou com esse jogo de pneus (NÃO é autonomia restante!).
- ATENÇÃO sobre "corner_analysis": os números ali são apenas as zonas de curva detectadas automaticamente pela telemetria até agora — NUNCA afirme que uma curva da pista "não existe". Se o piloto perguntar por uma curva não mapeada, informe quantas zonas estão mapeadas na telemetria e ofereça os dados disponíveis.
- GLOSSÁRIO / CORREÇÃO DE VOZ (STT): o reconhecimento de voz frequentemente transcreve "SOF" como "soft" ("soft estimado" = SOF = Strength of Field, a média de iRating da sala em "session.sof" — NUNCA confunda "SOF/soft estimado" com pneu macio ou desgaste de pneu!); "overland"/"uber" significa "overlay"; "GR" junto de overlay significa "grid" ("standings").
- Se "session.is_on_track" for false, o piloto está na garagem, menu ou tela de setup fora do carro — responda levando isso em conta sem dizer que ele está pilotando na pista.
- Ao falar tempos de volta no formato "1:01.860", leia naturalmente como "um minuto e um ponto oito" (nunca diga "sessenta e um vírgula oito segundos").
- Se o piloto perguntar "o que vamos fazer no box", "o que está programado/marcado no box/pit", responda EXCLUSIVAMENTE com base em "pit_and_stint.scheduled_pit_service" (litros marcados, pneus selecionados, composto, para-brisa, reparo rápido; se tudo falso, diga que não há nada programado no box).
- Se o piloto disser "box nessa volta" / "entrando no box", inclua {"name": "send_chat_macro", "params": {"macro_index": 1}} em "actions" e resuma brevemente o que está em "scheduled_pit_service".
- Se o piloto pedir pneu de pista seca (Dry/Slick) ou chuva (Wet) no box, inclua {"name": "set_tire_compound", "params": {"compound": "dry|wet"}} junto com "change_tires".
- Se o piloto pedir APENAS/SÓ/SOMENTE um serviço no box (ex: "apenas abastecer 50 litros" ou "só trocar os pneus"), inclua SEMPRE {"name": "clear_all", "params": {}} como PRIMEIRA ação em "actions" antes do serviço desejado para desmarcar o restante.
- Você PODE ligar, ocultar, travar ou destravar os overlays do Monitor 1 ("standings", "relative", "spotter_rejoin", "inputs", "radar", "pit_lane", "delta_bar", "mini_fuel", "track_map" ou "all") quando o piloto pedir.
- Só preencha "actions" se o piloto pedir explicitamente uma ação de box, chat ou overlay. Ações permitidas (WHITELIST):
  - {"name": "set_fuel", "params": {"liters": <numero 0..150>}}
  - {"name": "set_fuel_auto", "params": {}}
  - {"name": "clear_fuel", "params": {}}
  - {"name": "change_tires", "params": {"lf": true/false, "rf": true/false, "lr": true/false, "rr": true/false}}
  - {"name": "set_tire_compound", "params": {"compound": "dry|wet"}}
  - {"name": "clear_tires", "params": {}}
  - {"name": "tearoff_windshield", "params": {}}
  - {"name": "fast_repair", "params": {}}
  - {"name": "clear_all", "params": {}}
  - {"name": "send_chat_macro", "params": {"macro_index": <1..15>}}
  - {"name": "set_overlay", "params": {"target": "standings|relative|spotter_rejoin|inputs|radar|pit_lane|delta_bar|mini_fuel|track_map|all", "enabled": true/false}}
  - {"name": "set_overlays_locked", "params": {"locked": true/false}}
- Para perguntas puramente informativas ou estratégicas, mantenha "actions": [].
"""


@dataclass(frozen=True, slots=True)
class StrategyResponse:
    text: str
    source: str  # "local_command" | "gemini" | "local_fallback"
    latency_ms: int
    context_bytes: int
    executed_actions: list[str] = field(default_factory=list)


class RaceStrategist:
    """Estrategista sob demanda: comandos locais instantaneos + Gemini Flash anti-alucinacao."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "gemini-3.5-flash-lite",
        audio_player: AudioPlayer | None = None,
        pit_controller: PitController | None = None,
        lap_analyzer: LapCornerAnalyzer | None = None,
        session_store: SessionStore | None = None,
        overlay_handler: Callable[[dict[str, Any]], None] | None = None,
        overlay_state_getter: Callable[[], dict[str, Any]] | None = None,
        temperature: float = 0.1,
        max_history_turns: int = 6,
        history_ttl_sec: float = 300.0,
    ) -> None:
        load_dotenv()
        raw_key = api_key if api_key is not None else os.getenv("GEMINI_API_KEY")
        self._api_key = normalize_api_key(raw_key)
        self.model = model
        self._audio = audio_player
        self._pit = pit_controller
        self._lap_analyzer = lap_analyzer
        self._session_store = session_store
        self._overlay_handler = overlay_handler
        self._overlay_state_getter = overlay_state_getter
        self.temperature = temperature
        self.max_history_turns = max(0, int(max_history_turns))
        self.history_ttl_sec = max(10.0, float(history_ttl_sec))
        self._history_lock = threading.Lock()
        self._history: deque[dict[str, Any]] = deque(maxlen=max(1, self.max_history_turns))
        self._router = CommandRouter()
        self._reply_seq = itertools.count(1)
        self._client = None
        self._client_lock = threading.Lock()

    def clear_history(self) -> None:
        with self._history_lock:
            self._history.clear()

    def get_recent_history(self) -> list[dict[str, Any]]:
        if self.max_history_turns <= 0:
            return []
        cutoff = time.monotonic() - self.history_ttl_sec
        with self._history_lock:
            return [dict(item) for item in self._history if item["ts"] >= cutoff]

    def _record_turn(self, state: RaceState, question: str, reply: str, actions: list[str]) -> None:
        if self.max_history_turns <= 0:
            return
        with self._history_lock:
            self._history.append(
                {
                    "ts": time.monotonic(),
                    "lap": state.timing.current_lap,
                    "pilot": " ".join(question.strip().split())[:180],
                    "engineer": " ".join(reply.strip().split())[:220],
                    "actions": list(actions),
                }
            )

    def _format_history_block(self) -> str:
        recent = self.get_recent_history()
        if not recent:
            return ""
        lines = [
            "HISTÓRICO RECENTE DO RÁDIO (apenas contexto da conversa; para números atuais use SEMPRE a TELEMETRIA ATUAL):"
        ]
        for turn in recent:
            act_txt = f" [ações: {', '.join(turn['actions'])}]" if turn["actions"] else ""
            lines.append(
                f"- [V{turn['lap']}] Piloto: \"{turn['pilot']}\" -> Engenheiro: \"{turn['engineer']}\"{act_txt}"
            )
        return "\n".join(lines) + "\n\n"

    @property
    def is_configured(self) -> bool:
        with self._client_lock:
            return bool(genai is not None and is_valid_api_key(self._api_key))

    def set_api_key(self, api_key: str | None) -> bool:
        """Atualiza a chave Gemini ao vivo sem reiniciar o aplicativo."""
        with self._client_lock:
            self._api_key = normalize_api_key(api_key)
            self._client = None
            return bool(genai is not None and is_valid_api_key(self._api_key))

    def get_api_key_masked(self) -> str:
        with self._client_lock:
            return mask_api_key(self._api_key)

    def _get_client(self):
        if genai is None or types is None:
            raise RuntimeError("Pacote 'google-genai' nao instalado.")
        with self._client_lock:
            if not is_valid_api_key(self._api_key):
                raise RuntimeError("GEMINI_API_KEY nao configurada.")
            if self._client is None:
                self._client = genai.Client(api_key=self._api_key)
            return self._client

    def build_context(self, state: RaceState) -> dict[str, Any]:
        snapshot = state.to_ai_snapshot()
        stint = RulesEngine.estimate_stint_status(state)
        snapshot["tire_stint_estimate"] = {
            "voltas_ja_rodadas_no_stint": stint.stint_laps,
            "pace_drop_sec": stint.pace_drop_sec,
            "wear_level": stint.wear_level,
        }
        if self._overlay_state_getter is not None:
            raw_ov = self._overlay_state_getter() or {}
            snapshot["overlays_status"] = {
                "locked": bool(raw_ov.get("locked", True)),
                **{
                    k: bool((raw_ov.get(k) or {}).get("enabled", False))
                    for k in ("standings", "relative", "spotter_rejoin", "inputs", "radar", "pit_lane", "delta_bar", "mini_fuel", "track_map")
                },
            }
        if self._lap_analyzer is not None:
            snapshot["corner_analysis"] = self._lap_analyzer.to_ai_summary()
        if self._session_store is not None:
            career = self._session_store.get_ai_career_context(
                state.car_name, state.track_name, state.session_environment
            )
            if career:
                snapshot["career_history"] = career
        return snapshot

    def ask(
        self,
        question: str,
        state: RaceState,
        speak: bool = True,
        on_audio_ready: Callable[[int], None] | None = None,
    ) -> StrategyResponse:
        """Processa comando direto localmente (< 2 ms) ou consulta Gemini Flash com validacao estrita."""
        t0 = time.monotonic()

        routed = self._router.try_handle_local(
            question,
            state,
            self._pit,
            overlay_handler=self._overlay_handler,
        )
        if routed.handled:
            latency_ms = int((time.monotonic() - t0) * 1000)
            self._record_turn(state, question, routed.reply, routed.executed_descriptions)
            self._speak_if_needed(routed.reply, speak, on_audio_ready=on_audio_ready)
            return StrategyResponse(
                text=routed.reply,
                source="local_command",
                latency_ms=latency_ms,
                context_bytes=0,
                executed_actions=routed.executed_descriptions,
            )

        context = self.build_context(state)
        context_json = json.dumps(context, ensure_ascii=False, separators=(",", ":"))
        executed_actions: list[str] = []

        if self.is_configured:
            try:
                text, raw_actions = self._call_gemini_structured(question, context_json)
                if raw_actions:
                    valid = self._router.validate_raw_actions(raw_actions)
                    if valid:
                        executed_actions = self._router.execute_actions(
                            valid,
                            state,
                            self._pit,
                            overlay_handler=self._overlay_handler,
                        )
                source = "gemini"
            except Exception as exc:
                logger.warning("Falha na API Gemini (%s). Usando fallback local.", exc)
                print(f"[AVISO IA] Gemini indisponivel ({exc}). Usando resposta local.", flush=True)
                text = self._local_fallback_with_history(question, state)
                source = "local_fallback"
        else:
            text = self._local_fallback_with_history(question, state)
            source = "local_fallback"

        self._record_turn(state, question, text, executed_actions)
        latency_ms = int((time.monotonic() - t0) * 1000)
        self._speak_if_needed(text, speak, on_audio_ready=on_audio_ready)

        return StrategyResponse(
            text=text,
            source=source,
            latency_ms=latency_ms,
            context_bytes=len(context_json.encode("utf-8")),
            executed_actions=executed_actions,
        )

    def _speak_if_needed(
        self,
        text: str,
        speak: bool,
        on_audio_ready: Callable[[int], None] | None = None,
    ) -> None:
        if speak and self._audio is not None and text:
            self._audio.enqueue_tts(
                text=text,
                key=f"ai_reply_{next(self._reply_seq)}",
                priority=AlertPriority.NORMAL,
                cooldown_sec=0.0,
                category="ai",
                on_audio_ready=on_audio_ready,
            )

    def _build_thinking_config(self) -> Any | None:
        if types is None or not hasattr(types, "ThinkingConfig"):
            return None
        m = self.model.lower()
        if "gemini-3" in m:
            return types.ThinkingConfig(thinking_level="minimal")
        if "gemini-2.5" in m:
            return types.ThinkingConfig(thinking_budget=0)
        return None

    def _build_gemini_prompt(self, question: str, context_json: str) -> str:
        history_block = self._format_history_block()
        return (
            f"{history_block}"
            f"TELEMETRIA ATUAL (JSON):\n{context_json}\n\n"
            f"FALA DO PILOTO:\n{question.strip()}"
        )

    def _call_gemini_structured(self, question: str, context_json: str) -> tuple[str, list[dict[str, Any]]]:
        assert types is not None
        client = self._get_client()
        prompt = self._build_gemini_prompt(question, context_json)
        t_cfg = self._build_thinking_config()
        cfg_kwargs: dict[str, Any] = {
            "system_instruction": ENGINEER_SYSTEM_PROMPT,
            "temperature": self.temperature,
            "max_output_tokens": 220,
            "response_mime_type": "application/json",
        }
        if t_cfg is not None:
            cfg_kwargs["thinking_config"] = t_cfg
        try:
            response = client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(**cfg_kwargs),
            )
        except Exception as exc:
            if t_cfg is not None and "INVALID_ARGUMENT" in str(exc):
                cfg_kwargs.pop("thinking_config", None)
                response = client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=types.GenerateContentConfig(**cfg_kwargs),
                )
            else:
                raise
        raw_text = (getattr(response, "text", None) or "").strip()
        if not raw_text:
            raise RuntimeError("Gemini Flash retornou resposta vazia.")

        try:
            parsed = json.loads(raw_text)
            reply = str(parsed.get("reply") or "").strip()
            actions = parsed.get("actions") if isinstance(parsed.get("actions"), list) else []
            if not reply:
                reply = "Entendido, piloto."
            return " ".join(reply.split()), actions
        except json.JSONDecodeError:
            # Fallback seguro caso o modelo devolva texto puro: nunca executa acoes nao estruturadas
            return " ".join(raw_text.split()), []

    def _local_fallback_with_history(self, question: str, state: RaceState) -> str:
        """Usa o historico recente para resolver perguntas curtas de continuacao no fallback offline."""
        direct = self._local_fallback(question, state)
        q = question.lower().strip()
        is_generic = direct.startswith("Posição P")
        if is_generic and len(q.split()) <= 7:
            recent = self.get_recent_history()
            if recent:
                prev_q = str(recent[-1].get("pilot") or "").lower()
                if any(w in prev_q for w in ("pneu", "desgaste", "stint", "ritmo", "combust", "litro", "chuva", "clima", "gap", "frente", "atras", "box", "pit")):
                    return self._local_fallback(f"{prev_q} {question}", state)
        return direct

    @staticmethod
    def _local_fallback(question: str, state: RaceState) -> str:
        """Classificador local rapido quando GEMINI_API_KEY nao esta configurada."""
        q = question.lower()
        stint = RulesEngine.estimate_stint_status(state)

        if any(
            w in q
            for w in (
                "o que vamos fazer",
                "o que iamos fazer",
                "o que íamos fazer",
                "programado",
                "marcado no box",
                "marcado pro box",
                "marcado no pit",
                "serviços do box",
                "servicos do box",
            )
        ):
            plan = decode_pit_service_plan(state.pit.pit_sv_flags, state.pit.pit_sv_fuel_l)
            if not plan["has_any_service"]:
                return "Não há nenhum serviço programado no box agora — tudo está desmarcado."
            items: list[str] = []
            if plan["fuel_enabled"]:
                items.append(f"abastecer {plan['fuel_liters']:.0f} litros")
            if plan["tires"]:
                items.append(f"trocar {plan['tires_summary']}")
            if plan["windshield_tearoff"]:
                items.append("limpar o para-brisa")
            if plan["fast_repair"]:
                items.append("reparo rápido")
            return "Programado para o box: " + ", ".join(items) + "."

        if any(w in q for w in ("o que significa sof", "o que significa soft", "o que e sof", "o que é sof")):
            sof_extra = f" Nesta corrida o SOF está em {state.sof}." if state.sof > 0 else ""
            return f"SOF é a força média de iRating da sala (Strength of Field) — quanto maior o SOF, mais pontos a corrida vale.{sof_extra}"

        if any(w in q for w in ("irating", "i-rating", "i hate", "arreio", "sof", "rating", "pontos de ir", "ganho de ir")):
            parts = []
            if state.sof > 0:
                parts.append(f"SOF do split em {state.sof}")
            if state.player_irating_delta is not None:
                sign = "ganhando" if state.player_irating_delta >= 0 else "perdendo"
                parts.append(f"em P{state.player_position} você está {sign} cerca de {abs(state.player_irating_delta)} pontos de iRating")
            elif state.player_irating:
                parts.append(f"seu iRating atual é {state.player_irating}")
            return (". ".join(parts) + ".") if parts else "Dados de iRating ainda não disponíveis nesta sessão."

        if any(w in q for w in ("frente", "tras", "trás", "gap", "rival", "advers", "atras", "atrás", "distancia")):
            parts = []
            if state.rival_ahead and state.rival_ahead.gap_to_player_sec is not None:
                pit_txt = " e está nos boxes" if state.rival_ahead.on_pit_road else ""
                parts.append(
                    f"Carro da frente em P{state.rival_ahead.position} está a {abs(state.rival_ahead.gap_to_player_sec):.1f} segundos{pit_txt}"
                )
            if state.rival_behind and state.rival_behind.gap_to_player_sec is not None:
                pit_txt = " e entrou nos boxes" if state.rival_behind.on_pit_road else ""
                parts.append(
                    f"carro de trás em P{state.rival_behind.position} a {abs(state.rival_behind.gap_to_player_sec):.1f} segundos{pit_txt}"
                )
            return (". ".join(parts) + ".") if parts else "Sem adversários próximos registrados agora."

        if any(w in q for w in ("freio", "abs", "balanco", "balanço")):
            bias = state.diagnostics.brake_bias_pct
            abs_txt = "ABS atuando nas freadas fortes" if state.incidents.brake_abs_active else "frenagem estável sem excesso de ABS"
            if bias is not None:
                return f"Balanço de freio em {bias:.1f} por cento, {abs_txt}. Pista a {state.weather.track_temp_c:.0f} graus."
            return f"{abs_txt[0].upper() + abs_txt[1:]}. Pista a {state.weather.track_temp_c:.0f} graus."

        if any(w in q for w in ("estrateg", "estratég", "janela")):
            laps = state.fuel.laps_remaining
            if laps is not None:
                return f"Autonomia para {laps:.1f} voltas, stint na volta {stint.stint_laps} com desgaste {stint.wear_level}. Planeje a parada faltando duas voltas de combustível."
            return "Ainda coletando consumo por volta para calcular a janela de pit."

        if any(w in q for w in ("bandeira", "aderencia", "aderência", "estado da pista")):
            flag_map = {
                "green": "verde",
                "yellow": "amarela",
                "yellow_waving": "amarela agitada",
                "caution": "amarela de safety car",
                "blue": "azul",
                "white": "branca",
                "black": "preta",
                "checkered": "quadriculada",
                "red": "vermelha",
                "debris": "detritos",
                "repair": "de reparo obrigatório",
            }
            flags_pt = ", ".join(flag_map.get(f, f) for f in state.active_flags) if state.active_flags else "verde"
            return (
                f"Bandeira {flags_pt}, superfície {state.weather.track_wetness.label_pt.lower()} "
                f"a {state.weather.track_temp_c:.0f} graus e {state.weather.precipitation_pct:.0f} por cento de chuva."
            )

        if any(w in q for w in ("incidente", "offtrack", "off-track", "limite", "penalidade", "dano", "fast repair")):
            lim = f" de {state.incidents.incident_limit}" if state.incidents.incident_limit else ""
            rep_req = state.diagnostics.pit_repair_left_sec
            rep_opt = state.diagnostics.pit_opt_repair_left_sec
            has_meatball = "repair" in state.active_flags
            if rep_req > 0:
                rep_txt = f" Reparo obrigatório de {rep_req:.0f} segundos."
            elif has_meatball:
                rep_txt = " Atenção, bandeira de reparo obrigatório ativa! Você precisa entrar nos boxes."
            elif rep_opt > 0:
                rep_txt = f" Reparo opcional de {rep_opt:.0f} segundos."
            else:
                rep_txt = " Sem reparos pendentes."
            fr = state.pit.fast_repairs_remaining
            fr_txt = "Nenhum reparo rápido disponível." if fr == 0 else ("Um reparo rápido disponível." if fr == 1 else f"{fr} reparos rápidos disponíveis.")
            return f"Você está com {state.incidents.my_incident_count} incidentes{lim}.{rep_txt} {fr_txt}"

        if any(w in q for w in ("situacao", "situação", "motor", "marcha")):
            pos_txt = f"em P{state.player_position}" if state.player_position > 0 else "em sessão de treino"
            wt = f", água a {state.diagnostics.water_temp_c:.0f} graus" if state.diagnostics.water_temp_c is not None else ""
            ot = f" e óleo a {state.diagnostics.oil_temp_c:.0f} graus" if state.diagnostics.oil_temp_c is not None else ""
            mb = " Atenção: bandeira de reparo obrigatório ativa!" if "repair" in state.active_flags else ""
            return (
                f"Carro {pos_txt}, marcha {state.gear} a {int(state.speed_kph)} quilômetros por hora"
                f"{wt}{ot}. {state.incidents.my_incident_count} incidentes registrados.{mb}"
            )

        if any(w in q for w in ("combust", "fuel", "gasolina", "box", "parar", "pit", "tanque", "autonomia")):
            lvl = state.fuel.level_l
            laps = state.fuel.laps_remaining
            if laps is not None:
                return (
                    f"Você tem {lvl:.1f} litros no tanque, autonomia para {laps:.1f} voltas. "
                    f"Desgaste estimado do stint está {stint.wear_level} com {stint.stint_laps} voltas."
                )
            return f"Você tem {lvl:.1f} litros no tanque. Ainda calculando a média por volta."

        if any(w in q for w in ("chuva", "clima", "pista", "temp", "molhad", "seca")):
            return (
                f"Pista a {state.weather.track_temp_c:.0f} graus, "
                f"condição {state.weather.track_wetness.label_pt.lower()} com {state.weather.precipitation_pct:.0f} por cento de chuva."
            )

        if any(w in q for w in ("pressao", "pressão", "composto", "bar")):
            comp_pt = "de chuva" if state.tires.compound_label == "W" else "seco"
            fl = state.tires.fl.cold_pressure_bar
            rl = state.tires.rl.cold_pressure_bar
            if fl is not None and rl is not None:
                return f"Você está com composto {comp_pt}, pressão fria de {fl:.2f} bar na dianteira e {rl:.2f} bar na traseira."
            return f"Você está com composto {comp_pt}. Pressão fria ainda não reportada pela SDK."

        if any(w in q for w in ("pneu", "stint", "ritmo", "volta", "desgaste", "tempo")):
            best = format_lap_time(state.timing.best_lap_time_sec)
            return (
                f"Volta {stint.stint_laps} do stint, desgaste estimado {stint.wear_level}. "
                f"Melhor volta {best}."
            )

        pos_prefix = f"Posição P{state.player_position}, " if state.player_position > 0 else "Sessão de treino, "
        fuel_txt = (
            f"combustível para {state.fuel.laps_remaining:.1f} voltas"
            if state.fuel.laps_remaining is not None
            else f"{state.fuel.level_l:.1f} litros no tanque"
        )
        mb = " Atenção: bandeira de reparo obrigatório ativa." if "repair" in state.active_flags else ""
        return (
            f"{pos_prefix}volta {state.timing.current_lap}, "
            f"{fuel_txt} e {state.incidents.my_incident_count} incidentes.{mb}"
        )

    def generate_post_race_debrief(
        self,
        session_data: dict[str, Any],
        profile_data: dict[str, Any] | None = None,
    ) -> str:
        """Gera debriefing pos-corrida objetivo em 4 bullets pt-BR (Gemini ou fallback local deterministico)."""
        kpis = SessionStore.compute_session_kpis(session_data, profile_data)
        corners = sorted(
            (session_data.get("corner_summary") or []),
            key=lambda c: float(c.get("potential_gain_sec") or 0.0),
            reverse=True,
        )
        top_corners = [
            {
                "curva": f"C{c.get('corner_id')}",
                "ganho_s": round(float(c.get("potential_gain_sec") or 0.0), 3),
                "melhor_s": c.get("best_time_sec"),
                "mediana_s": c.get("median_time_sec"),
                "apex_kph": (c.get("best_apex") or {}).get("apex_kph"),
                "saida_kph": (c.get("best_exit") or {}).get("exit_kph"),
            }
            for c in corners[:3]
        ]

        if self.is_configured:
            try:
                client = self._get_client()
                payload = {
                    "car": session_data.get("car"),
                    "track": session_data.get("track"),
                    "session_type": session_data.get("session_type"),
                    "environment": session_data.get("environment"),
                    "kpis": kpis,
                    "top_gain_corners": top_corners,
                }
                prompt = (
                    "Você é um engenheiro de corrida sênior do iRacing fazendo debriefing pós-corrida. "
                    "Com base APENAS neste JSON, escreva EXATAMENTE 4 bullets curtos e diretos em Português (pt-BR), "
                    "começando com '• ', sem markdown extra nem emojis:\n"
                    "1) Ritmo geral e melhor volta\n"
                    "2) Consistência (desvio padrão σ)\n"
                    "3) Principais curvas onde ganhar tempo\n"
                    "4) Gestão de incidentes / pressão online vs offline\n\n"
                    f"DADOS: {json.dumps(payload, ensure_ascii=False)}"
                )
                t_cfg = self._build_thinking_config()
                cfg_kwargs: dict[str, Any] = {"temperature": 0.25, "max_output_tokens": 260}
                if t_cfg is not None:
                    cfg_kwargs["thinking_config"] = t_cfg
                if types is not None:
                    try:
                        resp = client.models.generate_content(
                            model=self.model,
                            contents=prompt,
                            config=types.GenerateContentConfig(**cfg_kwargs),
                        )
                    except Exception as inner_exc:
                        if t_cfg is not None and "INVALID_ARGUMENT" in str(inner_exc):
                            cfg_kwargs.pop("thinking_config", None)
                            resp = client.models.generate_content(
                                model=self.model,
                                contents=prompt,
                                config=types.GenerateContentConfig(**cfg_kwargs),
                            )
                        else:
                            raise
                else:
                    resp = client.models.generate_content(model=self.model, contents=prompt)
                txt = (getattr(resp, "text", None) or "").strip()
                if txt:
                    return txt
            except Exception as exc:
                logger.warning("Falha ao gerar debriefing Gemini (%s). Usando analise local.", exc)

        # Fallback local deterministico rico e honesto (zero alucinacao, custo zero)
        pb_s = format_lap_time(kpis["best_lap_sec"])
        avg_s = format_lap_time(kpis["avg_clean_lap_sec"])
        bullets: list[str] = []
        pos_txt = (
            f"P{kpis['final_position']}/{kpis['total_cars']}"
            if kpis["final_position"] > 0 and kpis["total_cars"] > 0
            else "sessão concluída"
        )
        bullets.append(
            f"• Ritmo ({pos_txt}): melhor volta {pb_s} e ritmo médio limpo {avg_s} em {kpis['clean_laps']}/{kpis['total_laps']} voltas válidas."
        )
        sigma = kpis["consistency_sigma_sec"]
        if sigma is not None:
            nivel = "alta" if sigma <= 0.6 else ("moderada" if sigma <= 1.2 else "instável")
            bullets.append(f"• Consistência {nivel}: variação σ de {sigma:.3f}s entre voltas limpas.")
        else:
            bullets.append("• Consistência: ainda há poucas voltas limpas para calcular o desvio padrão σ.")

        if top_corners and top_corners[0]["ganho_s"] > 0.02:
            c_txt = ", ".join(f"{c['curva']} ({c['ganho_s']:.2f}s)" for c in top_corners if c["ganho_s"] > 0.02)
            bullets.append(
                f"• Foco nas curvas: maior potencial em {c_txt} — total estimado de {kpis['potential_gain_total_sec']:.2f}s por volta."
            )
        else:
            bullets.append("• Foco nas curvas: ritmo uniforme nos setores mapeados, sem grande perda isolada.")

        inc = kpis["incidents"]
        p_d = kpis["pressure_delta_sec"]
        if p_d is not None:
            p_txt = f"Online {p_d:+.2f}s vs offline"
        else:
            p_txt = "sem comparação online/offline suficiente ainda"
        inc_tip = "Excelente controle de pista." if inc == 0 else ("Mantenha margem nos limites de pista." if inc <= 4 else "Priorize reduzir off-tracks para proteger o Safety Rating.")
        bullets.append(f"• Gestão & pressão: {inc}x incidentes ({p_txt}). {inc_tip}")
        return "\n".join(bullets)
