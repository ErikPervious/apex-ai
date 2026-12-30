from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import re
from typing import Any
import unicodedata

from src.actions.pit_controller import PitController
from src.telemetry.state import RaceState, compute_fuel_strategy, decode_pit_service_plan


VALID_OVERLAY_IDS = (
    "standings",
    "relative",
    "spotter_rejoin",
    "inputs",
    "radar",
    "pit_lane",
    "delta_bar",
    "gap_rivals",
    "mini_fuel",
    "track_map",
    "apex_ai",
)
OVERLAY_LABELS = {
    "standings": "overlay de grid",
    "relative": "overlay de relative",
    "spotter_rejoin": "overlay de spotter e rejoin",
    "inputs": "overlay de inputs",
    "radar": "radar de proximidade",
    "pit_lane": "overlay de pit lane",
    "delta_bar": "barra de delta",
    "gap_rivals": "delta frente e trás",
    "mini_fuel": "mini overlay de combustível",
    "track_map": "mapa da pista",
    "apex_ai": "overlay do Apex AI",
    "all": "todos os overlays",
}

VALID_UI_TABS = ("pitwall", "grid", "telemetry", "overlays", "discord", "help", "settings", "credits", "allinone")
VALID_UI_SUBVIEWS = ("standings", "relative", "map")
UI_TAB_LABELS = {
    "pitwall": "Pit Wall",
    "grid": "Grid & Mapa",
    "telemetry": "Telemetria",
    "overlays": "Overlays & OBS",
    "discord": "Discord Paddock 47",
    "help": "Ajuda",
    "settings": "Configurações",
    "credits": "Créditos",
    "allinone": "Painel All-in-One",
}

ALLOWED_ACTIONS = {
    "set_fuel",
    "set_fuel_auto",
    "set_fuel_only",
    "clear_fuel",
    "change_tires",
    "set_tire_compound",
    "clear_tires",
    "tearoff_windshield",
    "fast_repair",
    "clear_all",
    "send_chat_macro",
    "send_chat_text",
    "set_overlay",
    "set_overlays_locked",
    "navigate_ui",
    "set_volume",
    "adjust_volume",
    "set_speech_speed",
    "adjust_speech_speed",
    "set_voice",
    "revert_last_action",
}

REVERSIBLE_ACTION_DOMAINS: dict[str, str] = {
    "set_fuel": "pit",
    "set_fuel_auto": "pit",
    "set_fuel_only": "pit",
    "clear_fuel": "pit",
    "change_tires": "pit",
    "set_tire_compound": "pit",
    "clear_tires": "pit",
    "tearoff_windshield": "pit",
    "fast_repair": "pit",
    "clear_all": "pit",
    "set_overlay": "overlays",
    "set_overlays_locked": "overlays",
    "navigate_ui": "ui_nav",
    "set_volume": "volume",
    "adjust_volume": "volume",
    "set_speech_speed": "speech_speed",
    "adjust_speech_speed": "speech_speed",
    "set_voice": "voice",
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


def _as_bool(value: Any, default: bool) -> bool:
    """Interpreta booleanos da IA, que as vezes chegam como texto ("false" nao pode virar True)."""
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in ("true", "1", "yes", "sim", "on"):
            return True
        if norm in ("false", "0", "no", "nao", "não", "off", "null", "none", ""):
            return False
        return default
    return bool(value)


def _normalize(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text.lower())
    clean = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", clean).strip()


def _strip_inner_punct(norm: str) -> str:
    cleaned = re.sub(r"(?<!\d)[,.;:!?]+|[,.;:!?]+(?!\d)", " ", norm)
    return re.sub(r"\s+", " ", cleaned).strip()


def _fix_stt_typos(norm: str) -> str:
    """Corrige erros foneticos inequivocos do STT pt-BR sem alterar o sentido."""
    fixed = re.sub(r"\b(?:xat|chete)\b", "chat", norm)
    fixed = re.sub(r"\b(?:volumi|volum)\b", "volume", fixed)
    fixed = re.sub(r"\b(?:abastesse|abastese|ababstec\w*)\b", "abastecer", fixed)
    fixed = re.sub(r"\b(?:pitwall|pit uol)\b", "pit wall", fixed)
    fixed = re.sub(r"\b(?:discorde|discor)\b", "discord", fixed)
    fixed = re.sub(r"\b(?:gris|griche|gride)\b", "grid", fixed)
    fixed = re.sub(r"\bcom\s+mutar\b", "como ta", fixed)
    fixed = re.sub(r"\bfabir\b", "faber", fixed)
    fixed = re.sub(r"\bcadupe?\b", "cadu", fixed)
    fixed = re.sub(r"\bprocar\b", "trocar", fixed)
    fixed = re.sub(r"\bpaul\s+gap\b", "qual o gap", fixed)
    fixed = re.sub(r"\b(?:caudando|call\s+dano|qual\s+dando)\b", "qual dano", fixed)
    fixed = re.sub(r"\b(?:espineo|espineus|os\s+pineo|pinio)\b", "os pneus", fixed)
    fixed = re.sub(r"\b(?:nao|no)\s+e\s+racing\b", "no iracing", fixed)
    fixed = re.sub(r"\b(?:overlilicoes|overleis|overlei)\b", "overlays", fixed)
    fixed = re.sub(r"\bpetiva\b", "ativa", fixed)
    fixed = re.sub(r"\binisativa\b", "desativa", fixed)
    fixed = re.sub(r"\breparar\s+o\s+rapida\b", "reparo rapido", fixed)
    fixed = re.sub(r"\bboz\b", "box", fixed)
    fixed = re.sub(r"\b(?:voleide|volei|vole)\s+(?:(?:de|do|da)\s+)?", "overlay de ", fixed)
    fixed = re.sub(r"\b(?:optemos|pouco temos)\s+no\s+(?:box|pit)\b", "o que temos no box", fixed)
    fixed = re.sub(r"\bcome\s+a\s+posicao\b", "qual e a posicao", fixed)
    fixed = re.sub(r"\b(?:4|quatro|cola)\s+condicao\s+do\s+(?:carro|cao)\b", "qual a condicao do carro", fixed)
    fixed = re.sub(r"\bcondicao\s+do\s+cao\b", "condicao do carro", fixed)
    fixed = re.sub(r"\bcontos\s+acidente\s*s?\s*seutive\b", "quantos incidentes eu tive", fixed)
    fixed = re.sub(r"\brepair\s+o\s+rapido\b", "reparo rapido", fixed)
    fixed = re.sub(r"\bcall\s+plan\s+de\s+box\b", "qual o plano de box", fixed)
    fixed = re.sub(r"\bcomo\s+tal\s+desgaste\b", "como ta o desgaste", fixed)
    fixed = re.sub(r"\bsof(?:icais|\s+cais)\b", "qual o sof", fixed)
    # Erros foneticos reais das corridas de 29/12/2026 + variacoes PT-PT/PT-BR
    fixed = re.sub(
        r"^(?:e\s+vestir|devistei|revestes?|revertei?)(?:[\s,.;:!?]+(?:porra|caralho|merda))?[\s,.;:!?]*$",
        "reverter",
        fixed,
    )
    fixed = re.sub(r"\be\s+zaciv(a|ar)\b", r"desativ\1", fixed)
    fixed = re.sub(r"\b(?:zaciv|disativ)(a|ar)\b", r"desativ\1", fixed)
    fixed = re.sub(r"\bdesativ(a|ar)[\s,.;:!?]+(?:a[\s,.;:!?]+)?(?:todos|todo)\b", r"desativ\1 tudo", fixed)
    fixed = re.sub(r"\broca(?:[\s,.;:!?]+to[\s,.;:!?]+dos|[\s,.;:!?]+todos)\b", "troca todos", fixed)
    fixed = re.sub(r"\b(?:em[\s,.;:!?]+put[sz]?|imput[sz]?|in[\s,.;:!?]+put[sz]?)(?:[\s,.;:!?]*60[\s,.;:!?]*(?:hz|h|hertz))?\b", "inputs", fixed)
    fixed = re.sub(
        r"\bo\s+verde\s+(?:de|do|da|e)\s+(grid|grigia|grintes|relative|relativo|radar|inputs|delta|mapa)\b",
        r"overlay de \1",
        fixed,
    )
    fixed = re.sub(r"\b(?:grintes|grigia)\b", "grid", fixed)
    fixed = re.sub(r"\brelativ\b", "relative", fixed)
    fixed = re.sub(r"\b(?:alvivo|ai[\s,.;:!?]+vivo)\b", "apex ai", fixed)
    fixed = re.sub(r"\bdeota\b", "delta", fixed)
    fixed = re.sub(r"\b(?:estint|estinte|extint)\b", "stint", fixed)
    fixed = re.sub(r"\bdiante[\s,.;:!?]+direto\b", "dianteiro direito", fixed)
    fixed = re.sub(r"\bdiante[\s,.;:!?]+esquerdo\b", "dianteiro esquerdo", fixed)
    fixed = re.sub(r"\bpara\s+mulhar\b", "para molhado", fixed)
    fixed = re.sub(r"\bpaul\s+plano\b", "qual o plano", fixed)
    fixed = re.sub(r"\bvota\s+as\s+pessoas\b", "quantas pessoas", fixed)
    fixed = re.sub(r"\bboxe\b", "box", fixed)
    fixed = re.sub(r"\bdetras\b", "de tras", fixed)
    fixed = re.sub(r"\batraz\b", "atras", fixed)
    return fixed


_FILLER_ONLY_WORDS = {
    "e",
    "eh",
    "a",
    "ah",
    "ha",
    "o",
    "uh",
    "uhm",
    "hm",
    "hmm",
    "ta",
    "ne",
    "tipo",
    "entao",
    "assim",
    "ok",
    "oi",
    "ei",
    "ola",
}

_DANGLING_END_WORDS = {
    "o",
    "a",
    "os",
    "as",
    "um",
    "uma",
    "de",
    "do",
    "da",
    "dos",
    "das",
    "no",
    "na",
    "nos",
    "nas",
    "pro",
    "pra",
    "para",
    "com",
    "e",
    "ou",
    "que",
    "em",
    "sobre",
    "nessa",
    "nesta",
}


_TRUNCATED_CORRUPTED_COMMANDS = {
    "manda no chat",
    "mandar no chat",
    "escreve no chat",
    "escrever no chat",
    "digita no chat",
    "digitar no chat",
    "fala no chat",
    "falar no chat",
    "envia no chat",
    "enviar no chat",
    "avisa no chat",
    "avisar no chat",
    "fala sobre",
    "coloca",
    "colocar",
    "abastece",
    "abastecer",
    "troca",
    "trocar",
    "troca os",
    "troca as",
    "troca so",
    "box nessa",
    "desativa",
    "ativa",
    "oculta",
    "esconde",
    "abre",
    "mostra",
    "volume",
    "volume para",
    "volume em",
    "muda volume",
    "aumenta",
    "abaixa",
    "diminui",
    "apex",
    "engenheiro",
    "ei",
    "oi",
    "ola",
    "ok",
    "uh",
    "uhm",
    "hm",
    "hmm",
    "ah",
    "eh",
    "krrr",
    "a",
    "o",
    "e",
}

_MACRO_TEXT_ALIASES: dict[str, int] = {
    "entrando no box": 1,
    "entrando nos boxes": 1,
    "entrar no box": 1,
    "pitting in": 1,
    "saindo do box": 2,
    "saindo dos boxes": 2,
    "sair do box": 2,
    "pitting out": 2,
    "passa pela esquerda": 3,
    "passa esquerda": 3,
    "pass left": 3,
    "esquerda": 3,
    "passa pela direita": 4,
    "passa direita": 4,
    "pass right": 4,
    "direita": 4,
    "desculpa": 5,
    "desculpe": 5,
    "desculpas": 5,
    "foi mal": 5,
    "perdao": 5,
    "sorry": 5,
    "sory": 5,
    "obrigado": 6,
    "obrigada": 6,
    "valeu": 6,
    "thanks": 6,
    "thank you": 6,
}

_CHAT_PREFIX_STRIP_RE = re.compile(
    r"^(?:a\s+mensagem\s+|o\s+texto\s+|uma?\s+mensagem\s+|mensagem\s+|texto\s+|uma?\s+|dizendo\s+|escrito\s+|que\s+|pra\s+|para\s+|pro\s+|enviar\s+|mandar\s+)+",
    re.IGNORECASE,
)


def _strip_wake_prefix(text: str) -> str:
    return re.sub(
        r"^(?:(?:ei|oi|ola|ok)\s+)?(?:apex|engenheiro)[,\s:!?.-]*",
        "",
        text.strip(),
        flags=re.IGNORECASE,
    ).strip()


def _sanitize_chat_text(text: str) -> str:
    cleaned = "".join(ch if ch.isprintable() and ch not in "\r\n\t" else " " for ch in (text or ""))
    cleaned = " ".join(cleaned.strip(" \"'.,;:-!?").split())
    cleaned = _CHAT_PREFIX_STRIP_RE.sub("", cleaned).strip(" \"'.,;:-!?")
    cleaned = cleaned[:80].strip()
    if not cleaned:
        return ""
    return cleaned[0].upper() + cleaned[1:]


_FACTUAL_BLOCK_MARKERS = (
    "vale a pena",
    "devo ",
    "compensa",
    "melhor momento",
    "estrateg",
    "undercut",
    "overcut",
    "estender",
    "esticar",
    "economiz",
    "poupar",
    "curva",
    "setor",
    "apex",
    "freada",
    "entrada",
    "saida",
    "historico",
    "carreira",
    "evolu",
    "melhorei",
    "por que",
    "porque",
    "como melhorar",
    "o que acha",
    "analis",
    "explica",
    "resumo",
    "como esta a corrida",
    "como ta a corrida",
    "quais overlays",
    "qual overlay",
    "quais comandos",
    "o que voce faz",
    "e se ",
    "compar",
    "diferenca",
    "ritmo",
    "mais rapido",
    "mais lento",
    "alcancar",
    "vale parar",
    "paro agora",
    "parar agora",
    "entro agora",
    "faco undercut",
)

_FACTUAL_ACTION_INTENT_RE = re.compile(
    r"\b("
    r"prepara|preparar|agenda|agendar|programa|programar|coloca|colocar|bota|botar|poe|por|"
    r"troca|trocar|abastece|abastecer|ativa|ativar|desativa|desativar|desmarca|desmarcar|"
    r"limpa|limpar|zera|zerar|oculta|ocultar|esconde|esconder|mostra|mostrar|abre|abrir|"
    r"manda|mandar|envia|enviar|avisa|avisar|aumenta|abaixa|diminui|muta|silencia|"
    r"reverte|reverter|reverta|desfaz|desfazer|desfaca|"
    r"deixa\s+preparad[oa]|deixa\s+marcad[oa]|deixa\s+programad[oa]"
    r")\b"
)

_VOICE_INFO_PHRASES = ("trocar a voz", "trocar de voz", "mudar a voz")


def _spoken_lap_time(sec: float | None) -> str:
    if sec is None or sec <= 0:
        return "ainda não registrada"
    mins = int(sec // 60)
    rem = sec - mins * 60
    whole = int(rem)
    tenth = int(round((rem - whole) * 10))
    if tenth == 10:
        whole += 1
        tenth = 0
    if whole == 60:
        mins += 1
        whole = 0
    if mins > 0:
        return f"{mins} minuto{'s' if mins != 1 else ''} e {whole} ponto {tenth}"
    return f"{whole} ponto {tenth} segundos"


class CommandRouter:
    """Parser deterministico rapido em pt-BR + validador estrito anti-alucinacao de comandos."""

    @staticmethod
    def is_corrupted_or_noise(text: str) -> bool:
        """Detecta transcricao vazia, ruido curto ou comando truncado sem argumento."""
        raw = _strip_wake_prefix(text or "")
        if not raw:
            return True
        if not re.search(r"[a-zA-Z0-9áàâãéêíóôõúçÁÀÂÃÉÊÍÓÔÕÚÇ]", raw):
            return True
        norm = _fix_stt_typos(_normalize(raw))
        norm = re.sub(r"[^\w\s]", "", norm).strip()
        if not norm:
            return True
        if norm in _TRUNCATED_CORRUPTED_COMMANDS:
            return True
        if re.search(r"\b(?:ctrl|control)\s*z\b", norm):
            return False
        tokens = norm.split()
        if tokens and all(tok in _FILLER_ONLY_WORDS for tok in tokens):
            return True
        if 1 <= len(tokens) <= 4 and tokens[-1] in _DANGLING_END_WORDS:
            return True
        compact = norm.replace(" ", "")
        if len(compact) <= 2:
            return True
        # Sequencia de consoantes sem vogal (ex: "krrr", "pssst") ou mesma letra repetida
        if len(set(compact)) == 1 and len(compact) >= 3:
            return True
        if len(compact) >= 4 and not re.search(r"[aeiouy0-9]", compact):
            return True
        return False

    @staticmethod
    def _is_aborted_speech(norm: str) -> bool:
        return bool(
            re.search(
                r"\b(?:esquece|esqueca|deixa\s+pra\s+la|deixa\s+quieto|nada\s+nao|cancela\s+a\s+fala|ignora\s+isso|nao\s+era\s+nada)\b",
                norm,
            )
        )

    @staticmethod
    def _parse_revert_action(norm: str) -> list[CommandAction]:
        if re.match(r"^(?:como|o\s+que|pra\s+que|para\s+que|qual)\b", norm):
            return []
        if re.search(r"\b(?:reverter|reverte|reverta|desfazer|desfaz|desfaca|desfas|undo)\b", norm):
            return [CommandAction("revert_last_action")]
        if re.search(r"\b(?:ctrl|control)\s*z\b", norm):
            return [CommandAction("revert_last_action")]
        if re.search(r"\bnao\s+era\s+isso\b[\s,.:;-]*\b(?:volta|cancela)\b", norm):
            return [CommandAction("revert_last_action")]
        phrases = (
            "volta como estava",
            "voltar como estava",
            "volta como tava",
            "voltar como tava",
            "volta ao que estava",
            "voltar ao que estava",
            "volta ao estado anterior",
            "voltar ao estado anterior",
            "volta pro que estava",
            "volta para o que estava",
            "volta o que estava",
            "volta o que voce fez",
            "volta o que fez",
            "voltar o que voce fez",
            "voltar o que fez",
            "cancela o que voce fez",
            "cancela o que fez",
            "cancelar o que voce fez",
            "cancelar o que fez",
            "cancela o ultimo comando",
            "cancelar o ultimo comando",
            "cancela a ultima acao",
            "cancelar a ultima acao",
            "cancela o ultimo ajuste",
            "cancelar o ultimo ajuste",
            "cancela a ultima alteracao",
            "cancelar a ultima alteracao",
            "cancela isso que voce fez",
        )
        if any(p in norm for p in phrases):
            return [CommandAction("revert_last_action")]
        return []

    @staticmethod
    def _parse_volume_actions(norm: str) -> list[CommandAction]:
        has_audio_ctx = any(w in norm for w in ("volume", "audio", "voz", "som", "engenheiro", "radio", "apex"))
        if re.search(r"\b(desmuta|desmutar|tirar do mudo|tira do mudo|reativa o som|ativa o som|volta o som|liga o audio|liga o som)\b", norm):
            return [CommandAction("set_volume", {"percent": -1})]
        if re.search(r"\b(muta|mutar|silencia|silenciar|ficar mudo|fica mudo|deixa mudo)\b", norm):
            if has_audio_ctx or norm.strip() in ("muta", "mutar", "silencia", "silenciar"):
                return [CommandAction("set_volume", {"percent": 0})]

        if "volume" in norm:
            m_pct = re.search(
                r"\bvolume\s+(?:para|pra|pro|em|no|na|a|de)?\s*(\d{1,3})\s*(?:%|por\s*cento)?\b",
                norm,
            )
            if not m_pct:
                m_pct = re.search(
                    r"\b(?:coloca|poe|deixa|ajusta|aumenta|abaixa|diminui|bota)\s+(?:o\s+)?volume\s+(?:para|pra|em|no|a)?\s*(\d{1,3})\s*(?:%|por\s*cento)?\b",
                    norm,
                )
            if m_pct:
                pct = max(0, min(100, int(m_pct.group(1))))
                return [CommandAction("set_volume", {"percent": pct})]
            if re.search(r"\b(?:no\s+)?maximo\b|\btalo\b", norm):
                return [CommandAction("set_volume", {"percent": 100})]
            if re.search(r"\b(?:no\s+)?minimo\b", norm):
                return [CommandAction("set_volume", {"percent": 15})]
            if re.search(r"\bbaixo\b", norm):
                return [CommandAction("set_volume", {"percent": 30})]
            if re.search(r"\bmedio\b|\bmetade\b", norm):
                return [CommandAction("set_volume", {"percent": 60})]
            if re.search(r"\balto\b", norm):
                return [CommandAction("set_volume", {"percent": 90})]

        if any(w in norm for w in ("volume", "audio", "voz", "som")) and "velocidade" not in norm:
            if re.search(r"\b(aumenta|aumentar|sobe|subir|mais alto|eleva)\b", norm):
                return [CommandAction("adjust_volume", {"delta": 15})]
            if re.search(r"\b(abaixa|abaixar|baixa|baixar|diminui|diminuir|reduz|reduzir|mais baixo)\b", norm):
                return [CommandAction("adjust_volume", {"delta": -15})]
        return []

    @staticmethod
    def _parse_speech_speed_actions(norm: str) -> list[CommandAction]:
        has_voice_ctx = bool(
            re.search(r"\b(fala|falar|voz|velocidade|engenheiro|apex|audio|ritmo da fala)\b", norm)
        )
        m_num = re.search(
            r"\bvelocidade\s+(?:da\s+(?:fala|voz)|do\s+(?:engenheiro|apex))?\s*(?:para|pra|pro|em|no|a|de)?\s*(\d(?:[.,]\d{1,2})?|\d{2,3}\s*%)\b",
            norm,
        )
        if m_num and has_voice_ctx:
            raw_val = m_num.group(1).replace(" ", "").replace(",", ".")
            if raw_val.endswith("%"):
                spd = max(0.75, min(1.65, float(raw_val[:-1]) / 100.0))
            else:
                spd = max(0.75, min(1.65, float(raw_val)))
            return [CommandAction("set_speech_speed", {"speed": round(spd, 2)})]
        if has_voice_ctx and re.search(r"\bvelocidade\s+(?:normal|padrao)\b", norm):
            return [CommandAction("set_speech_speed", {"speed": 1.18})]
        if re.search(
            r"\b(?:fala|falar|responde|responder)\s+(?:um\s+pouco\s+|bem\s+)?mais\s+rapido\b"
            r"|\b(?:aumenta|aumentar|sobe|subir|acelera|acelerar)\s+(?:a\s+)?velocidade\s+(?:da\s+(?:fala|voz)|de\s+fala)\b"
            r"|\b(?:acelera|acelerar)\s+(?:a\s+)?(?:fala|voz)\b",
            norm,
        ):
            return [CommandAction("adjust_speech_speed", {"delta": 0.15})]
        if re.search(
            r"\b(?:fala|falar|responde|responder)\s+(?:um\s+pouco\s+|bem\s+)?mais\s+(?:devagar|lento|lenta|calmo|calma)\b"
            r"|\b(?:diminui|diminuir|abaixa|abaixar|reduz|reduzir|desacelera|desacelerar)\s+(?:a\s+)?velocidade\s+(?:da\s+(?:fala|voz)|de\s+fala)\b"
            r"|\b(?:desacelera|desacelerar)\s+(?:a\s+)?(?:fala|voz)\b",
            norm,
        ):
            return [CommandAction("adjust_speech_speed", {"delta": -0.15})]
        return []

    @staticmethod
    def _parse_voice_switch_actions(norm: str) -> list[CommandAction]:
        if any(q in norm for q in ("como trocar", "como mudar", "quais vozes", "que vozes", "quantas vozes", "lista de vozes", "outras vozes")):
            return []
        has_switch_verb = bool(
            re.search(
                r"\b(troca|trocar|muda|mudar|altera|alterar|coloca|colocar|bota|botar|usa|usar|ativa|ativar|volta|voltar|escolhe|escolher|poe|por|quero|queria)\b",
                norm,
            )
        )
        if not has_switch_verb:
            return []
        voice_names = ("faber", "cadu", "jeff", "edresson", "antonio", "francisca", "duarte", "raquel")
        has_voice_word = bool(re.search(r"\b(voz|vozes)\b", norm))
        for vname in voice_names:
            if re.search(rf"\b{vname}\b", norm) and (has_voice_word or any(p in norm for p in ("para ", "pra ", "pro "))):
                return [CommandAction("set_voice", {"voice": vname})]
        if re.search(r"\bvoz\s+(?:feminina|de\s+mulher)\b", norm):
            return [CommandAction("set_voice", {"voice": "feminina"})]
        if re.search(r"\bvoz\s+(?:masculina|de\s+homem)\b", norm):
            return [CommandAction("set_voice", {"voice": "masculina"})]
        return []

    @staticmethod
    def _parse_ui_navigation_actions(norm: str) -> list[CommandAction]:
        has_overlay_word = bool(re.search(r"\b(overlay|overlays|overland|overlands|uber|ubers)\b", norm))
        has_nav_verb = bool(
            re.search(
                r"\b(abre|abrir|mostra|mostrar|exibe|exibir|vai|va|ir|volta|voltar|muda|mudar|troca|trocar|carrega|carregar|coloca|colocar|poe|por|quero ver|queria ver|ver|ve|acessa|acessar)\b",
                norm,
            )
        )
        if not has_nav_verb:
            return []

        has_app_marker = bool(
            re.search(
                r"\b(no programa|no app|no painel|na tela|tela de|tela do|tela da|aba de|aba do|aba da|aba |ir para|vai para|vai pro|muda para|muda pro|mudar para|volta para|volta pro|voltar para|voltar pro|troca para|muda a tela|queria ver|quero ver)\b",
                norm,
            )
        )

        # Tela de Overlays/OBS dentro do app (evita confundir com ligar/desligar overlay no Monitor 1)
        if any(
            p in norm
            for p in (
                "tela de overlay",
                "tela dos overlay",
                "aba de overlay",
                "aba overlay",
                "overlays no programa",
                "tela do obs",
                "aba do obs",
                "configurar obs",
                "abre o obs",
                "abrir obs",
            )
        ):
            return [CommandAction("navigate_ui", {"tab": "overlays"})]

        # Evita interceptar comandos de ligar/ocultar overlay no Monitor 1
        if has_overlay_word:
            return []

        # Telas exclusivas do app
        if any(p in norm for p in ("pit wall", "tela principal", "tela inicial", "painel principal", "radio do engenheiro")):
            return [CommandAction("navigate_ui", {"tab": "pitwall"})]
        if re.search(r"\binicio\b", norm) and has_app_marker:
            return [CommandAction("navigate_ui", {"tab": "pitwall"})]
        if any(p in norm for p in ("telemetria", "minhas corridas", "historico de corridas", "debriefing", "tela de curvas")):
            return [CommandAction("navigate_ui", {"tab": "telemetry"})]
        if any(p in norm for p in ("discord", "paddock", "comunidade")):
            return [CommandAction("navigate_ui", {"tab": "discord"})]
        if any(p in norm for p in ("configuracoes", "configuracao", "configs", "ajustes")):
            return [CommandAction("navigate_ui", {"tab": "settings"})]
        if any(p in norm for p in ("ajuda", "manual", "tutorial")) and not any(w in norm for w in ("como", "o que")):
            return [CommandAction("navigate_ui", {"tab": "help"})]
        if any(p in norm for p in ("creditos", "credito", "agradecimentos", "contribuidores")):
            return [CommandAction("navigate_ui", {"tab": "credits"})]
        if any(p in norm for p in ("all in one", "allinone", "painel superior", "tela superior", "dashboard superior")):
            return [CommandAction("navigate_ui", {"tab": "allinone"})]

        # Telas compartilhadas com overlays (exigem marcador de app/programa para preservar testes de overlay)
        if has_app_marker:
            if "mapa" in norm and not re.search(r"\bmapa\s+(?:de|do)\s+(?:motor|combustivel|mistura|potencia|torque|freio)\b", norm):
                if "pit wall" in norm:
                    return [CommandAction("navigate_ui", {"tab": "pitwall", "sub_view": "map"})]
                return [CommandAction("navigate_ui", {"tab": "grid"})]
            if any(w in norm for w in ("relative", "relativo")):
                return [CommandAction("navigate_ui", {"tab": "grid", "sub_view": "relative"})]
            if any(w in norm for w in ("grid", "standing", "standings", "classificacao")):
                return [CommandAction("navigate_ui", {"tab": "grid", "sub_view": "standings"})]

        return []

    @staticmethod
    def _parse_chat_action(norm: str, raw_text: str) -> CommandAction | None:
        m_chat = re.search(r"(?:macro|chat)\s*(?:numero\s*)?(\d{1,2})\b", norm)
        if m_chat:
            macro_id = int(m_chat.group(1))
            if 1 <= macro_id <= 15:
                return CommandAction("send_chat_macro", {"macro_index": macro_id})

        if not any(p in norm for p in ("avisa", "avisar", "manda no chat", "mandar no chat", "fala no chat", "falar no chat", "escreve no chat", "escrever no chat", "digita no chat", "envia no chat", "enviar no chat", "no chat", "chat")):
            return None

        if any(p in norm for p in ("entrando no box", "entrando nos boxes", "entrar no box", "entrar nos boxes")):
            return CommandAction("send_chat_macro", {"macro_index": 1})
        if any(p in norm for p in ("saindo do box", "saindo dos boxes", "sair do box")):
            return CommandAction("send_chat_macro", {"macro_index": 2})

        # Extracao de mensagem livre: "<verbo> <msg> no chat" ou "<verbo> no chat <msg>"
        cleaned_raw = _strip_wake_prefix(raw_text)
        cleaned_raw = re.sub(r"\b(?:xat|chete)\b", "chat", cleaned_raw, flags=re.IGNORECASE)
        extracted = ""
        m_before = re.search(
            r"\b(?:manda|mandar|mande|escreve|escrever|escreva|digita|digitar|digite|fala|falar|fale|envia|enviar|envie|avisa|avisar|avise|coloca|colocar|pede|pedir|peca|diga|diz)\s+(.+?)\s+(?:no|pro|para\s+o|ao)\s+chat\b",
            cleaned_raw,
            flags=re.IGNORECASE,
        )
        m_after = re.search(
            r"\b(?:manda|mandar|mande|escreve|escrever|escreva|digita|digitar|digite|fala|falar|fale|envia|enviar|envie|avisa|avisar|avise|coloca|colocar|pede|pedir|peca|diga|diz)\s+(?:no|pro|para\s+o|ao)\s+chat(?:\s*[:,-])?\s+(.+)$",
            cleaned_raw,
            flags=re.IGNORECASE,
        )
        if m_before:
            extracted = m_before.group(1)
        elif m_after:
            extracted = m_after.group(1)

        if extracted:
            if re.search(
                r"\b(?:em\s+(?:ingles|espanhol|alemao|frances|italiano)|traduz\w*|em\s+english)\b",
                norm,
            ):
                return None
            candidate = _sanitize_chat_text(extracted)
            cand_norm = _normalize(candidate)
            if cand_norm in _MACRO_TEXT_ALIASES:
                return CommandAction("send_chat_macro", {"macro_index": _MACRO_TEXT_ALIASES[cand_norm]})
            if len(cand_norm) >= 2:
                return CommandAction("send_chat_text", {"text": candidate})
            return None

        # Macros diretas oficiais do iRacing (#3 Pass Left, #4 Pass Right, #5 Sorry!, #6 Thanks!)
        if "esquerda" in norm or "pass left" in norm:
            return CommandAction("send_chat_macro", {"macro_index": 3})
        if "direita" in norm or "pass right" in norm:
            return CommandAction("send_chat_macro", {"macro_index": 4})
        if any(w in norm for w in ("desculp", "sorry", "sory", "foi mal", "perdao")):
            return CommandAction("send_chat_macro", {"macro_index": 5})
        if any(w in norm for w in ("obrigad", "thanks", "thank you", "valeu")):
            return CommandAction("send_chat_macro", {"macro_index": 6})
        return None

    @staticmethod
    def parse_local_actions(text: str) -> list[CommandAction]:
        """Extrai acoes oficiais de pit/chat/tela/volume de uma frase em portugues sem usar IA."""
        if CommandRouter.is_corrupted_or_noise(text):
            return []
        norm = _strip_inner_punct(_fix_stt_typos(_normalize(_strip_wake_prefix(text))))
        if CommandRouter._is_aborted_speech(norm):
            return []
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
                "qual o plano de box",
                "plano de box",
                "qual a configuracao do box",
                "configuracao do box",
                "configuracao do pit",
            )
        ):
            return []

        revert_acts = CommandRouter._parse_revert_action(norm)
        if revert_acts:
            return revert_acts

        has_followup_service = bool(
            re.search(
                r"\b(?:apenas|somente|so|deixa|mantem|manter)\b",
                norm,
            )
            and re.search(
                r"\b(?:reparo\s+rapido|fast\s+repair|para-?brisa|parabrisa|vidro|pneus?|litros?|combustivel|gasolina|abastec\w*)\b",
                norm,
            )
        )
        if "overlay" not in norm and not has_followup_service and any(
            p in norm
            for p in (
                "limpa tudo",
                "limpar tudo",
                "desativa tudo",
                "desativar tudo",
                "desmarca tudo",
                "desmarcar tudo",
                "desmarque tudo",
                "desmarquei tudo",
                "nao fazer nada",
                "nao faca nada",
                "sem fazer nada",
                "nao faz nada",
                "sem nenhum servico",
                "sem servicos no box",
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

        if any(
            p in norm
            for p in (
                "sem combustivel",
                "nao abastece",
                "nao abastecer",
                "nao quero abastecer",
                "nao vou abastecer",
                "nao precisa abastecer",
                "nao quero combustivel",
                "sem abastecer",
                "sem reabastecer",
                "limpa combustivel",
                "limpar combustivel",
                "tira combustivel",
            )
        ) or re.search(
            r"\b(?:desativa|desativar|desmarca|desmarcar|tira|tirar|limpa|limpar|cancela|cancelar|nao)\s+(?:o\s+)?(?:abastecimento|reabastecimento|combustivel|gasolina|fuel)\b",
            norm,
        ):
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

        if (
            is_exclusive_service
            and not any(a.name in ("clear_fuel", "set_fuel_auto", "set_fuel") for a in actions)
            and re.search(r"\b(abastec\w*|reabastec\w*|combustivel|gasolina|fuel)\b", norm)
        ):
            actions.append(CommandAction("set_fuel_only"))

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
                "para seco",
                "pra seco",
                "para pista seca",
                "pra pista seca",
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
                "composto molhado",
                "composto de molhado",
                "pneu molhado",
                "pneus molhados",
                "para molhado",
                "pra molhado",
                "pista molhada",
                "para molhada",
                "pra molhada",
            )
        ):
            compound_selected = "wet"

        has_front_kw = any(w in norm for w in ("dianteiro", "dianteira", "frente"))
        has_rear_kw = any(w in norm for w in ("traseiro", "traseira", "atras", "tras"))
        has_left_kw = "esquerd" in norm
        has_right_kw = "direit" in norm
        has_tire_word = bool(re.search(r"\b(?:pneu|pneus)\b", norm))

        if compound_selected is not None:
            actions.append(CommandAction("set_tire_compound", {"compound": compound_selected}))
            actions.append(CommandAction("change_tires", {"lf": True, "rf": True, "lr": True, "rr": True}))
        elif re.search(r"\b(?:sem|nao\s+(?:quero\s+|vou\s+|precisa\s+|vai\s+)?troc\w*|nao\s+(?:quero\s+|vou\s+|precisa\s+|vai\s+)?mud\w*|limp\w*|tir\w*|desmar(?:c|qu)\w*)\s+(?:os\s+|o\s+|nenhum\s+)?pneus?\b", norm):
            actions.append(CommandAction("clear_tires"))
        elif has_tire_word and (has_front_kw or has_rear_kw) and (has_left_kw or has_right_kw) and wants_pit_tire_intent:
            actions.append(
                CommandAction(
                    "change_tires",
                    {
                        "lf": bool(has_front_kw and has_left_kw),
                        "rf": bool(has_front_kw and has_right_kw),
                        "lr": bool(has_rear_kw and has_left_kw),
                        "rr": bool(has_rear_kw and has_right_kw),
                    },
                )
            )
        elif any(p in norm for p in ("quatro pneus", "4 pneus", "todos os pneus", "troca pneu", "trocar pneu", "pneus novos")):
            if has_front_kw and not has_rear_kw:
                actions.append(CommandAction("change_tires", {"lf": True, "rf": True, "lr": False, "rr": False}))
            elif has_rear_kw and not has_front_kw:
                actions.append(CommandAction("change_tires", {"lf": False, "rf": False, "lr": True, "rr": True}))
            elif has_left_kw and not has_right_kw:
                actions.append(CommandAction("change_tires", {"lf": True, "rf": False, "lr": True, "rr": False}))
            elif has_right_kw and not has_left_kw:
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

        chat_act = CommandRouter._parse_chat_action(norm, text)
        if chat_act is not None:
            actions.append(chat_act)

        has_pit_service_action = any(
            a.name
            not in (
                "send_chat_macro",
                "send_chat_text",
                "set_overlay",
                "set_overlays_locked",
                "navigate_ui",
                "set_volume",
                "adjust_volume",
                "set_speech_speed",
                "adjust_speech_speed",
                "set_voice",
            )
            for a in actions
        )
        if is_exclusive_service and has_pit_service_action and all(a.name != "clear_all" for a in actions):
            actions = [a for a in actions if a.name != "clear_tires"]
            actions.insert(0, CommandAction("clear_all"))

        # Volume, velocidade da fala e troca de voz da IA
        vol_actions = CommandRouter._parse_volume_actions(norm)
        actions.extend(vol_actions)
        speed_actions = CommandRouter._parse_speech_speed_actions(norm)
        actions.extend(speed_actions)
        voice_actions = CommandRouter._parse_voice_switch_actions(norm)
        actions.extend(voice_actions)

        # Navegacao de telas no programa Apex AI vs controle de overlays no Monitor 1
        has_overlay_word = bool(re.search(r"\b(overlay|overlays|overland|overlands|uber|ubers)\b", norm))
        nav_actions = CommandRouter._parse_ui_navigation_actions(norm)
        if nav_actions:
            actions.extend(nav_actions)
        elif not voice_actions and (not has_pit_service_action or has_overlay_word):
            overlay_actions = CommandRouter._parse_overlay_actions(norm)
            actions.extend(overlay_actions)

        return actions

    @staticmethod
    def _parse_overlay_actions(norm: str) -> list[CommandAction]:
        # Tolerancia a erros comuns do STT pt-BR para "overlay(s)" ("overland", "uber(s)")
        has_overlay_word = bool(
            re.search(r"\b(overlay|overlays|overland|overlands|uber|ubers)\b", norm)
        )
        if any(w in norm for w in ("destrava", "destravar", "libera", "liberar")) and has_overlay_word:
            return [CommandAction("set_overlays_locked", {"locked": False})]
        if any(w in norm for w in ("trava", "travar", "fixa", "fixar", "bloqueia", "bloquear")) and has_overlay_word:
            return [CommandAction("set_overlays_locked", {"locked": True})]

        want_hide = bool(
            re.search(
                r"\b(oculta|ocultar|oculto|ocultou|ocultaram|esconde|esconder|desativa|desativar|desativou|desativaram|desliga|desligar|fecha|fechar|tira|tirar|remove|remover|some|sumir|desabilita|desabilitar)\b",
                norm,
            )
        )
        want_show = bool(
            re.search(
                r"\b(ativa|ativar|ativou|ativaram|ativando|liga|ligar|ligou|ligaram|mostra|mostrar|mostrou|mostrando|exibe|exibir|abre|abrir|coloca|colocar|habilita|habilitar|volta|voltar)\b",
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
        has_gap_rivals = any(
            w in norm
            for w in ("frente e tras", "frente tras", "delta frente", "gap rivais", "rivais frente", "carros frente", "delta rivais")
        )
        if has_gap_rivals:
            targets.append("gap_rivals")
        if not has_gap_rivals and (
            any(w in norm for w in ("barra de delta", "delta bar"))
            or (has_overlay_word and "delta" in norm)
            or bool(re.search(r"\b(?:o\s+)?delta\b", norm))
        ):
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
        if (
            re.search(r"\b(orbe|bolinha)\s+(?:do|da)\s+(?:apex|ia|engenheiro)\b", norm)
            or re.search(r"\b(?:overlay|overlays|overland|overlands|uber|ubers)\s+(?:do|da)\s+(?:apex|ia|engenheiro)\b", norm)
            or bool(re.search(r"\bapex\s+ai\b", norm))
            or (has_overlay_word and "ao vivo" in norm)
        ):
            targets.append("apex_ai")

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
                    "delta",
                    "frente e tras",
                    "frente tras",
                    "delta frente",
                    "gap rivais",
                    "rivais frente",
                    "carros frente",
                    "delta rivais",
                    "mini combustivel",
                    "mini fuel",
                    "mapa",
                    "track map",
                    "tela",
                    "orbe",
                    "bolinha",
                    "apex ai",
                    "ao vivo",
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
                            "lf": _as_bool(params.get("lf"), False),
                            "rf": _as_bool(params.get("rf"), False),
                            "lr": _as_bool(params.get("lr"), False),
                            "rr": _as_bool(params.get("rr"), False),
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
            elif name == "send_chat_text":
                raw_txt = str(params.get("text") or "")
                clean_txt = "".join(ch if ch.isprintable() and ch not in "\r\n\t" else " " for ch in raw_txt)
                clean_txt = " ".join(clean_txt.split())[:80].strip()
                if clean_txt:
                    validated.append(CommandAction("send_chat_text", {"text": clean_txt}))
            elif name == "navigate_ui":
                tab = str(params.get("tab") or "").strip().lower()
                sub = str(params.get("sub_view") or "").strip().lower() or None
                if tab in VALID_UI_TABS:
                    if sub not in VALID_UI_SUBVIEWS:
                        sub = None
                    validated.append(CommandAction("navigate_ui", {"tab": tab, "sub_view": sub}))
            elif name == "set_volume":
                try:
                    pct = int(round(float(params.get("percent", 100))))
                except (TypeError, ValueError):
                    continue
                if pct == -1 or (0 <= pct <= 100):
                    validated.append(CommandAction("set_volume", {"percent": pct}))
            elif name == "adjust_volume":
                try:
                    delta = int(round(float(params.get("delta", 0))))
                except (TypeError, ValueError):
                    continue
                clamped_d = max(-100, min(100, delta))
                if clamped_d != 0:
                    validated.append(CommandAction("adjust_volume", {"delta": clamped_d}))
            elif name == "set_speech_speed":
                try:
                    spd = float(params.get("speed", 1.18))
                except (TypeError, ValueError):
                    continue
                validated.append(CommandAction("set_speech_speed", {"speed": round(max(0.75, min(1.65, spd)), 2)}))
            elif name == "adjust_speech_speed":
                try:
                    delta = float(params.get("delta", 0.0))
                except (TypeError, ValueError):
                    continue
                clamped_s = round(max(-0.5, min(0.5, delta)), 2)
                if clamped_s != 0.0:
                    validated.append(CommandAction("adjust_speech_speed", {"delta": clamped_s}))
            elif name == "set_voice":
                v_name = " ".join(str(params.get("voice") or "").split())[:40].strip()
                if v_name:
                    validated.append(CommandAction("set_voice", {"voice": v_name}))
            elif name == "set_overlay":
                target = str(params.get("target") or "").strip().lower()
                if target in VALID_OVERLAY_IDS or target == "all":
                    validated.append(CommandAction("set_overlay", {"target": target, "enabled": _as_bool(params.get("enabled", True), True)}))
            elif name == "set_overlays_locked":
                validated.append(CommandAction("set_overlays_locked", {"locked": _as_bool(params.get("locked", True), True)}))
            else:
                validated.append(CommandAction(name))
        return validated

    @staticmethod
    def execute_actions(
        actions: list[CommandAction],
        state: RaceState,
        pit: PitController | None,
        overlay_handler: Callable[[dict[str, Any]], None] | None = None,
        ui_nav_handler: Callable[[str, str | None], None] | None = None,
        volume_handler: Callable[[str, int], int] | None = None,
        speech_speed_handler: Callable[[str, float], str] | None = None,
        voice_switch_handler: Callable[[str], tuple[bool, str]] | None = None,
        out_errors: list[str] | None = None,
        revert_handler: Callable[[], tuple[bool, str]] | None = None,
        action_batch_recorder: Callable[[list[CommandAction], RaceState], Callable[[list[str]], None] | None] | None = None,
    ) -> list[str]:
        """Executa apenas acoes ja validadas no PitController, OverlayManager, UI ou Audio."""
        executed: list[str] = []
        reversible_succeeded: list[str] = []
        reversible_actions = [a for a in actions if a.name in REVERSIBLE_ACTION_DOMAINS]
        commit_snapshot = (
            action_batch_recorder(reversible_actions, state)
            if (reversible_actions and action_batch_recorder is not None)
            else None
        )
        prev_fuel_l = float(state.pit.pit_sv_fuel_l) if (state.pit.pit_sv_flags & 0x10) else 0.0
        prev_announce = pit._announce_confirmations if pit is not None else False
        if pit is not None:
            pit._announce_confirmations = False
        try:
            for act in actions:
                if act.name == "revert_last_action":
                    if revert_handler is None:
                        ok, msg = False, "Não há ajustes recentes para reverter."
                    else:
                        ok, msg = revert_handler()
                    executed.append(msg)
                    if not ok and out_errors is not None:
                        out_errors.append(msg)
                    continue
                if act.name == "navigate_ui":
                    if ui_nav_handler is None:
                        continue
                    tab = str(act.params.get("tab") or "")
                    sub = act.params.get("sub_view")
                    if tab in VALID_UI_TABS:
                        ui_nav_handler(tab, str(sub) if sub else None)
                        lbl = UI_TAB_LABELS.get(tab, tab)
                        desc = f"tela {lbl} aberta no programa"
                        executed.append(desc)
                        reversible_succeeded.append(desc)
                    continue
                if act.name == "set_volume":
                    if volume_handler is None:
                        continue
                    pct = int(act.params.get("percent", 100))
                    new_pct = volume_handler("set", pct)
                    desc = "áudio silenciado" if new_pct == 0 else f"volume ajustado para {new_pct}%"
                    executed.append(desc)
                    reversible_succeeded.append(desc)
                    continue
                if act.name == "adjust_volume":
                    if volume_handler is None:
                        continue
                    delta = int(act.params.get("delta", 0))
                    new_pct = volume_handler("adjust", delta)
                    desc = "áudio silenciado" if new_pct == 0 else f"volume ajustado para {new_pct}%"
                    executed.append(desc)
                    reversible_succeeded.append(desc)
                    continue
                if act.name == "set_speech_speed":
                    if speech_speed_handler is None:
                        continue
                    spd = float(act.params.get("speed", 1.18))
                    desc = speech_speed_handler("set", spd)
                    executed.append(desc)
                    reversible_succeeded.append(desc)
                    continue
                if act.name == "adjust_speech_speed":
                    if speech_speed_handler is None:
                        continue
                    delta = float(act.params.get("delta", 0.0))
                    desc = speech_speed_handler("adjust", delta)
                    executed.append(desc)
                    reversible_succeeded.append(desc)
                    continue
                if act.name == "set_voice":
                    if voice_switch_handler is None:
                        continue
                    req_voice = str(act.params.get("voice") or "").strip()
                    if req_voice:
                        ok, msg = voice_switch_handler(req_voice)
                        executed.append(msg)
                        if ok:
                            reversible_succeeded.append(msg)
                        elif out_errors is not None:
                            out_errors.append(msg)
                    continue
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
                    desc = f"{lbl} {verb}"
                    executed.append(desc)
                    reversible_succeeded.append(desc)
                    continue
                if act.name == "set_overlays_locked":
                    if overlay_handler is None:
                        continue
                    locked = bool(act.params.get("locked", True))
                    overlay_handler({"locked": locked})
                    desc = "overlays travados" if locked else "overlays destravados para arrastar"
                    executed.append(desc)
                    reversible_succeeded.append(desc)
                    continue
                if pit is None:
                    continue
                if act.name == "clear_all":
                    pit.clear_all()
                    desc = "serviços de box limpos"
                    executed.append(desc)
                    reversible_succeeded.append(desc)
                elif act.name == "clear_fuel":
                    pit.clear_fuel()
                    desc = "abastecimento desmarcado"
                    executed.append(desc)
                    reversible_succeeded.append(desc)
                elif act.name == "set_fuel":
                    liters = float(act.params["liters"])
                    max_cap = min(150.0, float(state.fuel.max_capacity_l)) if state.fuel.max_capacity_l else 150.0
                    if liters > max_cap:
                        liters = max_cap
                        pit.set_fuel(liters)
                        desc = f"{int(round(liters))} litros (limitado à capacidade máxima do tanque)"
                        executed.append(desc)
                        reversible_succeeded.append(desc)
                    elif liters < 0.0:
                        executed.append("valor de combustível inválido ignorado")
                    else:
                        pit.set_fuel(liters)
                        desc = f"{int(round(liters))} litros de combustível"
                        executed.append(desc)
                        reversible_succeeded.append(desc)
                elif act.name == "set_fuel_auto":
                    liters = pit.set_fuel_to_finish(state)
                    if liters is not None:
                        if liters <= 0.0:
                            desc = "tanque já suficiente até o fim — abastecimento desmarcado"
                        else:
                            desc = f"{liters:.0f} litros calculados até o fim"
                        executed.append(desc)
                        reversible_succeeded.append(desc)
                    else:
                        executed.append("combustível ainda sem média para cálculo automático")
                elif act.name == "set_fuel_only":
                    liters = pit.set_fuel_to_finish(state)
                    if liters is not None:
                        if liters <= 0.0:
                            desc = "tanque já suficiente até o fim — abastecimento desmarcado"
                        else:
                            desc = f"{liters:.0f} litros calculados até o fim"
                        executed.append(desc)
                        reversible_succeeded.append(desc)
                    elif prev_fuel_l > 0.5:
                        pit.set_fuel(prev_fuel_l)
                        desc = f"{prev_fuel_l:.0f} litros mantidos"
                        executed.append(desc)
                        reversible_succeeded.append(desc)
                    elif state.fuel.max_capacity_l and state.fuel.max_capacity_l > state.fuel.level_l + 0.5:
                        fill_l = min(150.0, max(1.0, state.fuel.max_capacity_l - state.fuel.level_l))
                        pit.set_fuel(fill_l)
                        desc = f"{fill_l:.0f} litros para completar o tanque"
                        executed.append(desc)
                        reversible_succeeded.append(desc)
                    else:
                        executed.append("combustível sem média — informe a quantidade de litros")
                elif act.name == "set_tire_compound":
                    comp = str(act.params.get("compound", "dry")).lower()
                    pit.set_tire_compound(comp)
                    comp_lbl = "pneu de pista seca (Dry)" if comp == "dry" else ("pneu de chuva (Wet)" if comp == "wet" else f"composto {comp}")
                    desc = f"composto selecionado: {comp_lbl}"
                    executed.append(desc)
                    reversible_succeeded.append(desc)
                elif act.name == "clear_tires":
                    pit.clear_tires()
                    desc = "troca de pneus desmarcada"
                    executed.append(desc)
                    reversible_succeeded.append(desc)
                elif act.name == "change_tires":
                    lf = bool(act.params.get("lf"))
                    rf = bool(act.params.get("rf"))
                    lr = bool(act.params.get("lr"))
                    rr = bool(act.params.get("rr"))
                    pit.change_tires(lf=lf, rf=rf, lr=lr, rr=rr)
                    if lf and rf and lr and rr:
                        desc = "troca dos quatro pneus"
                    elif lf and rf and not lr and not rr:
                        desc = "troca dos pneus dianteiros"
                    elif lr and rr and not lf and not rf:
                        desc = "troca dos pneus traseiros"
                    elif lf and lr and not rf and not rr:
                        desc = "troca dos pneus esquerdos"
                    elif rf and rr and not lf and not lr:
                        desc = "troca dos pneus direitos"
                    else:
                        wheels = [w for w, on in (("LF", lf), ("RF", rf), ("LR", lr), ("RR", rr)) if on]
                        desc = f"troca de pneus {', '.join(wheels)}" if wheels else "pneus desmarcados"
                    executed.append(desc)
                    reversible_succeeded.append(desc)
                elif act.name == "tearoff_windshield":
                    pit.tearoff_windshield()
                    desc = "limpeza de para-brisa"
                    executed.append(desc)
                    reversible_succeeded.append(desc)
                elif act.name == "fast_repair":
                    pit.fast_repair()
                    desc = "reparo rápido ativado"
                    executed.append(desc)
                    reversible_succeeded.append(desc)
                elif act.name == "send_chat_macro":
                    idx = int(act.params["macro_index"])
                    rec = pit.send_chat_macro(idx)
                    if rec is None:
                        executed.append("chat em cooldown, aguarde alguns segundos")
                    else:
                        executed.append(f"macro de chat {idx} enviada")
                elif act.name == "send_chat_text":
                    txt = str(act.params.get("text") or "").strip()
                    if txt:
                        rec = pit.send_chat_text(txt)
                        if rec is None:
                            executed.append("chat em cooldown, aguarde alguns segundos")
                        elif pit._get_live_sdk() is not None and not rec.sent_to_sim:
                            executed.append(
                                f'mensagem "{rec.action}" bloqueada (clique na janela do iRacing para enviar chat livre)'
                            )
                        else:
                            executed.append(f'mensagem "{rec.action}" enviada no chat')
            if commit_snapshot is not None and reversible_succeeded:
                commit_snapshot(reversible_succeeded)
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
        ui_nav_handler: Callable[[str, str | None], None] | None = None,
        volume_handler: Callable[[str, int], int] | None = None,
        speech_speed_handler: Callable[[str, float], str] | None = None,
        voice_switch_handler: Callable[[str], tuple[bool, str]] | None = None,
        revert_handler: Callable[[], tuple[bool, str]] | None = None,
        action_batch_recorder: Callable[[list[CommandAction], RaceState], Callable[[list[str]], None] | None] | None = None,
    ) -> RoutedExecution:
        """Tenta resolver comandos diretos de pit/chat/overlays/tela/voz localmente em < 2 ms."""
        if self.is_corrupted_or_noise(text):
            return RoutedExecution(
                handled=True,
                reply="Não entendi o comando pelo rádio. Pode repetir?",
                executed_descriptions=[],
            )
        clean_norm = _strip_inner_punct(_fix_stt_typos(_normalize(_strip_wake_prefix(text))))
        if self._is_aborted_speech(clean_norm):
            return RoutedExecution(
                handled=True,
                reply="Beleza, ignorado.",
                executed_descriptions=[],
            )
        actions = self.parse_local_actions(text)
        if not actions:
            norm_box = _fix_stt_typos(_normalize(_strip_wake_prefix(text)))
            if any(
                p in norm_box
                for p in (
                    "quero entrar no box",
                    "vou entrar no box",
                    "vou pro box",
                    "quero ir pro box",
                    "box nessa volta",
                    "box nesta volta",
                    "pit nessa volta",
                    "pit nesta volta",
                    "entrando no box",
                    "entrando nos boxes",
                )
            ):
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
                svc_txt = ", ".join(parts) if parts else "sem serviços marcados"
                return RoutedExecution(
                    handled=True,
                    reply=f"Entendido, box confirmado. Programado no pit: {svc_txt}.",
                    executed_descriptions=[],
                )
            if (
                re.search(r"\b(?:overlay|overlays|overland|overlands|uber|ubers)\s+(?:de|do|da)\s+\w+", norm_box)
                and not self._parse_overlay_actions(norm_box)
                and not self._parse_ui_navigation_actions(norm_box)
            ):
                return RoutedExecution(
                    handled=True,
                    reply="Não encontrei esse overlay. Os disponíveis são grid, relative, radar, inputs, spotter, pit lane, barra de delta, combustível, mapa e Apex AI.",
                    executed_descriptions=[],
                )
            return RoutedExecution(handled=False, reply="")

        exec_errors: list[str] = []
        executed = self.execute_actions(
            actions,
            state,
            pit,
            overlay_handler=overlay_handler,
            ui_nav_handler=ui_nav_handler,
            volume_handler=volume_handler,
            speech_speed_handler=speech_speed_handler,
            voice_switch_handler=voice_switch_handler,
            out_errors=exec_errors,
            revert_handler=revert_handler,
            action_batch_recorder=action_batch_recorder,
        )
        if not executed:
            return RoutedExecution(handled=False, reply="")

        if len(executed) == 1 and exec_errors:
            return RoutedExecution(handled=True, reply=exec_errors[0], executed_descriptions=executed)
        if len(actions) == 1 and actions[0].name == "revert_last_action":
            reply = executed[0]
        elif executed and executed[0] == "serviços de box limpos" and len(executed) > 1:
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

    @staticmethod
    def _count_factual_domains(norm: str) -> int:
        domains = 0
        if any(
            p in norm
            for p in (
                "o que vamos fazer",
                "o que iamos fazer",
                "o que esta programado",
                "o que ta programado",
                "o que esta marcado",
                "o que ta marcado",
                "o que tem marcado",
                "o que tem programado",
                "o que ta no box",
                "o que esta no box",
                "o que tem no box",
                "o que temos no box",
                "o que ta no pit",
                "o que esta no pit",
                "o que tem no pit",
                "o que temos no pit",
                "temos no box",
                "qual a programacao",
                "quais servicos",
                "o que vou fazer no box",
                "qual o plano de box",
                "plano de box",
                "qual a configuracao do box",
                "configuracao do box",
                "configuracao do pit",
            )
        ):
            domains += 1
        if any(p in norm for p in ("qual o sof", "qual sof", "sof da sala", "sof do split", "quanto irating", "ganho de ir", "pontos de ir", "o que significa sof", "o que significa soft", "o que e sof")):
            domains += 1
        if any(
            p in norm
            for p in (
                "quantas pessoas tem na corrida",
                "quantas pessoas estao na corrida",
                "quantas pessoas estao na sala",
                "quantas pessoas estao correndo",
                "quantas pessoas na corrida",
                "quantas pessoas na sala",
                "quantos carros tem",
                "quantos carros na sala",
                "quantos carros na pista",
                "quantos carros no grid",
                "estamos esperando quantos carros",
                "quantos pilotos",
            )
        ):
            domains += 1
        if any(
            p in norm
            for p in (
                "quanto combustivel",
                "quanto de combustivel",
                "quantos litros",
                "como ta o combustivel",
                "como esta o combustivel",
                "qual a autonomia",
                "autonomia de combustivel",
                "quanto tenho no tanque",
                "combustivel restante",
                "gasolina restante",
                "quanto de gasolina",
            )
        ) or re.search(r"\bquantas voltas\s+(?:de\s+)?combustivel\b", norm):
            domains += 1
        if any(
            p in norm
            for p in (
                "qual minha posicao",
                "qual a minha posicao",
                "qual e a posicao",
                "em que posicao estou",
                "em que posicao eu to",
                "que posicao eu to",
                "quantas voltas faltam",
                "quanto tempo falta",
                "em que volta estamos",
                "qual volta estamos",
                "em que volta estou",
            )
        ):
            domains += 1
        if any(
            p in norm
            for p in (
                "qual o gap",
                "qual gap",
                "distancia pro carro da frente",
                "distancia para o carro da frente",
                "distancia pro carro de tras",
                "distancia para o carro de tras",
                "quanto ta o carro da frente",
                "quanto esta o carro da frente",
                "quanto ta o carro de tras",
                "quanto esta o carro de tras",
                "gap pra frente",
                "gap para frente",
                "gap pra tras",
                "gap para tras",
            )
        ):
            domains += 1
        if any(
            p in norm
            for p in (
                "como ta o clima",
                "como esta o clima",
                "qual a temperatura da pista",
                "temperatura da pista",
                "chance de chuva",
                "vai chover",
                "ta chovendo",
                "esta chovendo",
                "pista molhada ou seca",
                "pista seca ou molhada",
                "previsao do tempo",
            )
        ):
            domains += 1
        if any(
            p in norm
            for p in (
                "condicao do carro",
                "condicoes do carro",
                "estado do carro",
                "situacao do carro",
                "como ta o carro",
                "como esta o carro",
                "carro ta inteiro",
                "carro esta inteiro",
                "carro tem dano",
                "como esta a mecanica",
                "quantos incidentes",
                "limite de incidentes",
                "tenho dano",
                "tem dano",
                "algum dano",
                "qual dano no carro",
                "qual o dano no carro",
                "tem dano no carro",
                "tenho fast repair",
                "quantos fast repair",
                "tenho reparo rapido",
            )
        ):
            domains += 1
        if any(p in norm for p in ("pressao dos pneus", "pressao fria", "qual composto", "qual pneu estou", "que pneu estou", "desgaste dos pneus", "como ta os pneus", "como estao os pneus", "condicao dos pneus", "balanco de freio", "brake bias", "qual meu brake bias", "qual o balanco")):
            domains += 1
        if any(p in norm for p in ("quais vozes", "que vozes", "outras vozes", "quantas vozes", "lista de vozes", "trocar a voz", "trocar de voz", "mudar a voz")):
            domains += 1
        return domains

    @staticmethod
    def try_handle_factual_query(text: str, state: RaceState) -> RoutedExecution:
        """Responde perguntas factuais diretas em < 2 ms (0 tokens, 0% alucinacao).

        Retorna handled=False para qualquer pergunta estrategica, aberta, composta,
        de curva, historico ou opiniao — garantindo que essas continuem indo ao Gemini.
        """
        norm = _strip_inner_punct(_fix_stt_typos(_normalize(_strip_wake_prefix(text))))
        if not norm:
            return RoutedExecution(handled=False, reply="")

        # Bloqueio estrito anti-falso-positivo para perguntas abertas / estrategicas
        if any(marker in norm for marker in _FACTUAL_BLOCK_MARKERS) or re.search(r"\bdicas?\b", norm):
            return RoutedExecution(handled=False, reply="")

        # Perguntas factuais misturadas com pedido de acao (ex: "esta chovendo, prepara pneu de chuva") vao para a IA
        if _FACTUAL_ACTION_INTENT_RE.search(norm) and not any(vp in norm for vp in _VOICE_INFO_PHRASES):
            return RoutedExecution(handled=False, reply="")

        # Perguntas compostas com 2+ dominios ("quantas pessoas e qual o SOF?") vao para a IA
        if " e " in norm and CommandRouter._count_factual_domains(norm) >= 2:
            return RoutedExecution(handled=False, reply="")

        if any(
            p in norm
            for p in (
                "o que vamos fazer",
                "o que iamos fazer",
                "o que esta programado",
                "o que ta programado",
                "o que esta marcado",
                "o que ta marcado",
                "o que tem marcado",
                "o que tem programado",
                "o que ta no box",
                "o que esta no box",
                "o que tem no box",
                "o que temos no box",
                "o que ta no pit",
                "o que esta no pit",
                "o que tem no pit",
                "o que temos no pit",
                "temos no box",
                "qual a programacao",
                "quais servicos",
                "o que vou fazer no box",
                "qual o plano de box",
                "plano de box",
                "qual a configuracao do box",
                "configuracao do box",
                "configuracao do pit",
            )
        ):
            plan = decode_pit_service_plan(
                state.pit.pit_sv_flags,
                state.pit.pit_sv_fuel_l,
                state.pit.pit_sv_tire_compound,
            )
            if not plan["has_any_service"]:
                return RoutedExecution(
                    handled=True,
                    reply="Não há nenhum serviço programado no box agora — tudo está desmarcado.",
                )
            items: list[str] = []
            if plan["fuel_enabled"]:
                items.append(f"abastecer {plan['fuel_liters']:.0f} litros")
            if plan["tires"]:
                t_txt = f"trocar {plan['tires_summary']}"
                if plan.get("tire_compound"):
                    t_txt += f" ({plan['tire_compound']})"
                items.append(t_txt)
            if plan["windshield_tearoff"]:
                items.append("limpar o para-brisa")
            if plan["fast_repair"]:
                items.append("reparo rápido")
            return RoutedExecution(handled=True, reply="Programado para o box: " + ", ".join(items) + ".")

        if any(
            p in norm
            for p in (
                "quais vozes",
                "que vozes",
                "outras vozes",
                "quantas vozes",
                "lista de vozes",
                "trocar a voz",
                "trocar de voz",
                "mudar a voz",
            )
        ):
            from src.audio.tts_client import VOICE_CATALOG

            off_names = [str(v["label"]).split("(")[0].strip() for v in VOICE_CATALOG if v.get("mode") == "offline"]
            on_names = [str(v["label"]).split("(")[0].strip() for v in VOICE_CATALOG if v.get("mode") == "online"]
            total = len(VOICE_CATALOG)

            def _join_pt(items: list[str]) -> str:
                if len(items) <= 1:
                    return "".join(items)
                return ", ".join(items[:-1]) + " e " + items[-1]

            return RoutedExecution(
                handled=True,
                reply=(
                    f"Temos {total} vozes disponíveis: {len(off_names)} offline ({_join_pt(off_names)}) "
                    f"e {len(on_names)} online ({_join_pt(on_names)}). "
                    "Você pode trocar pelo seletor na barra inferior ou em Configurações."
                ),
            )

        if any(
            p in norm
            for p in (
                "quantas pessoas tem na corrida",
                "quantas pessoas estao na corrida",
                "quantas pessoas estao na sala",
                "quantas pessoas estao correndo",
                "quantas pessoas na corrida",
                "quantas pessoas na sala",
                "quantos carros tem",
                "quantos carros na sala",
                "quantos carros na pista",
                "quantos carros no grid",
                "estamos esperando quantos carros",
                "quantos pilotos",
            )
        ):
            if state.total_cars > 0:
                sof_txt = f", com SOF estimado em {state.sof}." if state.sof >= 100 else "."
                return RoutedExecution(handled=True, reply=f"São {state.total_cars} carros na sessão{sof_txt}")
            return RoutedExecution(handled=True, reply="Quantidade de carros na sessão ainda não disponível.")

        if any(
            p in norm
            for p in (
                "condicao do carro",
                "condicoes do carro",
                "estado do carro",
                "situacao do carro",
                "como ta o carro",
                "como esta o carro",
                "carro ta inteiro",
                "carro esta inteiro",
                "carro tem dano",
                "como esta a mecanica",
            )
        ):
            parts: list[str] = []
            rep_req = state.diagnostics.pit_repair_left_sec
            rep_opt = state.diagnostics.pit_opt_repair_left_sec
            if rep_req > 0:
                parts.append(f"Reparo obrigatório de {rep_req:.0f} segundos.")
            elif "repair" in state.active_flags:
                parts.append("Bandeira de reparo obrigatório ativa!")
            elif rep_opt > 0:
                parts.append(f"Reparo opcional de {rep_opt:.0f} segundos.")
            else:
                parts.append("Carro sem danos e sem reparos pendentes.")
            if state.diagnostics.engine_warning_labels:
                parts.append("Alertas de motor: " + ", ".join(state.diagnostics.engine_warning_labels) + ".")
            temps: list[str] = []
            if state.diagnostics.water_temp_c is not None:
                temps.append(f"água {state.diagnostics.water_temp_c:.0f} graus")
            if state.diagnostics.oil_temp_c is not None:
                temps.append(f"óleo {state.diagnostics.oil_temp_c:.0f} graus")
            if temps:
                parts.append("Temperaturas: " + " e ".join(temps) + ".")
            lim = f"/{state.incidents.incident_limit}" if state.incidents.incident_limit else ""
            if state.fuel.laps_remaining is not None:
                fuel_txt = f"{state.fuel.level_l:.1f} litros ({state.fuel.laps_remaining:.1f} voltas)"
            else:
                fuel_txt = f"{state.fuel.level_l:.1f} litros"
            parts.append(f"Incidentes: {state.incidents.my_incident_count}{lim}. Combustível: {fuel_txt}.")
            return RoutedExecution(handled=True, reply=" ".join(parts))

        if any(p in norm for p in ("o que significa sof", "o que significa soft", "o que e sof")):
            sof_extra = f" Nesta corrida o SOF está em {state.sof}." if state.sof >= 100 else ""
            return RoutedExecution(
                handled=True,
                reply=f"SOF é a força média de iRating da sala — quanto maior o SOF, mais pontos a corrida vale.{sof_extra}",
            )
        if any(
            p in norm
            for p in ("qual o sof", "qual sof", "sof da sala", "sof do split", "quanto irating", "ganho de ir", "pontos de ir")
        ) or re.search(r"\b(estou|to)\s+(?:ganhando|perdendo)\s+(?:quanto\s+)?(?:de\s+)?i-?rating\b", norm):
            parts: list[str] = []
            if state.sof >= 100:
                parts.append(f"SOF em {state.sof}")
            if state.player_irating_delta is not None:
                sign = "ganhando" if state.player_irating_delta >= 0 else "perdendo"
                parts.append(f"em P{state.player_position} você está {sign} cerca de {abs(state.player_irating_delta)} pontos de iRating")
            elif state.player_irating:
                parts.append(f"seu iRating atual é {state.player_irating}")
            if parts:
                return RoutedExecution(handled=True, reply=". ".join(parts) + ".")
            return RoutedExecution(handled=True, reply="Dados de iRating ainda não disponíveis nesta sessão.")

        if any(
            p in norm
            for p in (
                "o combustivel da ate o fim",
                "combustivel da ate o fim",
                "combustivel vai dar",
                "vai dar combustivel",
                "da pra terminar sem abastecer",
                "da para terminar sem abastecer",
                "preciso abastecer",
                "tenho combustivel pra terminar",
                "tenho combustivel para terminar",
                "combustivel suficiente",
            )
        ):
            strat_f = compute_fuel_strategy(state)
            can_fin = strat_f["can_finish_without_pit"]
            margin = strat_f["fuel_margin_laps"]
            to_add = strat_f["fuel_to_add_l"]
            if can_fin is True and margin is not None:
                return RoutedExecution(
                    handled=True,
                    reply=f"Sim, dá até o fim sem precisar abastecer — sobram cerca de {max(0.0, margin):.1f} voltas de margem.",
                )
            if can_fin is False and to_add is not None:
                return RoutedExecution(
                    handled=True,
                    reply=f"Não dá até o fim sem parar. Você precisa abastecer cerca de {to_add:.0f} litros com margem de segurança.",
                )
            return RoutedExecution(
                handled=True,
                reply=f"Você tem {state.fuel.level_l:.1f} litros no tanque. Ainda coletando dados suficientes para confirmar até o fim.",
            )

        if (
            any(
                p in norm
                for p in (
                    "quanto combustivel",
                    "quanto de combustivel",
                    "quantos litros",
                    "como ta o combustivel",
                    "como esta o combustivel",
                    "qual a autonomia",
                    "autonomia de combustivel",
                    "quanto tenho no tanque",
                    "combustivel restante",
                    "gasolina restante",
                    "quanto de gasolina",
                )
            )
            or re.search(r"\bquantas voltas\s+(?:de\s+)?combustivel\b", norm)
        ):
            lvl = state.fuel.level_l
            laps = state.fuel.laps_remaining
            if laps is not None:
                return RoutedExecution(
                    handled=True,
                    reply=f"Você tem {lvl:.1f} litros no tanque, autonomia para {laps:.1f} voltas.",
                )
            return RoutedExecution(
                handled=True,
                reply=f"Você tem {lvl:.1f} litros no tanque. Ainda calculando a média por volta.",
            )

        if any(
            p in norm
            for p in (
                "qual minha posicao",
                "qual a minha posicao",
                "qual e a posicao",
                "posicao na classe",
                "posicao na minha classe",
                "posicao na categoria",
                "posicao na minha categoria",
                "em que posicao estou",
                "em que posicao eu to",
                "que posicao eu to",
                "quantas voltas faltam",
                "quantas voltas restam",
                "quantas voltas restam de corrida",
                "quantas voltas faltam de corrida",
                "quantas voltas faltam na corrida",
                "quanto tempo falta",
                "em que volta estamos",
                "qual volta estamos",
                "em que volta estou",
            )
        ):
            bits: list[str] = []
            p_row = next((e for e in state.standings if e.is_player), None)
            cls_ids = {e.car_class_id for e in state.standings if e.car_class_id}
            is_mc = len(cls_ids) > 1
            if is_mc and p_row is not None and (p_row.class_position or 0) > 0:
                cls_rows = [e for e in state.standings if e.car_class_id == p_row.car_class_id]
                cls_tot = len(cls_rows)
                cls_name = f" {p_row.car_class_name}" if p_row.car_class_name else ""
                overall_txt = f" (P{state.player_position} geral)" if state.player_position > 0 else ""
                bits.append(f"Você está em P{p_row.class_position} de {cls_tot} na classe{cls_name}{overall_txt}")
            elif state.player_position > 0:
                tot = f" de {state.total_cars}" if state.total_cars > 0 else ""
                bits.append(f"Você está em P{state.player_position}{tot}")
            if state.timing.current_lap > 0:
                bits.append(f"volta {state.timing.current_lap}")
            if state.session_laps_remain is not None and 0 <= state.session_laps_remain < 500:
                bits.append(f"faltam {state.session_laps_remain} voltas")
            elif state.session_time_remain_sec is not None and state.session_time_remain_sec > 0:
                mins = int(state.session_time_remain_sec // 60)
                secs = int(state.session_time_remain_sec % 60)
                if mins > 0:
                    bits.append(f"restam {mins} minutos e {secs} segundos")
                else:
                    bits.append(f"restam {secs} segundos")
            elif (
                state.session_time_remain_sec is not None
                and state.session_time_remain_sec <= 0
                and state.is_on_track
                and "race" in (state.session_type or "").lower()
            ):
                bits.append("o tempo acabou, estamos na volta final")
            if bits:
                return RoutedExecution(handled=True, reply=", ".join(bits) + ".")
            return RoutedExecution(handled=True, reply="Dados de posição e tempo de sessão ainda não disponíveis.")

        if any(
            p in norm
            for p in (
                "qual o gap",
                "qual gap",
                "gap do carro da frente",
                "gap do carro de tras",
                "qual o gap do carro da frente",
                "qual o gap do carro de tras",
                "distancia pro carro da frente",
                "distancia para o carro da frente",
                "distancia pro carro de tras",
                "distancia para o carro de tras",
                "diferenca pro carro da frente",
                "diferenca para o carro da frente",
                "diferenca pro carro de tras",
                "diferenca para o carro de tras",
                "quanto ta o carro da frente",
                "quanto esta o carro da frente",
                "quanto ta o carro de tras",
                "quanto esta o carro de tras",
                "gap pra frente",
                "gap para frente",
                "gap pra tras",
                "gap para tras",
                "carro da frente",
                "carro a frente",
                "carro a minha frente",
                "quem ta na frente",
                "quem esta na frente",
                "quem ta atras",
                "quem esta atras",
                "carro de tras",
                "carro atras",
            )
        ):
            ask_ahead = any(w in norm for w in ("frente", "adiante"))
            ask_behind = any(w in norm for w in ("tras", "atras"))
            if not ask_ahead and not ask_behind:
                ask_ahead = ask_behind = True
            p_row = next((e for e in state.standings if e.is_player), None)
            cls_ids = {e.car_class_id for e in state.standings if e.car_class_id}
            is_mc = len(cls_ids) > 1
            parts = []
            if ask_ahead:
                if state.rival_ahead and state.rival_ahead.gap_to_player_sec is not None:
                    pit_txt = " e está nos boxes" if state.rival_ahead.on_pit_road else ""
                    pos_num = (state.rival_ahead.class_position or state.rival_ahead.position) if is_mc else state.rival_ahead.position
                    cls_tag = " na classe" if is_mc else ""
                    parts.append(
                        f"Carro da frente em P{pos_num}{cls_tag} está a {abs(state.rival_ahead.gap_to_player_sec):.1f} segundos{pit_txt}"
                    )
                elif p_row and is_mc and (p_row.class_position or 0) == 1:
                    parts.append("Você já é o líder da sua classe")
                elif state.player_position == 1:
                    parts.append("Você já está liderando a corrida")
            if ask_behind:
                if state.rival_behind and state.rival_behind.gap_to_player_sec is not None:
                    pit_txt = " e entrou nos boxes" if state.rival_behind.on_pit_road else ""
                    pos_num = (state.rival_behind.class_position or state.rival_behind.position) if is_mc else state.rival_behind.position
                    cls_tag = " na classe" if is_mc else ""
                    parts.append(
                        f"carro de trás em P{pos_num}{cls_tag} a {abs(state.rival_behind.gap_to_player_sec):.1f} segundos{pit_txt}"
                    )
                elif ask_behind and not ask_ahead:
                    parts.append("Sem carro atrás registrado agora")
            return RoutedExecution(
                handled=True,
                reply=(". ".join(parts) + ".") if parts else "Sem adversários próximos registrados agora.",
            )

        if any(
            p in norm
            for p in (
                "como ta o clima",
                "como esta o clima",
                "qual a temperatura da pista",
                "temperatura da pista",
                "chance de chuva",
                "vai chover",
                "ta chovendo",
                "esta chovendo",
                "pista molhada ou seca",
                "pista seca ou molhada",
                "previsao do tempo",
            )
        ):
            return RoutedExecution(
                handled=True,
                reply=(
                    f"Pista a {state.weather.track_temp_c:.0f} graus, "
                    f"superfície {state.weather.track_wetness.label_pt.lower()} "
                    f"com {state.weather.precipitation_pct:.0f} por cento de chuva."
                ),
            )

        if any(
            p in norm
            for p in (
                "quantos incidentes",
                "limite de incidentes",
                "tenho dano",
                "tem dano",
                "algum dano",
                "qual dano no carro",
                "qual o dano no carro",
                "tem dano no carro",
                "tenho fast repair",
                "quantos fast repair",
                "tenho reparo rapido",
            )
        ):
            lim = f" de {state.incidents.incident_limit}" if state.incidents.incident_limit else ""
            rep_req = state.diagnostics.pit_repair_left_sec
            rep_opt = state.diagnostics.pit_opt_repair_left_sec
            if rep_req > 0:
                rep_txt = f" Reparo obrigatório de {rep_req:.0f} segundos."
            elif "repair" in state.active_flags:
                rep_txt = " Bandeira de reparo obrigatório ativa!"
            elif rep_opt > 0:
                rep_txt = f" Reparo opcional de {rep_opt:.0f} segundos."
            else:
                rep_txt = " Sem reparos pendentes."
            fr = state.pit.fast_repairs_remaining
            fr_txt = "Nenhum reparo rápido disponível." if fr == 0 else ("Um reparo rápido disponível." if fr == 1 else f"{fr} reparos rápidos disponíveis.")
            return RoutedExecution(
                handled=True,
                reply=f"Você está com {state.incidents.my_incident_count} incidentes{lim}.{rep_txt} {fr_txt}",
            )

        if any(
            p in norm
            for p in (
                "como esta o desgaste dos pneus",
                "como ta o desgaste dos pneus",
                "desgaste dos pneus",
                "como ta os pneus",
                "como estao os pneus",
                "como ta a condicao dos pneus",
                "condicao dos pneus",
            )
        ):
            from src.rules.engine import RulesEngine

            stint = RulesEngine.estimate_stint_status(state)
            drop_txt = (
                f", queda de ritmo estimada de {stint.pace_drop_sec:.1f} segundos"
                if stint.pace_drop_sec is not None and stint.pace_drop_sec > 0.1
                else ""
            )
            return RoutedExecution(
                handled=True,
                reply=f"Desgaste estimado {stint.wear_level}, com {stint.stint_laps} voltas neste stint{drop_txt}.",
            )

        if any(p in norm for p in ("pressao dos pneus", "pressao fria", "qual composto", "qual pneu estou", "que pneu estou")):
            comp_pt = "de chuva" if state.tires.compound_label == "W" else "seco"
            fl = state.tires.fl.cold_pressure_bar
            rl = state.tires.rl.cold_pressure_bar
            if fl is not None and rl is not None:
                return RoutedExecution(
                    handled=True,
                    reply=f"Você está com composto {comp_pt}, pressão fria de {fl:.2f} bar na dianteira e {rl:.2f} bar na traseira.",
                )
            return RoutedExecution(
                handled=True,
                reply=f"Você está com composto {comp_pt}. Pressão fria ainda não reportada pela SDK.",
            )
        if any(p in norm for p in ("balanco de freio", "brake bias", "qual meu brake bias", "qual o balanco")):
            bias = state.diagnostics.brake_bias_pct
            if bias is not None:
                return RoutedExecution(handled=True, reply=f"Balanço de freio em {bias:.1f} por cento.")
            return RoutedExecution(handled=True, reply="Balanço de freio ainda não reportado pela SDK.")

        if any(
            p in norm
            for p in (
                "qual minha melhor volta",
                "qual a minha melhor volta",
                "minha melhor volta",
                "qual foi minha ultima volta",
                "qual minha ultima volta",
                "qual a minha ultima volta",
            )
        ):
            if "ultima" in norm and "melhor" not in norm:
                return RoutedExecution(
                    handled=True,
                    reply=f"Sua última volta foi {_spoken_lap_time(state.timing.last_lap_time_sec)}.",
                )
            return RoutedExecution(
                handled=True,
                reply=f"Sua melhor volta pessoal é {_spoken_lap_time(state.timing.best_lap_time_sec)}.",
            )

        return RoutedExecution(handled=False, reply="")
