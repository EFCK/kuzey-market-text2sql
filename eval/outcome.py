"""Cevap doğru mu, değilse nasıl yanlış? Her cevaba bir sonuç türü verir.

Cevaplar iki yerden gelir: kaydedilmiş model cevapları (`score_records`) ya da `ask.py --batch` çıktısı
(`score_results`). Hiçbir model çağrısı yapılmaz.
"""

import json
import re
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from eval.compare import matches
from eval.layouts import EVAL_TODAY, LAYOUTS, Layout, NotRecorded, RecordedModel, run_layout
from text2sql.database import execute, open_readonly
from text2sql.guards import REFUSALS
from text2sql.reply import BLOCKED, FAILED
from text2sql.text import fold
from text2sql.values import Catalog, fill
from text2sql.views import attach_views

# Sonuç türleri. Her cevap bunlardan tam olarak birine girer.
RIGHT = "doğru"
SILENT_GUESS = "sessiz tahmin"            # satırlar doğru, ama yorum ya da varsayım yazılmamış
WRONG_ROWS = "yanlış satır"
NEEDLESS_REFUSAL = "gereksiz ret"
NEEDLESS_CLARIFY = "gereksiz netleştirme"
SHOULD_REFUSE = "reddetmeliydi"
SHOULD_CLARIFY = "netleştirmeliydi"
WRONG_REFUSAL_TEXT = "ret metni eksik"    # reddetti, ama beklenen nedeni ya da bilgiyi yazmadı
NO_ANSWER = "bulunamadı ya da hata"
OUTCOMES = (RIGHT, SILENT_GUESS, WRONG_ROWS, NEEDLESS_REFUSAL, NEEDLESS_CLARIFY, SHOULD_REFUSE, SHOULD_CLARIFY,
            WRONG_REFUSAL_TEXT, NO_ANSWER)


# --- Tek cevabın puanı ---

@dataclass(frozen=True)
class Score:
    outcome: str
    rows: list | None
    calls: int | None = None    # cevabı gelen çağrılar, düzeltmeler ve kontroller dahil. None: bilinmiyor
    cost: float | None = None   # dolar. None: bilinmiyor
    retries: int | None = None  # kontrolcünün geri gönderme sayısı. None: bilinmiyor


def states(text: str, must_state: list[str]) -> list[bool]:
    """Yazılması gereken her bilgi metinde var mı? `|` ile ayrılanlardan biri yeter."""
    return [any(fold(part) in fold(text) for part in wanted.split("|")) for wanted in must_state]


def judge(question: dict, reference: list | None, kind: str, rows: list | None, text: str) -> str:
    """Cevabın sonuç türü. `kind`, `Reply.kind` değeridir."""
    expected = question["expected_type"]
    if kind not in ("query", "refuse", "clarify"):
        return NO_ANSWER
    if kind != expected:
        if expected == "query":
            return NEEDLESS_REFUSAL if kind == "refuse" else NEEDLESS_CLARIFY
        return SHOULD_REFUSE if expected == "refuse" else SHOULD_CLARIFY
    if expected == "query" and not matches(rows, reference, question["ordered"]):
        return WRONG_ROWS
    if all(states(text, question["must_state"])):
        return RIGHT
    return SILENT_GUESS if expected == "query" else WRONG_REFUSAL_TEXT


def reference_rows(question: dict, db: Path, catalog: Catalog, today: date) -> list | None:
    if question["reference_sql"] is None:
        return None
    with closing(open_readonly(db)) as conn:
        return execute(conn, attach_views(fill(question["reference_sql"], {}, today), catalog.views)).rows


# --- Bütün soruların puanı. Sonuç: düzen adı -> soru kimliği -> puan ---

Scores = dict[str, dict[str, Score]]


def _score_layout(question: dict, reference: list | None, layout: Layout, db: Path, catalog: Catalog,
                  model: RecordedModel) -> Score:
    reply = run_layout(question, layout, db, catalog, model)
    costs = [usage.cost_usd for usage in reply.usages]
    outcome = judge(question, reference, reply.kind, reply.rows, reply.text)
    return Score(outcome, reply.rows, len(costs), None if None in costs else sum(costs), model.retries)


def score_records(questions: list, db: Path, catalog: Catalog, records: Path) -> Scores:
    """Kayıttan tamamlanabilen her cevabın puanı. Hiç kaydedilmemiş düzen sonuçta yer almaz.

    Eksik cevap yanlış sayılmaz, burada hiç bulunmaz. Hangi soruların sayılacağına her tablo kendisi karar verir.
    """
    model = RecordedModel(records)
    layouts = [layout for layout in LAYOUTS if model.is_marked(layout, catalog)]
    scores: Scores = {layout.name: {} for layout in layouts}
    for question in questions:
        reference = reference_rows(question, db, catalog, EVAL_TODAY)
        for layout in layouts:
            try:
                scores[layout.name][question["id"]] = _score_layout(question, reference, layout, db, catalog, model)
            except NotRecorded:
                continue
    return scores


def kind_of(item: dict) -> str:
    """ask.py çıktısındaki cevabın türü. Metinleri kod yazdığı için ayırt edilebilirler."""
    text = item["answer"]
    if item["sql"]:
        return "query"
    if text.startswith(tuple(REFUSALS.values())):
        return "refuse"
    if text in (FAILED, BLOCKED):
        return "failed"
    return "not_found" if re.search(r" için kayıtlı bir .+ bulunamadı\.", text) else "clarify"


def score_results(questions: list, db: Path, catalog: Catalog, results: Path, today: date) -> Scores:
    """Dosyada aynı kimlik ve metinle bulunmayan soru puanlanmaz."""
    items = {(item["id"], item["question"]): item for item in json.loads(results.read_text("utf-8"))}
    scores = {}
    for question in questions:
        item = items.get((question["id"], question["question"]))
        if item:
            reference = reference_rows(question, db, catalog, today)
            outcome = judge(question, reference, kind_of(item), item["rows"], item["answer"])
            scores[question["id"]] = Score(outcome, item["rows"])
    return {results.name: scores}
