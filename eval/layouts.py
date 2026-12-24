"""Ölçülen ajan düzenleri ve model cevaplarının kaydı.

Akışın ikinci bir kopyası yoktur. Her düzen, programın kendi `answer_question` fonksiyonuyla çalışır. Yalnızca
model yerine `RecordedModel` konur, bu yüzden ölçülen sistem teslim edilen sistemdir.
"""

import hashlib
import json
import threading
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

from text2sql.agent import Deps
from text2sql.config import AGENTS, CHECKER_MODEL, EFFORT, AgentSpec
from text2sql.context import agent_prompt, checker_prompt
from text2sql.llm import (AgentAnswer, CheckerDecision, Model, ModelError, OutputError, Usage, parse_answer,
                          parse_decision)
from text2sql.pipeline import answer_question
from text2sql.reply import Reply
from text2sql.values import Catalog

# Ölçümde "bugün" sabittir: "geçen ay" Aralık 2025 olur ve verinin tamamı geçmişte kalır.
EVAL_TODAY = date(2026, 1, 15)
CHECKER = "checker"  # kontrolcü çağrılarının kayıttaki adı


# --- Düzenler ---

@dataclass(frozen=True)
class Layout:
    agents: tuple[str, ...]
    mode: str  # single, vote ya da review (kontrolcü her soruda çalışır)

    @property
    def name(self) -> str:
        return "+".join(self.agents) + (" + kontrolcü" if self.mode == "review" else "")


# Dağılımlar ölçümden önce sabittir (Architecture 11).
AGENT_SETS = (("A1",), ("A2",), ("A3",), ("A4",), ("A5",), ("A6",),
              ("A1", "A2", "A3"), ("A1", "A2", "A6"), ("A4", "A5", "A6"),
              ("A1", "A2", "A3", "A4", "A5"), ("A1", "A2", "A4", "A5", "A6"))
NORMAL = [Layout(agents, "single" if len(agents) == 1 else "vote") for agents in AGENT_SETS]
ALWAYS_CHECKED = [Layout(agents, "review") for agents in AGENT_SETS]
SINGLES = [layout for layout in NORMAL if layout.mode == "single"]
LAYOUTS = NORMAL + ALWAYS_CHECKED


# --- Kayıt ---

class NotRecorded(Exception):
    """Gereken cevap kayıtta yok ve alınamadı. ModelError değildir: yoksa akış bunu yanlış cevap sayardı."""

    def __init__(self, reason: str, agent_id: str, key: str):
        super().__init__(f"{agent_id} cevabı yok. {reason}")
        self.agent_id, self.key = agent_id, key


def call_key(kind: str, agent_id: str, model: str, system: str, messages: list[dict], can_retry: bool | None) -> str:
    text = json.dumps([kind, agent_id, model, EFFORT, system, messages, can_retry], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def _layout_key(layout: Layout, catalog: Catalog) -> str:
    """Düzenin adı, modelleri ve prompt'ları. Bunlardan biri değişirse düzen yeniden "kaydedilmemiş" olur."""
    specs = [AGENTS[name] for name in layout.agents]
    parts = [text for spec in specs for text in (spec.model, agent_prompt(catalog, spec.method, EVAL_TODAY))]
    prompts = "\n".join([*parts, checker_prompt(catalog, EVAL_TODAY)])
    return call_key("layout", layout.name, CHECKER_MODEL, prompts, [], None)


def _load(path: Path) -> dict[str, dict]:
    records = {}
    for line in path.read_bytes().split(b"\n") if path.exists() else []:
        try:
            record = json.loads(line)
        except ValueError:  # boş satır ya da Ctrl-C ile yarım kalmış satır. O çağrı eksik sayılır
            continue
        records[record["key"]] = record
    return records


class RecordedModel:
    """Cevapları kayıt dosyasından veren model. Kayıtta olmayan cevabı `live` modeline sorar ve hemen kaydeder.

    Kaydın anahtarı, modele giden girdinin özetidir ve prompt'u da içerir. Prompt değişirse eski kayıtlar
    kendiliğinden kullanılmaz olur. Bir düzenin aldığı cevabı, aynı girdiyi soran diğer düzenler de kullanır.
    Aynı girdi bir soruda ikinci kez sorulursa (üst üste iki aynı hata) bu ayrı bir çağrıdır, çünkü model bu kez
    başka cevap verebilir. Bu yüzden anahtarın sonunda girdinin o soruda kaçıncı kez sorulduğu yazar.
    Çıktı şeması ve MAX_TOKENS anahtarda yoktur. Onlar değişirse kayıt yeni bir dosyaya baştan yapılmalıdır.
    Dosyada soru metni, sorgu sonucu ve eşleşen değer yoktur.
    """

    def __init__(self, path: Path, live: Model | None = None):
        self._path, self._live = path, live
        self._lock = threading.Lock()  # ajanlar aynı anda çalışır
        self._records = _load(path)
        self._failed: set[str] = set()  # bu çalıştırmada cevapsız kalan çağrılar, bir daha sorulmaz
        self.failures_in_a_row = 0
        if live and path.exists() and path.read_bytes()[-1:] not in (b"", b"\n"):
            with open(path, "ab") as file:
                file.write(b"\n")  # yeni kayıt, yarım kalmış satıra eklenmesin
        self.start(None)

    def start(self, question_id) -> None:
        """Yeni bir soruya geçer. `retries`, bu soruda kontrolcünün kaç kez geri gönderdiğidir."""
        self._question_id, self.retries = question_id, 0
        self._asked = Counter()  # girdinin özeti -> bu soruda kaç kez soruldu

    def mark(self, layout: Layout, catalog: Catalog) -> None:
        """Düzenin kaydedildiğini yazar. Çağrılar ortak olduğu için bu, çağrı satırlarından anlaşılamaz."""
        key = _layout_key(layout, catalog)
        if key not in self._records:
            self._save({"key": key, "layout": layout.name})

    def is_marked(self, layout: Layout, catalog: Catalog) -> bool:
        return _layout_key(layout, catalog) in self._records

    def write_sql(self, spec: AgentSpec, system: str, messages: list[dict]) -> tuple[AgentAnswer, Usage]:
        key = call_key("write_sql", spec.id, spec.model, system, messages, None)
        return self._answer(key, spec.id, parse_answer, lambda: self._live.write_sql(spec, system, messages))

    def review(self, system: str, message: str, can_retry: bool = True) -> tuple[CheckerDecision, Usage]:
        key = call_key("review", CHECKER, CHECKER_MODEL, system, [{"role": "user", "content": message}], can_retry)
        decision, usage = self._answer(key, CHECKER, parse_decision,
                                       lambda: self._live.review(system, message, can_retry))
        if decision.decision == "retry" and (decision.reason or "").strip():  # gerekçesiz karar uygulanmaz
            self.retries += 1
        return decision, usage

    def _answer(self, key: str, agent_id: str, parse, ask):
        """Yeni alınan cevap da kayıttan okunur. Böylece ilk ve sonraki çalıştırmalar aynı yoldan geçer."""
        self._asked[key] += 1
        key = f"{key}-{self._asked[key]}"
        if key not in self._records:
            if self._live is None:
                raise NotRecorded("Kayıtta bulunamadı.", agent_id, key)
            if key in self._failed:
                raise NotRecorded("Bu çalıştırmada daha önce alınamadı.", agent_id, key)
            answer = self._call(ask, agent_id, key)
            self._save({"key": key, "question": self._question_id, "agent": agent_id, **answer})
        record = self._records[key]
        usage, error = Usage(**record["usage"]), record["error"]
        if error:
            raise {"OutputError": OutputError}.get(error["type"], ModelError)(error["message"], usage)
        return parse(record["answer"]), usage

    def _call(self, ask, agent_id: str, key: str) -> dict:
        """Modeli çağırır. Ücreti belli olan hata da kaydedilir. Geçici API hatası kaydedilmez."""
        try:
            answer, usage = ask()
        except ModelError as error:
            if error.usage is None:
                with self._lock:
                    self._failed.add(key)
                    self.failures_in_a_row += 1
                raise NotRecorded(str(error), agent_id, key) from error
            answer, usage, problem = None, error.usage, {"type": type(error).__name__, "message": str(error)}
        else:
            answer, problem = asdict(answer), None
        with self._lock:
            self.failures_in_a_row = 0
        return {"answer": answer, "error": problem, "usage": asdict(usage)}

    def _save(self, record: dict) -> None:
        # Tek başına kalmış bir vekil karakter UTF-8 ile yazılamaz, JSON'un kendi kaçışıyla yazılır.
        line = json.dumps(record, ensure_ascii=False).encode("utf-8", "backslashreplace") + b"\n"
        with self._lock:
            with open(self._path, "ab") as file:
                file.write(line)
            self._records[record["key"]] = record


def run_layout(question: dict, layout: Layout, db_path: Path, catalog: Catalog, model: RecordedModel) -> Reply:
    """Soruyu bu düzenle cevaplar. Gizli testte olduğu gibi soru sorulacak bir kullanıcı yoktur."""
    model.start(question["id"])
    return answer_question(question["question"], Deps(db_path, catalog, model, EVAL_TODAY, layout.mode, layout.agents))
