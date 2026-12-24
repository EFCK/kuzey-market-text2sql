"""Sahte model. Testler API anahtarı ve internet istemez."""

from text2sql.llm import AgentAnswer, CheckerDecision, Usage

USAGE = Usage("sahte-model", input_tokens=100, output_tokens=10, seconds=0.5, cost_usd=0.001)


def agent_answer(kind="query", sql=None, **fields) -> AgentAnswer:
    """Yazılmayan alanları boş bırakır."""
    empty = {"value_filters": [], "answer_template": None, "columns": [], "assumptions": [], "refusal_reason": None,
             "mixed_request": False, "message": None, "options": []}
    return AgentAnswer(type=kind, sql=sql, **(empty | fields))


class FakeModel:
    """`script` içindeki cevapları sırayla verir. Sıradaki öğe bir hataysa onu fırlatır."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []  # modele giden (sistem prompt'u, mesaj metni) çiftleri

    def _next(self, system, message):
        self.calls.append((system, message))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item, USAGE

    def write_sql(self, spec, system, messages) -> tuple[AgentAnswer, Usage]:
        assert [message["role"] for message in messages] == ["user"]
        return self._next(system, messages[0]["content"])

    def review(self, system, message, can_retry=True) -> tuple[CheckerDecision, Usage]:
        return self._next(system, message)
