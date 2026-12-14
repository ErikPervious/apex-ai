from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any
import unicodedata

from src.actions.pit_controller import PitController
from src.telemetry.state import RaceState


ALLOWED_ACTIONS = {
    "set_fuel",
    "set_fuel_auto",
    "clear_fuel",
    "change_tires",
    "clear_tires",
    "tearoff_windshield",
    "fast_repair",
    "clear_all",
    "send_chat_macro",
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

        if any(p in norm for p in ("sem pneu", "nao troca pneu", "nao trocar pneu", "limpa pneu", "limpar pneu", "tira pneu")):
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

        has_pit_service_action = any(a.name != "send_chat_macro" for a in actions)
        if is_exclusive_service and has_pit_service_action and all(a.name != "clear_all" for a in actions):
            actions.insert(0, CommandAction("clear_all"))

        return actions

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
            elif name == "send_chat_macro":
                try:
                    idx = int(params.get("macro_index", 0))
                except (TypeError, ValueError):
                    continue
                if 1 <= idx <= 15:
                    validated.append(CommandAction("send_chat_macro", {"macro_index": idx}))
            else:
                validated.append(CommandAction(name))
        return validated

    @staticmethod
    def execute_actions(
        actions: list[CommandAction],
        state: RaceState,
        pit: PitController,
    ) -> list[str]:
        """Executa apenas acoes ja validadas no PitController (com anuncio silencioso para evitar duplo audio)."""
        executed: list[str] = []
        prev_announce = pit._announce_confirmations
        pit._announce_confirmations = False
        try:
            for act in actions:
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
            pit._announce_confirmations = prev_announce
        return executed

    def try_handle_local(
        self,
        text: str,
        state: RaceState,
        pit: PitController | None,
    ) -> RoutedExecution:
        """Tenta resolver comandos diretos de pit/chat localmente em < 2 ms."""
        actions = self.parse_local_actions(text)
        if not actions or pit is None:
            return RoutedExecution(handled=False, reply="")

        executed = self.execute_actions(actions, state, pit)
        if not executed:
            return RoutedExecution(handled=False, reply="")

        if executed and executed[0] == "serviços de box limpos" and len(executed) > 1:
            reply = "Confirmado: demais serviços de box desmarcados, apenas " + ", ".join(executed[1:]) + "."
        else:
            reply = "Confirmado: " + ", ".join(executed) + "."
        return RoutedExecution(handled=True, reply=reply, executed_descriptions=executed)
