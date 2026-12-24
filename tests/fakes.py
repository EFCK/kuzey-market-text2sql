"""Sahte model. Testler API anahtarı ve internet istemez."""

import threading
from dataclasses import replace

from text2sql.llm import AgentAnswer, CheckerDecision, Option, Usage

USAGE = Usage("sahte-model", input_tokens=100, output_tokens=10, seconds=0.5, cost_usd=0.001)
CHECKER = "checker"


def agent_answer(kind="query", sql=None, **fields) -> AgentAnswer:
    """Yazılmayan alanları boş bırakır."""
    empty = {"value_filters": [], "answer_template": None, "columns": [], "assumptions": [], "refusal_reason": None,
             "mixed_request": False, "message": None, "options": []}
    return AgentAnswer(type=kind, sql=sql, **(empty | fields))


def decide(decision, options=(), **fields) -> CheckerDecision:
    """Kontrolcünün kararı. Seçenekler (metin, aday numarası) çiftleridir, yazılmayan alanlar boş kalır."""
    empty = {"pick": None, "reason": None, "question": None, "assumption": None, "refusal_reason": None}
    return CheckerDecision(decision=decision, options=[Option(*option) for option in options], **(empty | fields))


class FakeModel:
    """`script` bir listeyse cevaplar çağrı sırasıyla verilir.

    Sözlükse her ajanın ("A1" …) ve kontrolcünün (CHECKER) kendi listesi vardır. Böylece aynı anda çalışan
    ajanların cevabı, hangisinin önce sorduğuna bağlı olmaz. Sıradaki öğe bir hataysa fırlatılır.
    """

    def __init__(self, script):
        self.by_name = isinstance(script, dict)
        self.script = {name: list(items) for name, items in script.items()} if self.by_name else list(script)
        self.calls = []    # modele giden (sistem prompt'u, mesaj metni) çiftleri
        self.callers = []  # aynı sırayla çağrılan ajanlar ve kontrolcü
        self.retries_allowed = []  # her kontrolde `can_retry`
        self._lock = threading.Lock()

    def _next(self, name, system, message):
        with self._lock:
            self.calls.append((system, message))
            self.callers.append(name)
            item = (self.script[name] if self.by_name else self.script).pop(0)
        if isinstance(item, Exception):
            raise item
        return item, replace(USAGE, model=name) if self.by_name else USAGE

    def messages(self, name) -> list[str]:
        return [message for caller, (_, message) in zip(self.callers, self.calls, strict=True) if caller == name]

    def write_sql(self, spec, system, messages) -> tuple[AgentAnswer, Usage]:
        assert [message["role"] for message in messages] == ["user"]
        return self._next(spec.id, system, messages[0]["content"])

    def review(self, system, message, can_retry=True) -> tuple[CheckerDecision, Usage]:
        self.retries_allowed.append(can_retry)
        return self._next(CHECKER, system, message)
