from __future__ import annotations

from dataclasses import dataclass
import json
import re
import threading
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, ValidationError
import requests


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    id: str
    name: str
    badge: str
    billing_tier: str  # "free" | "freemium" | "paid" | "local"
    billing_note: str
    env_var: str
    protocol: str  # "gemini_sdk" | "openai_compat"
    requires_api_key: bool
    default_enabled: bool
    default_model: str
    suggested_models: tuple[str, ...]
    base_url: str
    console_url: str
    placeholder: str
    # Limite de requisicoes separado por modelo: ao estourar um, os outros sugeridos ainda tem cota
    rotates_models: bool = False
    # Limite global da conta: ao estourar, outra chave do mesmo provedor nao ajuda
    shared_rate_limit: bool = False


PROVIDER_CATALOG: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        id="groq",
        name="Groq",
        badge="Gratuito · ~700 ms",
        billing_tier="free",
        billing_note="Funciona 100% grátis mesmo com limite de crédito em US$ 0 (não exige cartão). Respostas ultrarrápidas.",
        env_var="GROQ_API_KEY",
        protocol="openai_compat",
        requires_api_key=True,
        default_enabled=True,
        default_model="qwen/qwen3.8-27b",
        suggested_models=("qwen/qwen3.8-27b", "openai/gpt-oss-20b", "openai/gpt-oss-120b"),
        base_url="https://api.groq.com/openai/v1",
        console_url="https://console.groq.com/keys",
        placeholder="Cole sua chave gsk_...",
        rotates_models=True,
    ),
    ProviderSpec(
        id="gemini",
        name="Google Gemini",
        badge="Gratuito · Sem cartão",
        billing_tier="free",
        billing_note="Plano gratuito no Google AI Studio (sem cartão). Pode sofrer limite de requisições por minuto (429) — cadastre Groq ou OpenRouter como backup.",
        env_var="GEMINI_API_KEY",
        protocol="gemini_sdk",
        requires_api_key=True,
        default_enabled=True,
        default_model="gemini-3.5-flash-lite",
        suggested_models=("gemini-3.5-flash-lite", "gemini-3.8-flash"),
        base_url="",
        console_url="https://aistudio.google.com/apikey",
        placeholder="Cole sua chave AIza...",
    ),
    ProviderSpec(
        id="openrouter",
        name="OpenRouter",
        badge="Gratuito (modelos :free)",
        billing_tier="freemium",
        billing_note="Funciona grátis com saldo US$ 0 usando 'openrouter/free' ou modelos terminados em ':free'. Modelos sem ':free' exigem créditos pagos.",
        env_var="OPENROUTER_API_KEY",
        protocol="openai_compat",
        requires_api_key=True,
        default_enabled=True,
        default_model="openrouter/free",
        suggested_models=(
            "openrouter/free",
            "nvidia/nemotron-3.5-lightning:free",
            "google/gemma-4-26b-a4b-it:free",
            "google/gemma-4-31b-it:free",
        ),
        base_url="https://openrouter.ai/api/v1",
        console_url="https://openrouter.ai/keys",
        placeholder="Cole sua chave sk-or-v1-...",
        shared_rate_limit=True,
    ),
    ProviderSpec(
        id="xai",
        name="xAI Grok",
        badge="Pago · Exige créditos",
        billing_tier="paid",
        billing_note="API paga — a xAI exige recarga pré-paga (mínimo US$ 5) para criar e usar a chave. Use apenas se já tiver créditos lá.",
        env_var="XAI_API_KEY",
        protocol="openai_compat",
        requires_api_key=True,
        default_enabled=True,
        default_model="grok-3-mini-fast",
        suggested_models=("grok-3-mini-fast", "grok-3-mini", "grok-3-fast"),
        base_url="https://api.x.ai/v1",
        console_url="https://console.x.ai/",
        placeholder="Cole sua chave xai-...",
    ),
    ProviderSpec(
        id="openai",
        name="OpenAI",
        badge="Pago · Exige créditos",
        billing_tier="paid",
        billing_note="API paga (não tem plano gratuito). Criar a chave sem limite não cobra nada enquanto o saldo pré-pago for US$ 0, mas só funciona adicionando créditos no billing da OpenAI.",
        env_var="OPENAI_API_KEY",
        protocol="openai_compat",
        requires_api_key=True,
        default_enabled=True,
        default_model="gpt-4o-mini",
        suggested_models=("gpt-4o-mini", "gpt-4.1-mini", "gpt-4.1-nano"),
        base_url="https://api.openai.com/v1",
        console_url="https://platform.openai.com/api-keys",
        placeholder="Cole sua chave sk-...",
    ),
    ProviderSpec(
        id="ollama",
        name="Ollama (Local)",
        badge="100% Local · Grátis",
        billing_tier="local",
        billing_note="Roda localmente no seu PC via Ollama, sem chave e sem internet (requer GPU ou boa RAM).",
        env_var="",
        protocol="openai_compat",
        requires_api_key=False,
        default_enabled=False,
        default_model="llama3.2:3b",
        suggested_models=("llama3.2:3b", "qwen2.5:7b", "gemma3:4b"),
        base_url="http://127.0.0.1:11434/v1",
        console_url="https://ollama.com/download",
        placeholder="",
    ),
)

PROVIDER_MAP: dict[str, ProviderSpec] = {spec.id: spec for spec in PROVIDER_CATALOG}
DEFAULT_PROVIDER_PRIORITY: tuple[str, ...] = tuple(spec.id for spec in PROVIDER_CATALOG)

DEPRECATED_PROVIDER_MODELS: dict[str, dict[str, str]] = {
    "groq": {
        "llama-3.3-70b-versatile": "qwen/qwen3.8-27b",
        "llama-3.1-8b-instant": "qwen/qwen3.8-27b",
        "qwen/qwen3-32b": "qwen/qwen3.8-27b",
    },
    "openrouter": {
        "meta-llama/llama-3.3-70b-instruct:free": "openrouter/free",
        "google/gemini-2.0-flash-exp:free": "openrouter/free",
    },
}


def normalize_provider_model(provider_id: str, model: str | None) -> str:
    """Migra modelos descontinuados conhecidos (Groq/OpenRouter) para equivalentes ativos."""
    pid = str(provider_id or "").strip().lower()
    spec = PROVIDER_MAP.get(pid)
    raw = str(model or "").strip()
    if not raw:
        return spec.default_model if spec is not None else ""
    mapping = DEPRECATED_PROVIDER_MODELS.get(pid) or {}
    return mapping.get(raw, raw)

DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434/v1"
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_LEADING_STATUS_RE = re.compile(r"\s*(?:http\s+|error\s+)?([45]\d{2})\b", re.IGNORECASE)
# "retry in 45.2s" / "retryDelay": "45s" (Gemini) e "try again in 14m24.5s" / "750ms" (Groq)
_RETRY_DELAY_RE = re.compile(
    r"(?:(?:retry|again)\s+in\s+|retrydelay['\"]?\s*:\s*['\"])((?:\d+(?:\.\d+)?\s*(?:ms|h|m|s)\s*)+)",
    re.IGNORECASE,
)
_DURATION_PART_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|h|m|s)", re.IGNORECASE)
_DURATION_UNITS = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}
_DEFAULT_RATE_LIMIT_SEC = 60.0
_DAILY_RATE_LIMIT_SEC = 900.0
_MAX_RATE_LIMIT_SEC = 3600.0


def normalize_provider_priority(raw_priority: list[str] | tuple[str, ...] | None) -> list[str]:
    ordered: list[str] = []
    if raw_priority:
        for item in raw_priority:
            pid = str(item or "").strip().lower()
            if pid in PROVIDER_MAP and pid not in ordered:
                ordered.append(pid)
    for pid in DEFAULT_PROVIDER_PRIORITY:
        if pid not in ordered:
            ordered.append(pid)
    return ordered


def validate_ollama_base_url(url: str | None) -> str:
    """Aceita apenas endpoints HTTP loopback locais para evitar SSRF."""
    raw = str(url or "").strip()
    if not raw:
        return DEFAULT_OLLAMA_BASE_URL
    parsed = urlparse(raw)
    if parsed.scheme != "http":
        return DEFAULT_OLLAMA_BASE_URL
    host = (parsed.hostname or "").lower()
    if host not in ("127.0.0.1", "localhost"):
        return DEFAULT_OLLAMA_BASE_URL
    path = (parsed.path or "").rstrip("/")
    port_part = f":{parsed.port}" if parsed.port is not None else ""
    if not path:
        path = "/v1"
    return f"http://{host}{port_part}{path}"


class EngineerReplySchema(BaseModel):
    """Schema estrito Pydantic v2 para validar respostas JSON de qualquer provedor de IA."""

    model_config = ConfigDict(extra="ignore")

    reply: str = Field(default="")
    actions: list[dict[str, Any]] = Field(default_factory=list)


def _extract_first_json_object(text: str) -> str | None:
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start : i + 1]
    return None


def parse_structured_engineer_response(raw_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Extrai e valida (reply, actions) com Pydantic v2; texto solto nunca executa acoes."""
    cleaned = _THINK_BLOCK_RE.sub("", (raw_text or "")).strip()
    if cleaned.startswith("```"):
        cleaned = _CODE_FENCE_RE.sub("", cleaned).strip()
    if not cleaned:
        return "Entendido, piloto.", []

    candidates: list[str] = [cleaned]
    extracted = _extract_first_json_object(cleaned)
    if extracted and extracted != cleaned:
        candidates.append(extracted)

    for cand in candidates:
        try:
            raw_obj = json.loads(cand)
        except json.JSONDecodeError:
            continue
        if not isinstance(raw_obj, dict):
            continue
        try:
            validated = EngineerReplySchema.model_validate(raw_obj)
        except ValidationError:
            raw_reply = raw_obj.get("reply")
            reply_txt = " ".join(str(raw_reply or "").split()).strip()
            if reply_txt:
                return reply_txt, []
            continue
        reply_clean = " ".join(str(validated.reply or "").split()).strip()
        if not reply_clean:
            reply_clean = "Entendido, piloto."
        return reply_clean, list(validated.actions)

    return " ".join(cleaned.split()).strip(), []


def parse_retry_delay(text: str) -> float | None:
    """Tempo de espera, em segundos, que o provedor informou no texto do erro."""
    m = _RETRY_DELAY_RE.search(text or "")
    if m is None:
        return None
    return sum(float(num) * _DURATION_UNITS[unit.lower()] for num, unit in _DURATION_PART_RE.findall(m.group(1)))


def _parse_retry_after_header(value: str | None) -> float | None:
    try:
        return max(0.0, float(value)) if value else None
    except ValueError:  # formato de data HTTP: o texto do erro ou o padrao decidem
        return None


class ProviderHTTPStatusError(RuntimeError):
    """Erro HTTP padronizado preservando codigo numerico para classificacao de failover."""

    def __init__(self, status_code: int, body_excerpt: str, retry_after: str | None = None) -> None:
        self.status_code = int(status_code)
        header_sec = _parse_retry_after_header(retry_after)
        # Lido do corpo inteiro: o trecho abaixo pode cortar justamente o tempo de espera
        self.retry_after_sec = header_sec if header_sec is not None else parse_retry_delay(body_excerpt)
        self.body_excerpt = " ".join((body_excerpt or "").split())[:260]
        super().__init__(f"HTTP {self.status_code}: {self.body_excerpt}")


def _extract_status_code(exc: Exception) -> int | None:
    """Codigo HTTP real do erro: atributo (HTTP proprio / SDK google-genai) ou prefixo da mensagem."""
    for attr in ("status_code", "code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int) and 400 <= val <= 599:
            return val
    m = _LEADING_STATUS_RE.match(str(exc or ""))
    return int(m.group(1)) if m else None


def _rate_limit_cooldown(exc: Exception, msg: str) -> float:
    delay = getattr(exc, "retry_after_sec", None)
    if delay is None:
        delay = parse_retry_delay(str(exc or ""))
    if delay is None:
        delay = _DEFAULT_RATE_LIMIT_SEC
    if "perday" in msg:  # Gemini informa poucos segundos mesmo quando a cota estourada e a diaria
        delay = max(delay, _DAILY_RATE_LIMIT_SEC)
    return min(_MAX_RATE_LIMIT_SEC, max(1.0, delay))


def failure_scope(spec: ProviderSpec, kind: str, exc: Exception) -> str:
    """O que a falha bloqueia: 'slot' (chave+modelo), 'key', 'model' ou 'provider' inteiro."""
    code = _extract_status_code(exc)
    if kind == "rate_limit":
        return "provider" if spec.shared_rate_limit else "slot"
    if kind == "fatal":
        return "model" if code == 404 else "key"
    if kind == "transient" and code is None:  # timeout/conexao: insistir com outra chave so atrasa a resposta
        return "provider"
    return "model"


def classify_provider_error(provider_name: str, exc: Exception) -> tuple[str, str, float]:
    """Classifica erro como ('fatal'|'rate_limit'|'transient'|'other', msg_amigavel, cooldown_sec).

    O codigo HTTP decide; o texto so desempata casos que o codigo nao distingue, pois o corpo
    pode conter numeros ("Used 5401") e termos ("billing") sem relacao com a causa.
    """
    msg = str(exc or "").lower()
    code = _extract_status_code(exc)

    def _has(*tokens: str) -> bool:
        return any(tok in msg for tok in tokens)

    is_server_error = code is not None and code >= 500
    if code == 401 or (
        code in (None, 400, 403)
        and _has(
            "unauthenticated",
            "api_key_invalid",
            "invalid_api_key",
            "access_token_type_unsupported",
            "api key not valid",
            "incorrect api key",
            "invalid api key",
        )
    ):
        return (
            "fatal",
            f"Chave da API {provider_name} recusada (401). Verifique ou gere uma chave válida.",
            300.0,
        )
    # "billing" sozinho nao basta em 429: o Gemini cita "plan and billing details" em limite temporario
    if code == 402 or (
        not is_server_error
        and (
            _has(
                "prepayment",
                "insufficient_quota",
                "credit_balance_exhausted",
                "no credits remaining",
                "payment required",
            )
            or (code != 429 and _has("billing"))
        )
    ):
        return (
            "fatal",
            f"Sem créditos na API {provider_name} (402) — esta API é paga ou esgotou o saldo pré-pago. Verifique o faturamento ou use um provedor gratuito (Groq, Gemini ou OpenRouter :free).",
            300.0,
        )
    if code == 404 and _has("does not exist", "no longer available", "not_found", "model"):
        return (
            "fatal",
            f"Modelo indisponível ou descontinuado em {provider_name} (404). Selecione outro modelo na lista.",
            120.0,
        )
    if code == 403 or (code is None and _has("permission_denied", "forbidden")):
        return (
            "fatal",
            f"Permissão negada na API {provider_name} (403). Verifique as restrições da chave.",
            300.0,
        )
    if code == 429 or (
        code is None and _has("resource_exhausted", "rate_limit", "rate limit", "too many requests")
    ):
        return (
            "rate_limit",
            f"Limite de requisições de {provider_name} atingido (429).",
            _rate_limit_cooldown(exc, msg),
        )
    if is_server_error or _has(
        "unavailable",
        "high demand",
        "overloaded",
        "timeout",
        "timed out",
        "connection",
        "connecterror",
    ):
        return (
            "transient",
            f"{provider_name} temporariamente indisponível ou lento.",
            20.0,
        )
    excerpt = " ".join(str(exc or "").split())[:140]
    return ("other", f"Falha em {provider_name}: {excerpt}", 15.0)


class OpenAICompatClient:
    """Cliente REST leve compativel com OpenAI /chat/completions com Keep-Alive."""

    def __init__(self) -> None:
        self._sessions: dict[str, requests.Session] = {}
        self._lock = threading.Lock()

    def _get_session(self, provider_id: str) -> requests.Session:
        with self._lock:
            sess = self._sessions.get(provider_id)
            if sess is None:
                sess = requests.Session()
                self._sessions[provider_id] = sess
            return sess

    @staticmethod
    def _extract_choice_text(data: dict[str, Any], provider_id: str) -> str:
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise RuntimeError(f"{provider_id} retornou resposta vazia.")
        msg = choices[0].get("message") or {}
        content = msg.get("content")
        if isinstance(content, list):
            parts = [str(p.get("text") or "") for p in content if isinstance(p, dict)]
            return "".join(parts).strip()
        return str(content or "").strip()

    def chat_completion(
        self,
        *,
        provider_id: str,
        base_url: str,
        api_key: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.1,
        max_tokens: int = 220,
        json_mode: bool = True,
        timeout: tuple[float, float] = (3.0, 7.5),
    ) -> str:
        url = f"{base_url.rstrip('/')}/chat/completions"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if provider_id == "openrouter":
            headers["HTTP-Referer"] = "https://github.com/ErikPervious/apex-ai"
            headers["X-Title"] = "Apex AI"

        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": user_prompt})

        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if provider_id == "groq":
            m_low = model.lower()
            if m_low.startswith("qwen/qwen3"):
                payload["reasoning_effort"] = "none"
            elif m_low.startswith("openai/gpt-oss"):
                payload["reasoning_effort"] = "low"
        elif provider_id == "openrouter":
            payload["reasoning"] = {"effort": "none"}

        sess = self._get_session(provider_id)
        resp = sess.post(url, headers=headers, json=payload, timeout=timeout)
        for _ in range(2):
            if resp.status_code != 400:
                break
            body_low = (resp.text or "").lower()
            changed = False
            if "response_format" in body_low and "response_format" in payload:
                payload.pop("response_format", None)
                changed = True
            elif "reasoning" in body_low and ("reasoning" in payload or "reasoning_effort" in payload):
                payload.pop("reasoning", None)
                payload.pop("reasoning_effort", None)
                payload["max_tokens"] = max(int(payload.get("max_tokens", 220)), 320)
                changed = True
            elif "json_validate_failed" in body_low and "response_format" in payload:
                payload.pop("response_format", None)
                payload["max_tokens"] = max(int(payload.get("max_tokens", 220)), 320)
                changed = True
            if not changed:
                break
            resp = sess.post(url, headers=headers, json=payload, timeout=timeout)

        if resp.status_code >= 400:
            raise ProviderHTTPStatusError(
                resp.status_code, resp.text or resp.reason, resp.headers.get("Retry-After")
            )

        text = self._extract_choice_text(resp.json(), provider_id)
        if not text and int(payload.get("max_tokens", 0)) < 360:
            payload["max_tokens"] = 360
            payload.pop("response_format", None)
            retry_resp = sess.post(url, headers=headers, json=payload, timeout=timeout)
            if retry_resp.status_code >= 400:
                raise ProviderHTTPStatusError(
                    retry_resp.status_code,
                    retry_resp.text or retry_resp.reason,
                    retry_resp.headers.get("Retry-After"),
                )
            text = self._extract_choice_text(retry_resp.json(), provider_id)
        if not text:
            raise RuntimeError(f"{provider_id} retornou conteúdo vazio.")
        return text
