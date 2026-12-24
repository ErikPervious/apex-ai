from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import re
from typing import Any
import unicodedata

from src.actions.pit_controller import PitController
from src.telemetry.state import RaceState, decode_pit_service_plan


VALID_OVERLAY_IDS = (
    "standings",
    "relative",
    "spotter_rejoin",
    "inputs",
    "radar",
    "pit_lane",
    "delta_bar",
    "mini_fuel",
    "track_map",
)
OVERLAY_LABELS = {
    "standings": "overlay de grid",
    "relative": "overlay de relative",
    "spotter_rejoin": "overlay de spotter e rejoin",
    "inputs": "overlay de inputs",
    "radar": "radar de proximidade",
    "pit_lane": "overlay de pit lane",
    "delta_bar": "barra de delta",
    "mini_fuel": "mini overlay de combustível",
    "track_map": "mapa da pista",
    "all": "todos os overlays",
}

ALLOWED_ACTIONS = {
    "set_fuel",
    "set_fuel_auto",
    "clear_fuel",
    "change_tires",
    "set_tire_compound",
    "clear_tires",
    "tearoff_windshield",
    "fast_repair",
    "clear_all",
    "send_chat_macro",
    "set_overlay",
    "set_overlays_locked",
}


@dataclass(frozen=True, slots=True)
class CommandAction:
    name: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RoutedExecution:
    handled: bool
    reply: str
    executed_descriptions: list[str] = field(default_factory=list)


def _normalize(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text.lower())
    clean = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", clean).strip()


class CommandRouter:
    """Parser deterministico rapido em pt-BR + validador estrito anti-alucinacao de comandos."""

    @staticmethod
    def parse_local_actions(text: str) -> list[CommandAction]:
        """Extrai acoes oficiais de pit/chat de uma frase em portugues sem usar IA."""
        norm = _normalize(text)
        actions: list[CommandAction] = []

        if any(
            q in norm
            for q in (
                "o que vamos fazer",
                "o que iamos fazer",
                "o que esta programado",
                "o que ta programado",
                "o que esta marcado",
                "o que ta marcado",
                "o que tem marcado",
                "o que tem programado",
                "qual a programacao",
                "quais servicos",
                "o que vou fazer no box",
            )
        ):
            return []

        if any(
            p in norm
            for p in (
                "limpa tudo",
                "limpar tudo",
                "limpa o box",
                "limpar o box",
                "limpa box",
                "limpar box",
                "limpa todas as selecoes",
                "limpar todas as selecoes",
                "limpa as selecoes",
                "limpar as selecoes",
                "limpa selecoes",
                "limpar selecoes",
                "cancela o box",
                "cancelar box",
                "cancela pit",
                "zerar box",
            )
        ):
            return [CommandAction("clear_all")]

        # Cuidado para nao confundir "troca so os dianteiros" (exclusividade de eixo) com limpar combustivel!
        has_wheel_only = bool(
            re.search(r"\bso\s+(?:os\s+)?(?:dois\s+)?(?:pneus?\s+)?(?:dianteir|traseir|esquerd|direit|da frente|de tras)", norm)
        )
        is_exclusive_service = (
            bool(re.search(r"\b(apenas|somente|unicamente|nada mais|sem mais nada)\b", norm))
            or (
                bool(
                    re.search(
                        r"\bso\s+(?:abastec|coloc|poe|por|bot|adicion|prepar|combustivel|gasolina|fuel|\d{1,3}\s*(?:l|lt|litro|litros)?\b|troc|limp|para-?brisa|vidro|reparo|fast repair)",
                        norm,
                    )
                )
                and not has_wheel_only
            )
        )

        if any(p in norm for p in ("sem combustivel", "nao abastece", "nao abastecer", "limpa combustivel", "limpar combustivel", "tira combustivel")):
            actions.append(CommandAction("clear_fuel"))
        elif any(
            p in norm
            for p in (
                "abastece pro fim",
                "abastece pro final",
                "abastecer pro final",
                "combustivel pro fim",
                "combustivel pro final",
                "combustivel ate o fim",
                "combustivel ate o final",
                "combustivel pra terminar",
                "combustivel para terminar",
                "combustivel pra acabar",
                "abastece ate o fim",
                "abastece pra terminar",
                "calcula combustivel",
            )
        ):
            actions.append(CommandAction("set_fuel_auto"))
        else:
            m_fuel = re.search(
                r"(?:coloca|colocar|poe|por|abastece|abastecer|bota|botar|adiciona|adicionar|prepara|preparar|quero)?\s*(\d{1,3})\s*(?:l|lt|litro|litros)\b",
                norm,
            )
            if not m_fuel:
                m_fuel = re.search(
                    r"(?:abastece|abastecer|reabastece|reabastecer|combustivel|gasolina)\s+(?:de\s+|com\s+|so\s+|apenas\s+)?(\d{1,3})\b",
                    norm,
                )
            if m_fuel:
                liters = int(m_fuel.group(1))
                actions.append(CommandAction("set_fuel", {"liters": liters}))

        # Selecao de composto de pneu (Dry/Slick vs Wet/Chuva) para o box
        wants_pit_tire_intent = any(
            w in norm
            for w in ("box", "pit", "coloca", "colocar", "troca", "trocar", "usar", "use", "bota", "botar", "poe", "por", "muda", "mudar", "seleciona", "selecionar", "marca", "marcar")
        )
        compound_selected: str | None = None
        if wants_pit_tire_intent and any(
            p in norm
            for p in (
                "pneu de pista seca",
                "pneus de pista seca",
                "pneu pista seca",
                "pneus pista seca",
                "pneu seco",
                "pneus secos",
                "composto seco",
                "slick",
                "slicks",
                "composto dry",
                "pneu dry",
                "pneus dry",
            )
        ):
            compound_selected = "dry"
        elif wants_pit_tire_intent and any(
            p in norm
            for p in (
                "pneu de chuva",
                "pneus de chuva",
                "pneu chuva",
                "pneus chuva",
                "composto chuva",
                "composto de chuva",
                "composto wet",
                "pneu wet",
                "pneus wet",
            )
        ):
            compound_selected = "wet"

        if compound_selected is not None:
            actions.append(CommandAction("set_tire_compound", {"compound": compound_selected}))
            actions.append(CommandAction("change_tires", {"lf": True, "rf": True, "lr": True, "rr": True}))
        elif any(p in norm for p in ("sem pneu", "nao troca pneu", "nao trocar pneu", "limpa pneu", "limpar pneu", "tira pneu")):
            actions.append(CommandAction("clear_tires"))
        elif any(p in norm for p in ("quatro pneus", "4 pneus", "todos os pneus", "troca pneu", "trocar pneu", "pneus novos")):
            if any(p in norm for p in ("dianteiro", "frente")):
                actions.append(CommandAction("change_tires", {"lf": True, "rf": True, "lr": False, "rr": False}))
            elif any(p in norm for p in ("traseiro", "atras", "tras")):
                actions.append(CommandAction("change_tires", {"lf": False, "rf": False, "lr": True, "rr": True}))
            elif "esquerd" in norm:
                actions.append(CommandAction("change_tires", {"lf": True, "rf": False, "lr": True, "rr": False}))
            elif "direit" in norm:
                actions.append(CommandAction("change_tires", {"lf": False, "rf": True, "lr": False, "rr": True}))
            else:
                actions.append(CommandAction("change_tires", {"lf": True, "rf": True, "lr": True, "rr": True}))
        elif any(p in norm for p in ("pneus dianteiros", "so dianteiros", "so os dianteiros", "pneus da frente")):
            actions.append(CommandAction("change_tires", {"lf": True, "rf": True, "lr": False, "rr": False}))
        elif any(p in norm for p in ("pneus traseiros", "so traseiros", "so os traseiros", "pneus de tras")):
            actions.append(CommandAction("change_tires", {"lf": False, "rf": False, "lr": True, "rr": True}))
        elif any(p in norm for p in ("lado esquerdo", "pneus esquerdos")):
            actions.append(CommandAction("change_tires", {"lf": True, "rf": False, "lr": True, "rr": False}))
        elif any(p in norm for p in ("lado direito", "pneus direitos")):
            actions.append(CommandAction("change_tires", {"lf": False, "rf": True, "lr": False, "rr": True}))

        if any(p in norm for p in ("para-brisa", "parabrisa", "para brisa", "vidro", "tearoff")):
            actions.append(CommandAction("tearoff_windshield"))

        if any(p in norm for p in ("fast repair", "reparo rapido", "conserto rapido", "conserta o carro")):
            actions.append(CommandAction("fast_repair"))

        m_chat = re.search(r"(?:macro|chat)\s*(?:numero\s*)?(\d{1,2})\b", norm)
        if m_chat:
            macro_id = int(m_chat.group(1))
            if 1 <= macro_id <= 15:
                actions.append(CommandAction("send_chat_macro", {"macro_index": macro_id}))
        elif any(
            p in norm
            for p in (
                "box nessa volta",
                "box nesta volta",
                "entrar no box nessa volta",
                "entrar no box nesta volta",
                "vou entrar no box",
                "vou pro box",
                "quero entrar no box",
                "quero ir pro box",
                "entrar nos boxes",
                "entrando no box",
                "entrando nos boxes",
                "box agora",
                "pit nessa volta",
                "pit nesta volta",
            )
        ):
            actions.append(CommandAction("send_chat_macro", {"macro_index": 1}))
        elif any(p in norm for p in ("avisa", "avisar", "manda no chat", "fala no chat", "escreve no chat", "chat")):
            if any(p in norm for p in ("entrando no box", "entrando nos boxes", "entrar no box", "entrar nos boxes")):
                actions.append(CommandAction("send_chat_macro", {"macro_index": 1}))
            elif any(p in norm for p in ("saindo do box", "saindo dos boxes", "sair do box")):
                actions.append(CommandAction("send_chat_macro", {"macro_index": 2}))
            elif "direita" in norm:
                actions.append(CommandAction("send_chat_macro", {"macro_index": 3}))
            elif "esquerda" in norm:
                actions.append(CommandAction("send_chat_macro", {"macro_index": 4}))
            elif "obrigado" in norm:
                actions.append(CommandAction("send_chat_macro", {"macro_index": 5}))
            elif "desculpa" in norm:
                actions.append(CommandAction("send_chat_macro", {"macro_index": 6}))

        has_pit_service_action = any(a.name not in ("send_chat_macro", "set_overlay", "set_overlays_locked") for a in actions)
        if is_exclusive_service and has_pit_service_action and all(a.name != "clear_all" for a in actions):
            actions.insert(0, CommandAction("clear_all"))

        # Comandos diretos de Overlays do Monitor 1 (ocultar/mostrar/travar/destravar)
        overlay_actions = CommandRouter._parse_overlay_actions(norm)
        actions.extend(overlay_actions)

        return actions

    @staticmethod
    def _parse_overlay_actions(norm: str) -> list[CommandAction]:
        # Tolerancia a erros comuns do Google STT pt-BR para "overlay(s)" ("overland", "uber(s)")
        has_overlay_word = bool(
            re.search(r"\b(overlay|overlays|overland|overlands|uber|ubers)\b", norm)
        )
        if any(w in norm for w in ("destrava", "destravar", "libera", "liberar")) and has_overlay_word:
            return [CommandAction("set_overlays_locked", {"locked": False})]
        if any(w in norm for w in ("trava", "travar", "fixa", "fixar", "bloqueia", "bloquear")) and has_overlay_word:
            return [CommandAction("set_overlays_locked", {"locked": True})]

        want_hide = bool(
            re.search(
                r"\b(oculta|ocultar|esconde|esconder|desativa|desativar|desliga|desligar|fecha|fechar|tira|tirar|remove|remover|some|sumir|desabilita|desabilitar)\b",
                norm,
            )
        )
        want_show = bool(
            re.search(
                r"\b(ativa|ativar|liga|ligar|mostra|mostrar|exibe|exibir|abre|abrir|coloca|colocar|habilita|habilitar|volta|voltar)\b",
                norm,
            )
        )
        if not (want_hide or want_show):
            return []
        # Se ambos aparecerem (ex: "desativa"), prioriza ocultar
        enabled = not want_hide

        targets: list[str] = []
        if any(w in norm for w in ("grid", "standing", "standings", "classificacao", "tabela")) or (
            has_overlay_word and bool(re.search(r"\bgr\b", norm))
        ):
            targets.append("standings")
        if any(w in norm for w in ("relative", "relativo", "relativos")):
            targets.append("relative")
        if any(w in norm for w in ("spotter", "rejoin")):
            targets.append("spotter_rejoin")
        if any(w in norm for w in ("inputs", "input", "pedais", "pedal")):
            targets.append("inputs")
        if any(w in norm for w in ("radar", "proximidade")):
            targets.append("radar")
        if any(w in norm for w in ("pit lane", "pitlane", "barra de pit", "barra do pit", "limitador")):
            targets.append("pit_lane")
        if any(w in norm for w in ("barra de delta", "delta bar")) or (has_overlay_word and "delta" in norm):
            targets.append("delta_bar")
        if any(w in norm for w in ("mini combustivel", "overlay de combustivel", "combustivel flutuante", "mini fuel")):
            targets.append("mini_fuel")
        if (
            any(w in norm for w in ("mapa da pista", "track map", "trackmap"))
            or (has_overlay_word and re.search(r"\bmapa\b(?!\s+(?:de|do)\s+(?:motor|combustivel|mistura|potencia|torque|freio))", norm))
            or re.search(
                r"\b(?:oculta|ocultar|esconde|esconder|desativa|desativar|desliga|desligar|fecha|fechar|tira|tirar|remove|remover|some|sumir|desabilita|desabilitar|ativa|ativar|liga|ligar|mostra|mostrar|exibe|exibir|abre|abrir|coloca|colocar|habilita|habilitar|volta|voltar)\s+(?:o\s+)?mapa\b(?!\s+(?:de|do)\s+(?:motor|combustivel|mistura|potencia|torque|freio))",
                norm,
            )
        ):
            targets.append("track_map")

        if targets:
            # Evita falso positivo em perguntas sem mencao de overlay/tela quando fala de "volante" ou similar
            if has_overlay_word or any(
                w in norm
                for w in (
                    "grid",
                    "standing",
                    "standings",
                    "relative",
                    "relativo",
                    "spotter",
                    "rejoin",
                    "inputs",
                    "pedais",
                    "radar",
                    "proximidade",
                    "pit lane",
                    "pitlane",
                    "barra de pit",
                    "barra do pit",
                    "barra de delta",
                    "delta bar",
                    "mini combustivel",
                    "mini fuel",
                    "mapa",
                    "track map",
                    "tela",
                )
            ):
                return [CommandAction("set_overlay", {"target": t, "enabled": enabled}) for t in targets]
            return []

        # NUNCA ativa/desativa "all" quando o piloto especificou um alvo desconhecido ("overlay de xyz").
        # So retorna "all" quando o pedido e explicitamente coletivo/plural ("todos", "tudo", "os overlays").
        has_unknown_specific_target = bool(
            re.search(r"\b(?:overlay|overlays|overland|overlands|uber|ubers)\s+(?:de|do|da)\s+\w+", norm)
        )
        wants_all_explicit = bool(
            re.search(r"\b(todos|todas|tudo|overlays|overlands|ubers)\b", norm)
        )
        if has_overlay_word and wants_all_explicit and not has_unknown_specific_target:
            return [CommandAction("set_overlay", {"target": "all", "enabled": enabled})]
        return []

    @staticmethod
    def validate_raw_actions(raw_actions: Any) -> list[CommandAction]:
        """Valida estritamente acoes vindas da IA (whitelist + limites seguros)."""
        if not isinstance(raw_actions, list):
            return []
        validated: list[CommandAction] = []
        for item in raw_actions:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("action") or "").strip().lower()
            if name not in ALLOWED_ACTIONS:
                continue
            params = item.get("params") if isinstance(item.get("params"), dict) else item

            if name == "set_fuel":
                try:
                    liters = float(params.get("liters", 0))
                except (TypeError, ValueError):
                    continue
                if 0.0 <= liters <= 150.0:
                    validated.append(CommandAction("set_fuel", {"liters": round(liters, 1)}))
            elif name == "change_tires":
                validated.append(
                    CommandAction(
                        "change_tires",
                        {
                            "lf": bool(params.get("lf", False)),
                            "rf": bool(params.get("rf", False)),
                            "lr": bool(params.get("lr", False)),
                            "rr": bool(params.get("rr", False)),
                        },
                    )
                )
            elif name == "set_tire_compound":
                raw_comp = str(params.get("compound") or "").strip().lower()
                if raw_comp in ("dry", "wet", "seco", "chuva", "slick", "rain", "soft", "medium", "hard"):
                    norm_comp = "wet" if raw_comp in ("wet", "chuva", "rain") else ("dry" if raw_comp in ("dry", "seco", "slick") else raw_comp)
                    validated.append(CommandAction("set_tire_compound", {"compound": norm_comp}))
            elif name == "send_chat_macro":
                try:
                    idx = int(params.get("macro_index", 0))
                except (TypeError, ValueError):
                    continue
                if 1 <= idx <= 15:
                    validated.append(CommandAction("send_chat_macro", {"macro_index": idx}))
            elif name == "set_overlay":
                target = str(params.get("target") or "").strip().lower()
                if target in VALID_OVERLAY_IDS or target == "all":
                    validated.append(CommandAction("set_overlay", {"target": target, "enabled": bool(params.get("enabled", True))}))
            elif name == "set_overlays_locked":
                validated.append(CommandAction("set_overlays_locked", {"locked": bool(params.get("locked", True))}))
            else:
                validated.append(CommandAction(name))
        return validated

    @staticmethod
    def execute_actions(
        actions: list[CommandAction],
        state: RaceState,
        pit: PitController | None,
        overlay_handler: Callable[[dict[str, Any]], None] | None = None,
    ) -> list[str]:
        """Executa apenas acoes ja validadas no PitController e/ou OverlayManager."""
        executed: list[str] = []
        prev_announce = pit._announce_confirmations if pit is not None else False
        if pit is not None:
            pit._announce_confirmations = False
        try:
            for act in actions:
                if act.name == "set_overlay":
                    if overlay_handler is None:
                        continue
                    target = str(act.params.get("target", "all"))
                    enabled = bool(act.params.get("enabled", True))
                    if target == "all":
                        patch = {oid: {"enabled": enabled} for oid in VALID_OVERLAY_IDS}
                    else:
                        patch = {target: {"enabled": enabled}}
                    overlay_handler(patch)
                    lbl = OVERLAY_LABELS.get(target, target)
                    verb = "ativado" if enabled else "ocultado"
                    if target == "all":
                        verb = "ativados" if enabled else "ocultados"
                    executed.append(f"{lbl} {verb}")
                    continue
                if act.name == "set_overlays_locked":
                    if overlay_handler is None:
                        continue
                    locked = bool(act.params.get("locked", True))
                    overlay_handler({"locked": locked})
                    executed.append("overlays travados" if locked else "overlays destravados para arrastar")
                    continue
                if pit is None:
                    continue
                if act.name == "clear_all":
                    pit.clear_all()
                    executed.append("serviços de box limpos")
                elif act.name == "clear_fuel":
                    pit.clear_fuel()
                    executed.append("abastecimento desmarcado")
                elif act.name == "set_fuel":
                    liters = float(act.params["liters"])
                    max_cap = min(150.0, float(state.fuel.max_capacity_l)) if state.fuel.max_capacity_l else 150.0
                    if liters > max_cap:
                        liters = max_cap
                        pit.set_fuel(liters)
                        executed.append(f"{int(round(liters))} litros (limitado à capacidade máxima do tanque)")
                    elif liters < 0.0:
                        executed.append("valor de combustível inválido ignorado")
                    else:
                        pit.set_fuel(liters)
                        executed.append(f"{int(round(liters))} litros de combustível")
                elif act.name == "set_fuel_auto":
                    liters = pit.set_fuel_to_finish(state)
                    if liters is not None:
                        executed.append(f"{liters:.0f} litros calculados até o fim")
                    else:
                        executed.append("combustível ainda sem média para cálculo automático")
                elif act.name == "set_tire_compound":
                    comp = str(act.params.get("compound", "dry")).lower()
                    pit.set_tire_compound(comp)
                    comp_lbl = "pneu de pista seca (Dry)" if comp == "dry" else ("pneu de chuva (Wet)" if comp == "wet" else f"composto {comp}")
                    executed.append(f"composto selecionado: {comp_lbl}")
                elif act.name == "clear_tires":
                    pit.clear_tires()
                    executed.append("troca de pneus desmarcada")
                elif act.name == "change_tires":
                    lf = bool(act.params.get("lf"))
                    rf = bool(act.params.get("rf"))
                    lr = bool(act.params.get("lr"))
                    rr = bool(act.params.get("rr"))
                    pit.change_tires(lf=lf, rf=rf, lr=lr, rr=rr)
                    if lf and rf and lr and rr:
                        executed.append("troca dos quatro pneus")
                    elif lf and rf and not lr and not rr:
                        executed.append("troca dos pneus dianteiros")
                    elif lr and rr and not lf and not rf:
                        executed.append("troca dos pneus traseiros")
                    elif lf and lr and not rf and not rr:
                        executed.append("troca dos pneus esquerdos")
                    elif rf and rr and not lf and not lr:
                        executed.append("troca dos pneus direitos")
                    else:
                        wheels = [w for w, on in (("LF", lf), ("RF", rf), ("LR", lr), ("RR", rr)) if on]
                        executed.append(f"troca de pneus {', '.join(wheels)}" if wheels else "pneus desmarcados")
                elif act.name == "tearoff_windshield":
                    pit.tearoff_windshield()
                    executed.append("limpeza de para-brisa")
                elif act.name == "fast_repair":
                    pit.fast_repair()
                    executed.append("reparo rápido ativado")
                elif act.name == "send_chat_macro":
                    idx = int(act.params["macro_index"])
                    pit.send_chat_macro(idx)
                    executed.append(f"macro de chat {idx} enviada")
        finally:
            if pit is not None:
                pit._announce_confirmations = prev_announce
        return executed

    def try_handle_local(
        self,
        text: str,
        state: RaceState,
        pit: PitController | None,
        overlay_handler: Callable[[dict[str, Any]], None] | None = None,
    ) -> RoutedExecution:
        """Tenta resolver comandos diretos de pit/chat/overlays localmente em < 2 ms."""
        actions = self.parse_local_actions(text)
        if not actions:
            return RoutedExecution(handled=False, reply="")

        executed = self.execute_actions(actions, state, pit, overlay_handler=overlay_handler)
        if not executed:
            return RoutedExecution(handled=False, reply="")

        if executed and executed[0] == "serviços de box limpos" and len(executed) > 1:
            reply = "Confirmado: demais serviços de box desmarcados, apenas " + ", ".join(executed[1:]) + "."
        elif len(actions) == 1 and actions[0].name == "send_chat_macro" and actions[0].params.get("macro_index") == 1:
            plan = decode_pit_service_plan(
                state.pit.pit_sv_flags,
                state.pit.pit_sv_fuel_l,
                state.pit.pit_sv_tire_compound,
            )
            parts: list[str] = []
            if plan["fuel_enabled"]:
                parts.append(f"{plan['fuel_liters']:.0f} litros")
            if plan["tires"]:
                t_txt = plan["tires_summary"]
                if plan.get("tire_compound"):
                    t_txt += f" ({plan['tire_compound']})"
                parts.append(t_txt)
            if plan["windshield_tearoff"]:
                parts.append("para-brisa")
            if plan["fast_repair"]:
                parts.append("reparo rápido")
            svc_txt = ", ".join(parts) if parts else "sem serviços extras marcados"
            reply = f"Box nesta volta confirmado e avisado no chat. Programado: {svc_txt}."
        else:
            reply = "Confirmado: " + ", ".join(executed) + "."
        return RoutedExecution(handled=True, reply=reply, executed_descriptions=executed)
