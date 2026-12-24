import json

import anthropic
import httpx2
import pytest

from text2sql.answer import ColumnFormat
from text2sql.config import AGENTS
from text2sql.examples import EXAMPLES
from text2sql.llm import (AGENT_SCHEMA, CHECKER_SCHEMA, FINAL_CHECKER_SCHEMA, MODEL_REFUSED, AnthropicModel, CheckerDecision,
                          AccessDenied, ModelError, Option, OutputError, parse_answer, parse_decision)
from text2sql.values import ValueFilter

QUERY = next(example.answer for example in EXAMPLES if example.answer["value_filters"])
DECISION = {"decision": "ask", "pick": None, "reason": None, "question": "Hangisi?",
            "options": [{"label": "Adede göre", "pick": 1}, {"label": "Başka", "pick": None}],
            "assumption": None, "refusal_reason": None}
MESSAGES = [{"role": "user", "content": 'SORU = "Kaç sipariş var?"'}]


def tokens(input_tokens=1000, output_tokens=100, read=0, write=0, **more):
    return {"input_tokens": input_tokens, "output_tokens": output_tokens, "cache_read_input_tokens": read,
            "cache_creation_input_tokens": write, **more}


def api_reply(data=QUERY, *, model="claude-opus-5-6", stop_reason="end_turn", usage=None, content=None):
    if content is None:
        content = [{"type": "thinking", "thinking": "", "signature": "x"},
                   {"type": "text", "text": data if isinstance(data, str) else json.dumps(data)}]
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": model, "content": content,
            "stop_reason": stop_reason, "stop_sequence": None, "usage": usage or tokens()}


class FakeApi:
    """SDK gerçek, internet sahte: istek ağa çıkmadan burada yakalanır."""

    def __init__(self, reply, status=200):
        self.requests = []

        def handle(request):
            self.requests.append(request)
            if isinstance(reply, Exception):
                raise reply
            return httpx2.Response(status, json=reply)

        client = anthropic.Anthropic(api_key="sahte-anahtar", max_retries=0,
                                     http_client=httpx2.Client(transport=httpx2.MockTransport(handle)))
        self.model = AnthropicModel(client)

    def write_sql(self, agent="A1"):
        return self.model.write_sql(AGENTS[agent], "sistem", MESSAGES)

    @property
    def body(self):
        return json.loads(self.requests[0].content)


# --- Şema ---

def conforms(value, schema):
    if "anyOf" in schema:
        return any(conforms(value, option) for option in schema["anyOf"])
    if "enum" in schema and value not in schema["enum"]:
        return False
    if schema["type"] == "object":
        return (isinstance(value, dict) and set(value) == set(schema["required"])
                and all(conforms(value[key], part) for key, part in schema["properties"].items()))
    if schema["type"] == "array":
        return isinstance(value, list) and all(conforms(item, schema["items"]) for item in value)
    return type(value) is {"string": str, "integer": int, "boolean": bool, "null": type(None)}[schema["type"]]


def parts(schema):
    yield schema
    children = [*schema.get("anyOf", []), *schema.get("properties", {}).values()]
    for child in children + ([schema["items"]] if "items" in schema else []):
        yield from parts(child)


@pytest.mark.parametrize("schema", [AGENT_SCHEMA, CHECKER_SCHEMA, FINAL_CHECKER_SCHEMA])
def test_schema_follows_api_rules(schema):
    for part in parts(schema):
        # API, tanımadığı anahtarı ve birden çok tür yazımını 400 ile geri çevirir.
        assert set(part) <= {"type", "properties", "required", "additionalProperties", "items", "enum", "anyOf"}
        assert "anyOf" not in part or set(part) == {"anyOf"}
        if part.get("type") == "object":
            assert part["additionalProperties"] is False
            assert part["required"] == list(part["properties"])


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda example: example.question)
def test_examples_match_schema_and_parser(example):
    assert conforms(example.answer, AGENT_SCHEMA)
    answer = parse_answer(example.answer)
    assert (answer.type, answer.sql, answer.options) == tuple(example.answer[key] for key in ("type", "sql", "options"))
    assert answer.value_filters == [ValueFilter(**item) for item in example.answer["value_filters"]]
    assert answer.columns == [ColumnFormat(**item) for item in example.answer["columns"]]


def test_only_first_review_can_retry():
    retry = DECISION | {"decision": "retry", "reason": "BR-1 bozuk."}
    assert conforms(DECISION, CHECKER_SCHEMA) and conforms(DECISION, FINAL_CHECKER_SCHEMA)
    assert conforms(retry, CHECKER_SCHEMA) and not conforms(retry, FINAL_CHECKER_SCHEMA)


def test_decision_is_parsed():
    assert parse_decision(DECISION) == CheckerDecision(
        decision="ask", pick=None, reason=None, question="Hangisi?",
        options=[Option("Adede göre", 1), Option("Başka", None)], assumption=None, refusal_reason=None)


# --- İstek ---

def test_agent_request():
    api = FakeApi(api_reply())
    answer, usage = api.write_sql("A4")
    assert answer == parse_answer(QUERY)
    assert api.body == {
        "model": "claude-sonnet-5-6", "max_tokens": 16000, "messages": MESSAGES, "fallbacks": "default",
        "system": [{"type": "text", "text": "sistem", "cache_control": {"type": "ephemeral"}}],
        "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": AGENT_SCHEMA}},
    }  # `temperature` ve `thinking` gönderilmez
    assert api.requests[0].headers["anthropic-beta"] == "server-side-fallback-2026-07-01"


@pytest.mark.parametrize("can_retry,schema", [(True, CHECKER_SCHEMA), (False, FINAL_CHECKER_SCHEMA)])
def test_review_request(can_retry, schema):
    api = FakeApi(api_reply(DECISION))
    decision, _ = api.model.review("sistem", "mesaj", can_retry=can_retry)
    assert decision == parse_decision(DECISION)
    assert api.body["model"] == "claude-opus-5-6"
    assert api.body["messages"] == [{"role": "user", "content": "mesaj"}]
    assert api.body["output_config"]["format"]["schema"] == schema


def test_default_client_settings(monkeypatch):
    settings = {}
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: settings.update(kwargs))
    AnthropicModel()
    assert settings == {"timeout": 120, "max_retries": 2}


# --- Maliyet ---

@pytest.mark.parametrize("model,usage,total_input,cost", [
    ("claude-opus-5-6", tokens(1_000_000, 1_000_000), 1_000_000, 24.0),
    ("claude-sonnet-5-6", tokens(1_000_000, 1_000_000), 1_000_000, 12.0),
    ("claude-opus-5-6", tokens(0, 0, read=1_000_000), 1_000_000, 0.20),
    ("claude-opus-5-6", tokens(0, 0, write=1_000_000), 1_000_000, 5.0),
    ("claude-sonnet-5-6", tokens(1000, 200, read=4000, write=2000), 7000, 0.0094),
])
def test_cost(model, usage, total_input, cost):
    _, used = FakeApi(api_reply(model=model, usage=usage)).write_sql()
    assert (used.model, used.input_tokens, used.output_tokens) == (model, total_input, usage["output_tokens"])
    assert used.cost_usd == pytest.approx(cost)
    assert used.seconds >= 0


def fallback_usage(answering_model):
    return tokens(1000, 100, iterations=[
        {"type": "message", "model": "claude-opus-5-6", **tokens(1_000_000, 0)},
        {"type": "fallback_message", "model": answering_model, **tokens(1000, 100)},
    ])


def test_fallback_bills_both_models():
    reply = api_reply(model="claude-opus-4-8", usage=fallback_usage("claude-opus-4-8"))
    _, usage = FakeApi(reply).write_sql()
    assert usage.model == "claude-opus-4-8"
    assert (usage.input_tokens, usage.output_tokens) == (1_001_000, 100)
    assert usage.cost_usd == pytest.approx(4.0 + 0.005 + 0.0025)


def test_unknown_model_has_unknown_cost():
    _, usage = FakeApi(api_reply(model="yeni-model", usage=fallback_usage("yeni-model"))).write_sql()
    assert (usage.model, usage.cost_usd) == ("yeni-model", None)
    assert usage.input_tokens == 1_001_000


# --- Hatalar ---

@pytest.mark.parametrize("stop_reason,error", [
    ("refusal", ModelError), ("max_tokens", ModelError), ("schema_enforcement_failed", OutputError)])
@pytest.mark.parametrize("content", [None, []])
def test_unfinished_reply_is_an_error_but_is_billed(stop_reason, error, content):
    with pytest.raises(ModelError, match=stop_reason) as caught:
        FakeApi(api_reply(stop_reason=stop_reason, content=content)).write_sql()
    assert type(caught.value) is error  # yalnızca OutputError düzeltmeye gider
    assert caught.value.usage.cost_usd == pytest.approx(0.006)


def test_safety_refusal_has_a_known_message():
    with pytest.raises(ModelError) as caught:
        FakeApi(api_reply(stop_reason="refusal", content=[])).write_sql()
    assert str(caught.value) == MODEL_REFUSED


@pytest.mark.parametrize("reply", ["{yarım", '{"type": "query"}', "[]"])
def test_unreadable_reply_is_an_error_but_is_billed(reply):
    with pytest.raises(OutputError) as caught:
        FakeApi(api_reply(reply)).write_sql()
    assert caught.value.usage.input_tokens == 1000


@pytest.mark.parametrize("status,kind", [
    (400, "invalid_request_error"), (401, "authentication_error"), (429, "rate_limit_error"), (529, "overloaded_error")])
def test_api_error_hides_raw_text(status, kind):
    raw = {"type": "error", "error": {"type": kind, "message": "ham metin sahte-anahtar"}}
    with pytest.raises(ModelError, match=str(status)) as caught:
        FakeApi(raw, status).write_sql()
    assert caught.value.usage is None
    assert "ham metin" not in str(caught.value) and "sahte-anahtar" not in str(caught.value)


@pytest.mark.parametrize("status,denied", [(400, False), (401, True), (402, True), (403, True), (429, False)])
def test_rejected_key_has_its_own_error(status, denied):
    """Anahtar ya da hesap reddedilirse sonraki her soru da reddedilir. Program bunu diğer hatalardan ayırır."""
    raw = {"type": "error", "error": {"type": "authentication_error", "message": "ham metin"}}
    with pytest.raises(ModelError) as caught:
        FakeApi(raw, status).write_sql()
    assert isinstance(caught.value, AccessDenied) is denied


@pytest.mark.parametrize("error", [httpx2.ConnectError("ham metin"), httpx2.ReadTimeout("ham metin")])
def test_network_error(error):
    with pytest.raises(ModelError) as caught:
        FakeApi(error).write_sql()
    assert caught.value.usage is None
    assert "ham metin" not in str(caught.value)
