"""Model çağrısı: çıktı şemaları, istek, hata ve maliyet.

Modelin aracı yoktur, yalnızca JSON metni üretir. Bu modül veritabanını ve sorgu sonucunu görmez.
"""

import json
import time
from dataclasses import dataclass
from typing import Protocol

import anthropic

from text2sql.answer import ColumnFormat
from text2sql.config import API_RETRIES, API_TIMEOUT_S, CHECKER_MODEL, EFFORT, MAX_TOKENS, AgentSpec
from text2sql.context import COLUMN_KINDS
from text2sql.guards import REFUSALS
from text2sql.values import COLUMN_LABELS, ValueFilter

# Güvenlik sınıflandırıcısı isteği geri çevirirse API aynı isteği başka bir modelle dener.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# O da geri çevirirse teknik neden budur. Kullanıcıya "sonra yeniden deneyin" denmez (reply.BLOCKED).
MODEL_REFUSED = "Güvenlik nedeniyle cevap verilmedi (refusal)."

# Dolar / 1 milyon token: girdi, cevap, önbellekten okuma.
# Kaynak: platform.claude.com/docs/en/about-claude/pricing (24 Aralık 2026).
# İlk iki model projenin kullandıklarıdır. Diğerleri API'nin onların yerine geçirebildiği modellerdir.
PRICES = {
    "claude-opus-5-6": (4.0, 20.0, 0.20),
    "claude-sonnet-5-6": (2.0, 10.0, 0.10),
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-opus-5": (5.0, 25.0, 0.50),
    "claude-opus-4-8": (5.0, 25.0, 0.50),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-sonnet-5": (2.0, 10.0, 0.20),
}
CACHE_WRITE = 1.25  # 5 dakikalık önbelleğe yazma, girdi fiyatının 1,25 katıdır (aynı kaynak)


# --- Modelin cevapları ---

@dataclass(frozen=True)
class AgentAnswer:
    type: str  # query, clarify ya da refuse
    sql: str | None
    value_filters: list[ValueFilter]
    answer_template: str | None
    columns: list[ColumnFormat]
    assumptions: list[str]
    refusal_reason: str | None
    mixed_request: bool
    message: str | None
    options: list[str]


@dataclass(frozen=True)
class Option:
    label: str
    pick: int | None  # seçeneği karşılayan adayın numarası


@dataclass(frozen=True)
class CheckerDecision:
    decision: str  # pick, retry, ask ya da refuse
    pick: int | None
    reason: str | None
    question: str | None
    options: list[Option]
    assumption: str | None
    refusal_reason: str | None


@dataclass(frozen=True)
class Usage:
    model: str              # cevabı gerçekten veren model
    input_tokens: int       # önbellekten okunan ve önbelleğe yazılanlar dahil
    output_tokens: int
    seconds: float
    cost_usd: float | None  # tahmin. Fiyatı bilinmeyen bir model çalıştıysa None


class ModelError(Exception):
    """Modelden kullanılabilir bir cevap gelmedi. API cevap verdiyse `usage` doludur, çünkü o çağrı da ücretlidir."""

    def __init__(self, message: str, usage: Usage | None = None):
        super().__init__(message)
        self.usage = usage


class OutputError(ModelError):
    """Cevap geldi ama JSON şemasına uymuyor. Diğer model hatalarından farklı olarak düzeltme istenebilir."""


class AccessDenied(ModelError):
    """API anahtarı ya da hesabı reddetti. Sonraki her çağrı da reddedilir, bu yüzden toplu çalıştırma durur."""


class Model(Protocol):
    def write_sql(self, spec: AgentSpec, system: str, messages: list[dict]) -> tuple[AgentAnswer, Usage]: ...

    def review(self, system: str, message: str, can_retry: bool = True) -> tuple[CheckerDecision, Usage]: ...


# --- Çıktı şemaları ---

_TEXT = {"type": "string"}


def _object(**properties) -> dict:
    """API, her nesnede bütün alanların sayılmasını ve başka alanın kapatılmasını ister."""
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def _list(items: dict) -> dict:
    return {"type": "array", "items": items}


def _choice(values) -> dict:
    return {"type": "string", "enum": list(values)}


def _or_null(schema: dict) -> dict:
    return {"anyOf": [schema, {"type": "null"}]}


AGENT_SCHEMA = _object(
    type=_choice(["query", "clarify", "refuse"]),
    sql=_or_null(_TEXT),
    value_filters=_list(_object(name=_TEXT, column=_choice(COLUMN_LABELS), roots=_list(_TEXT))),
    answer_template=_or_null(_TEXT),
    columns=_list(_object(name=_TEXT, title=_TEXT, kind=_choice(COLUMN_KINDS))),
    assumptions=_list(_TEXT),
    refusal_reason=_or_null(_choice(REFUSALS)),
    mixed_request={"type": "boolean"},
    message=_or_null(_TEXT),
    options=_list(_TEXT),
)


def _checker_schema(decisions: list[str]) -> dict:
    return _object(
        decision=_choice(decisions),
        pick=_or_null({"type": "integer"}),
        reason=_or_null(_TEXT),
        question=_or_null(_TEXT),
        options=_list(_object(label=_TEXT, pick=_or_null({"type": "integer"}))),
        assumption=_or_null(_TEXT),
        refusal_reason=_or_null(_choice(REFUSALS)),
    )


CHECKER_SCHEMA = _checker_schema(["pick", "retry", "ask", "refuse"])
FINAL_CHECKER_SCHEMA = _checker_schema(["pick", "ask", "refuse"])  # ikinci kontrol geri gönderemez


def parse_answer(data: dict) -> AgentAnswer:
    return AgentAnswer(**data | {
        "value_filters": [ValueFilter(**item) for item in data["value_filters"]],
        "columns": [ColumnFormat(**item) for item in data["columns"]],
    })


def parse_decision(data: dict) -> CheckerDecision:
    return CheckerDecision(**data | {"options": [Option(**item) for item in data["options"]]})


# --- Çağrı ---

def _usage(response, seconds: float) -> Usage:
    """Token ve maliyet. Yedek model çalıştıysa `iterations` her denemeyi kendi modeliyle ayrı gösterir.

    API, ücretsiz saydığı bazı retlerin token'larını da bildirir. Bu durumda tahmin gerçek tutardan yüksektir.
    """
    input_tokens = output_tokens = 0
    cost = 0.0
    for attempt in response.usage.iterations or [response.usage]:
        read, written = attempt.cache_read_input_tokens or 0, attempt.cache_creation_input_tokens or 0
        input_tokens += attempt.input_tokens + read + written
        output_tokens += attempt.output_tokens
        prices = PRICES.get(getattr(attempt, "model", None) or response.model)
        if prices is None or cost is None:
            cost = None  # eksik bir toplam, gerçek maliyet gibi görünmesin
            continue
        input_price, output_price, read_price = prices
        cost += (attempt.input_tokens * input_price + written * input_price * CACHE_WRITE
                 + read * read_price + attempt.output_tokens * output_price) / 1_000_000
    return Usage(response.model, input_tokens, output_tokens, seconds, cost)


class AnthropicModel:
    def __init__(self, client: anthropic.Anthropic | None = None):
        self._client = client or anthropic.Anthropic(timeout=API_TIMEOUT_S, max_retries=API_RETRIES)

    def write_sql(self, spec: AgentSpec, system: str, messages: list[dict]) -> tuple[AgentAnswer, Usage]:
        return self._ask(spec.model, system, messages, AGENT_SCHEMA, parse_answer)

    def review(self, system: str, message: str, can_retry: bool = True) -> tuple[CheckerDecision, Usage]:
        schema = CHECKER_SCHEMA if can_retry else FINAL_CHECKER_SCHEMA
        return self._ask(CHECKER_MODEL, system, [{"role": "user", "content": message}], schema, parse_decision)

    def _ask(self, model: str, system: str, messages: list[dict], schema: dict, parse):
        started = time.monotonic()
        response = self._send(model, system, messages, schema)
        usage = _usage(response, time.monotonic() - started)
        # Ret, yarım kalan ya da şemaya uymayan cevap da HTTP 200 ile gelir. İçeriği okunmaz.
        if response.stop_reason == "schema_enforcement_failed":
            raise OutputError("Cevap JSON şemasına uymadı (schema_enforcement_failed).", usage)
        if response.stop_reason == "refusal":
            raise ModelError(MODEL_REFUSED, usage)
        if response.stop_reason != "end_turn":
            raise ModelError(f"Model cevabı tamamlanmadı: {response.stop_reason}", usage)
        texts = [block.text for block in response.content if block.type == "text"]
        try:
            return parse(json.loads(texts[-1])), usage
        except (ValueError, KeyError, TypeError, IndexError) as error:
            raise OutputError("Cevap JSON olarak okunamadı ya da alanları eksik.", usage) from error

    def _send(self, model: str, system: str, messages: list[dict], schema: dict):
        """İsteği gönderir. API'nin ham hata metni ModelError mesajına yazılmaz."""
        try:
            return self._client.beta.messages.create(
                model=model,
                max_tokens=MAX_TOKENS,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=messages,
                output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": schema}},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.APIStatusError as error:
            kind = AccessDenied if error.status_code in (401, 402, 403) else ModelError  # anahtar, ödeme, izin
            raise kind(f"API isteği kabul etmedi: HTTP {error.status_code}, {error.type}") from error
        except anthropic.APITimeoutError as error:
            raise ModelError("API süresinde cevap vermedi.") from error
        except anthropic.APIConnectionError as error:
            raise ModelError("API'ye bağlanılamadı.") from error
        except anthropic.AnthropicError as error:
            raise ModelError(f"API çağrısı yapılamadı: {type(error).__name__}") from error
