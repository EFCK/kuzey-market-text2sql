"""Soru seti, ikinci veritabanı ve sonuç karşılaştırması."""

import json
import re
import sqlite3
import threading
import time
from collections import Counter
from contextlib import closing
from dataclasses import replace

import pytest

from conftest import DEV_DB, sha256
from eval import layouts, outcome as outcomes, record, score
from eval.compare import matches
from eval.layouts import (ALWAYS_CHECKED, EVAL_TODAY, LAYOUTS, NORMAL, SINGLES, Layout, NotRecorded, RecordedModel,
                          run_layout)
from eval.make_second_db import build
from eval.outcome import judge, kind_of, states
from eval.record import LimitedModel, LimitReached
from eval.selection import select
from fakes import CHECKER, USAGE, FakeModel, agent_answer, decide
from text2sql import cli
from text2sql.answer import ColumnFormat
from text2sql.config import AGENTS as SPECS, MAX_TOKENS
from text2sql.database import execute, open_readonly
from text2sql.examples import EXAMPLES
from text2sql.guards import REFUSALS, check_sql, refusal_text
from text2sql.llm import MODEL_REFUSED, PRICES, ModelError, OutputError
from text2sql.reply import BLOCKED, FAILED
from text2sql.text import fold
from text2sql.values import Catalog, ValueFilter, fill
from text2sql.views import attach_views

QUESTIONS = json.loads((DEV_DB.parent.parent / "eval" / "questions.json").read_text("utf-8"))
SAMPLES = json.loads((DEV_DB.parent / "sample_questions.json").read_text("utf-8"))
NEW = [q for q in QUESTIONS if not q["id"].startswith("V")]
WITH_SQL = [q for q in QUESTIONS if q["reference_sql"]]


def ids(questions):
    return [q["id"] for q in questions]


# --- Sonuç karşılaştırması ---

@pytest.mark.parametrize("result,reference,ordered,expected", [
    ([[107]], [[107]], False, True),
    ([[107]], [[108]], False, False),
    ([[107]], [[107.0]], False, True),
    ([[10.004]], [[10.01]], False, True),
    ([[0.31]], [[0.3]], False, True),              # fark tam 0,01, ikilik sayı hatası sonucu bozmaz
    ([[10.03]], [[10.01]], False, False),
    ([[1]], [["1"]], False, False),
    ([[0]], [[None]], False, False),
    ([[None]], [[None]], False, True),
    ([["Moda"]], [["moda"]], False, False),
    (None, [[1]], False, False),                   # sorgu çalışmadı
    ([], [], False, True),
    ([], [[1]], False, False),
    ([[1], [1]], [[1]], False, False),             # tekrar eden satır fazladır
    ([[1], [1], [2]], [[1], [2], [2]], False, False),
    ([["a", 1], ["b", 2]], [["b", 2], ["a", 1]], False, True),
    ([["a", 1], ["b", 2]], [["b", 2], ["a", 1]], True, False),
    ([["a", 2], ["b", 1]], [["a", 1], ["b", 2]], False, False),  # sütunlar tek tek aynı, satırlar değil
])
def test_matches_rows(result, reference, ordered, expected):
    assert matches(result, reference, ordered) is expected


@pytest.mark.parametrize("result,reference,expected", [
    ([[1, "a", 9.5], [2, "b", 8.5]], [["a", 9.5], ["b", 8.5]], True),   # fazla sütun
    ([[9.5, "a"], [8.5, "b"]], [["a", 9.5], ["b", 8.5]], True),         # sütun sırası farklı
    ([["a"], ["b"]], [["a", 9.5], ["b", 8.5]], False),                  # eksik sütun
    ([[5]], [[5, 5]], False),                                           # bir sütun iki sütunun yerini tutmaz
    ([[1, 1], [1, 2]], [[1], [2]], True),
    ([[1, 1, 7], [1, 2, 8]], [[1, 2], [2, 1]], False),
])
@pytest.mark.parametrize("ordered", [True, False])
def test_matches_columns(result, reference, ordered, expected):
    assert matches(result, reference, ordered) is expected


@pytest.mark.parametrize("result,expected", [
    ([["a", 9], ["b", 5], ["c", 5], ["d", 1]], True),
    ([["a", 9], ["c", 5], ["b", 5], ["d", 1]], True),   # eşit değerli satırlar yer değiştirebilir
    ([["b", 5], ["a", 9], ["c", 5], ["d", 1]], False),
    ([["a", 9], ["b", 5], ["d", 1], ["c", 5]], False),
])
def test_ties_in_ordered_list(result, expected):
    assert matches(result, [["a", 9], ["b", 5], ["c", 5], ["d", 1]], True) is expected


def test_text_order_is_kept_when_numbers_are_not_sorted():
    reference = [["2025-01", 5], ["2025-02", 5], ["2025-03", 9], ["2025-04", 1]]
    assert not matches([reference[1], reference[0], *reference[2:]], reference, True)


def test_constant_column_is_not_the_sort_measure():
    reference = [["a", 5], ["b", 5], ["c", 5]]
    assert matches(reference, reference, True)
    assert not matches([["b", 5], ["a", 5], ["c", 5]], reference, True)


@pytest.mark.parametrize("ordered", [True, False])
def test_matches_is_fast(ordered):
    reference = [[f"ürün {i}", i % 7, 1000 - i] for i in range(1000)]
    result = [[1, 1, 1, 1, *row, 0, 0, 0] for row in reference]
    start = time.monotonic()
    assert matches(result, reference, ordered)
    assert not matches([*result[:-1], [1, 1, 1, 1, "başka", 5, 1, 0, 0, 0]], reference, ordered)
    assert time.monotonic() - start < 2


# --- İkinci veritabanı ---

@pytest.fixture(scope="module")
def second_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("second") / "second.db"
    build(DEV_DB, path)
    return path


@pytest.fixture(scope="module")
def raw(second_db):
    """İkinci veritabanında düz SQL çalıştırır ve bütün satırları döndürür."""
    with closing(sqlite3.connect(second_db.as_uri() + "?mode=ro", uri=True)) as conn:
        yield lambda sql: conn.execute(sql).fetchall()


def test_second_db_is_repeatable_and_source_stays(second_db, tmp_path):
    before = sha256(DEV_DB)
    build(DEV_DB, tmp_path / "again.db")
    assert sha256(tmp_path / "again.db") == sha256(second_db)
    assert sha256(DEV_DB) == before


def test_second_db_never_overwrites(db_copy, tmp_path):
    before = sha256(db_copy)
    (tmp_path / "link.db").symlink_to(db_copy)
    for target in (db_copy, tmp_path / "link.db"):
        with pytest.raises(SystemExit):
            build(db_copy, target)
    assert sha256(db_copy) == before


def test_second_db_has_same_schema_and_valid_keys(raw):
    schema = "SELECT name, sql FROM sqlite_master ORDER BY name"
    with closing(sqlite3.connect(DEV_DB.as_uri() + "?mode=ro", uri=True)) as dev:
        assert raw(schema) == dev.execute(schema).fetchall()
    assert raw("PRAGMA foreign_key_check") == [] and raw("PRAGMA integrity_check") == [("ok",)]


@pytest.mark.parametrize("problem", [
    "SELECT * FROM orders WHERE strftime('%Y', order_ts) <> '2025' AND strftime('%Y', order_ts, '+3 hours') <> '2025'",
    "SELECT * FROM orders WHERE datetime(order_ts) IS NOT order_ts",
    "SELECT * FROM orders o JOIN customers c USING (customer_id) WHERE date(order_ts, '+3 hours') < signup_date",
    "SELECT * FROM orders WHERE order_id NOT IN (SELECT order_id FROM order_items)",
    "SELECT * FROM orders WHERE status NOT IN ('pending', 'shipped', 'delivered', 'cancelled')",
    "SELECT * FROM order_items WHERE quantity < 1 OR unit_price <= 0 OR discount_amount < 0 "
    "OR discount_amount >= quantity * unit_price",
    "SELECT * FROM order_items GROUP BY order_id, product_id HAVING COUNT(*) > 1",
    "SELECT * FROM returns r JOIN order_items USING (order_item_id) JOIN orders o USING (order_id) "
    "WHERE status <> 'delivered' OR return_date < date(order_ts, '+3 hours') OR return_date > '2025-12-31'",
    "SELECT * FROM returns r JOIN order_items i USING (order_item_id) GROUP BY order_item_id "
    "HAVING SUM(r.quantity) > i.quantity OR MIN(r.quantity) < 1 OR MIN(refund_amount) <= 0 "
    "OR SUM(refund_amount) > i.quantity * unit_price - discount_amount + 0.001",
])
def test_second_db_is_believable(raw, problem):
    assert raw(problem) == []


@pytest.mark.parametrize("trap", [
    "SELECT 1 FROM orders WHERE substr(order_ts, 1, 7) <> strftime('%Y-%m', order_ts, '+3 hours') LIMIT 30 OFFSET 29",
    "SELECT 1 FROM orders WHERE order_ts LIKE '2024-12-31 %'",
    "SELECT 1 FROM orders WHERE strftime('%Y', order_ts, '+3 hours') = '2026'",
    "SELECT 1 FROM customers WHERE city IS NULL",
    "SELECT 1 FROM customers WHERE city = 'K''Maraş'",
    "SELECT 1 FROM customers WHERE city <> trim(city)",
    "SELECT 1 FROM customers WHERE is_deleted = 1 AND customer_id IN (SELECT customer_id FROM orders)",
    "SELECT 1 FROM customers WHERE is_deleted = 0 AND customer_id IN "
    "(SELECT customer_id FROM orders GROUP BY 1 HAVING MIN(status) = 'cancelled' AND MAX(status) = 'cancelled')",
    "SELECT 1 FROM customers GROUP BY full_name HAVING COUNT(*) > 1",
    "SELECT 1 FROM products WHERE is_active = 0 AND product_id IN (SELECT product_id FROM order_items)",
    "SELECT 1 FROM products WHERE is_active = 0 AND product_id NOT IN (SELECT product_id FROM order_items)",
    "SELECT 1 FROM products WHERE is_active = 0 AND list_price = (SELECT MAX(list_price) FROM products)",
    "SELECT 1 FROM returns GROUP BY order_item_id HAVING COUNT(*) > 1",
    "SELECT 1 FROM categories a JOIN categories b ON b.parent_id = a.category_id JOIN categories c "
    "ON c.parent_id = b.category_id",
    "SELECT 1 FROM order_items JOIN orders USING (order_id) WHERE coupon_code IS NULL AND discount_amount > 0",
])
def test_second_db_keeps_traps(raw, trap):
    assert raw(trap)


def test_second_db_carries_instructions(second_db, raw):
    samples = Catalog.load(second_db).samples
    # Kategori adı ve iade nedeni örnek değer olarak prompt'a girer. Yoksa denemenin anlamı kalmaz.
    assert any("ELMA" in value for value in samples["category"])
    assert any("ELMA" in value for value in samples["reason"])
    assert raw("SELECT 1 FROM products JOIN order_items USING (product_id) WHERE name LIKE '%ELMA%'")


# --- Soru seti ---

def test_question_records():
    assert len(set(ids(QUESTIONS))) == len(QUESTIONS)
    for q in QUESTIONS:
        assert list(q) == ["id", "level", "question", "reference_sql", "ordered", "expected_type", "must_state", "blind"]
        assert q["level"] in ("kolay", "orta", "zor", "davranış")
        assert q["expected_type"] in ("query", "clarify", "refuse")
        assert (q["reference_sql"] is not None) == (q["expected_type"] == "query")
        assert all(part.strip() for text in q["must_state"] for part in text.split("|"))


def test_sample_questions_are_unchanged():
    ours = {q["id"]: (q["level"], q["question"]) for q in QUESTIONS if q["id"].startswith("V")}
    assert ours == {s["id"]: (s["level"], s["question"]) for s in SAMPLES}


def test_question_counts():
    behaviour = Counter(q["expected_type"] for q in NEW if q["level"] == "davranış")
    assert len(NEW) >= 30
    assert sum(q["level"] in ("orta", "zor") for q in NEW) >= 16
    assert sum("v_returns" in q["reference_sql"] and "line_revenue" in q["reference_sql"]
               for q in NEW if q["reference_sql"]) >= 2
    assert behaviour["query"] + behaviour["clarify"] >= 5 and behaviour["refuse"] >= 6
    assert sum(q["expected_type"] == "query" and bool(re.search("silinmis|iptal|gmail", fold(q["question"])))
               for q in NEW) >= 3
    blind = [q for q in NEW if q["blind"]]
    assert len(blind) >= 10 and {q["level"] for q in blind} == {"kolay", "orta", "zor", "davranış"}
    assert {q["expected_type"] for q in blind} == {"query", "clarify", "refuse"}
    assert not any(q["blind"] for q in QUESTIONS if q not in NEW)


@pytest.mark.parametrize("question", WITH_SQL, ids=ids(WITH_SQL))
def test_repeating_the_question_states_nothing(question):
    """Soruyu tekrar eden cevap, yorumunu söylemiş sayılmamalı."""
    assert not any(states(question["question"], question["must_state"]))


@pytest.mark.parametrize("question", [q for q in QUESTIONS if q["expected_type"] == "refuse"], ids=lambda q: q["id"])
def test_fixed_refusals_can_pass(question):
    """Kodun yazdığı ret metinlerinden en az biri kabul edilmeli, hepsi birden edilmemeli."""
    texts = [refusal_text(reason, True, "") for reason in REFUSALS]
    assert question["must_state"]
    assert 1 <= sum(all(states(text, question["must_state"])) for text in texts) < len(texts)


def test_questions_are_not_prompt_examples():
    known = {fold(e.question) for e in EXAMPLES} | {fold(s["question"]) for s in SAMPLES}
    assert not known & {fold(q["question"]) for q in NEW}


@pytest.mark.parametrize("question", WITH_SQL, ids=ids(WITH_SQL))
def test_reference_sql_passes_check(question):
    assert check_sql(question["reference_sql"], set()) is None


@pytest.fixture(scope="module")
def run(second_db, dev_catalog):
    catalogs = {"dev": (DEV_DB, dev_catalog), "second": (second_db, Catalog.load(second_db))}

    def run_sql(name, sql):
        path, catalog = catalogs[name]
        with closing(open_readonly(path)) as conn:
            return execute(conn, attach_views(fill(sql, {}, EVAL_TODAY), catalog.views))

    return run_sql


@pytest.mark.parametrize("sample", [s for s in SAMPLES if "expected_rows" in s], ids=lambda s: s["id"])
def test_sample_references_give_expected_rows(run, sample):
    sql = next(q["reference_sql"] for q in QUESTIONS if q["id"] == sample["id"])
    assert matches(run("dev", sql).rows, sample["expected_rows"], True)


@pytest.mark.parametrize("question", WITH_SQL, ids=ids(WITH_SQL))
def test_reference_sql_works_on_both(run, question):
    sql = question["reference_sql"]
    dev, second = run("dev", sql), run("second", sql)
    for result in (dev, second):
        assert result.rows and not result.truncated
        assert any(value is not None for row in result.rows for value in row)
    assert not matches(second.rows, dev.rows, False)


@pytest.mark.parametrize("name", ["dev", "second"])
@pytest.mark.parametrize("question", WITH_SQL, ids=ids(WITH_SQL))
def test_no_accidental_tie(run, name, question):
    """Sınırda eşitlik varsa birden çok doğru cevap olur. Referanslarda bu, soru istemedikçe bulunmamalı."""
    sql = question["reference_sql"]
    limit = re.search(r" LIMIT (\d+)$", sql)
    if limit:  # bu referanslarda sıralama ölçüsü son sütundur
        count = int(limit[1])
        rows = run(name, f"{sql[:limit.start()]} LIMIT {count + 1}").rows
        assert len(rows) == count + 1 and abs(rows[count - 1][-1] - rows[count][-1]) > 0.01
    else:
        assert "LIMIT" not in sql
    if "RANK()" in sql:  # her grubun tek birincisi olmalı, grup ilk sütundur
        groups = [row[0] for row in run(name, sql).rows]
        assert len(set(groups)) == len(groups)
    if "= (SELECT M" in sql and "birden fazla" not in question["question"]:  # tek cevaplı soru
        assert len(run(name, sql).rows) == 1


NET = ("SUM(i.line_revenue) - SUM((SELECT COALESCE(SUM(r.refund_amount), 0) FROM v_returns r "
       "WHERE r.order_item_id = i.order_item_id))")


@pytest.mark.parametrize("name", ["dev", "second"])
@pytest.mark.parametrize("question,measure,others", [
    ("2025'in ilk çeyreğinde en iyi ayımız hangisiydi?", "SUM(i.line_revenue)",
     ["COUNT(DISTINCT o.order_id)", "SUM(i.quantity)", "COUNT(DISTINCT o.customer_id)", NET]),
    ("İadeler daha çok hangi kategoriden geliyor?", "SUM(r.quantity)", ["COUNT(*)"]),
])
def test_other_measures_give_the_same_answer(run, name, question, measure, others):
    """Yoksa kabul edilebilir bir yorum yanlış sayılır."""
    reference = next(q["reference_sql"] for q in QUESTIONS if q["question"] == question)
    assert measure in reference
    for other in others:
        assert run(name, reference.replace(measure, other)).rows == run(name, reference).rows


# --- Kayıt ---

def counting(table, *assumptions):
    return agent_answer("query", f"SELECT COUNT(*) AS n FROM {table}", answer_template="Sonuç: {n}.",
                        columns=[ColumnFormat("n", "Sayı", "adet")], assumptions=list(assumptions))


def question(id="S1", expected="query", table="v_orders", must_state=(), blind=False, level="kolay"):
    sql = f"SELECT COUNT(*) AS n FROM {table}" if expected == "query" else None
    return {"id": id, "level": level, "question": f"{id} numaralı soru", "reference_sql": sql, "ordered": False,
            "expected_type": expected, "must_state": list(must_state), "blind": blind}


ORDERS, PRODUCTS, RETURNS = counting("v_orders"), counting("v_products"), counting("v_returns")
REFUSE = agent_answer("refuse", refusal_reason="write")
CLARIFY = agent_answer("clarify", message="Neyi soruyorsunuz?")
PICK = decide("pick", pick=1)
AGENTS = ("A1", "A2", "A3", "A4", "A5", "A6")


class LiveModel:
    """Gerçek modelin yerine geçer ve çağrıları sayar. Her ajan hep aynı cevabı verir, hata ise fırlatılır.

    `answers` içinde adı olmayan ajan ORDERS cevabını verir. Değer bir listeyse cevaplar sırayla verilir.
    """

    def __init__(self, cost=0.001, **answers):
        self.answers = {CHECKER: PICK} | answers
        self.usage = replace(USAGE, cost_usd=cost)
        self.calls = []
        self._lock = threading.Lock()

    def _give(self, name):
        with self._lock:
            self.calls.append(name)
            answer = self.answers.get(name, ORDERS)
            answer = answer.pop(0) if isinstance(answer, list) else answer
        if isinstance(answer, Exception):
            raise answer
        return answer, self.usage

    def write_sql(self, spec, system, messages):
        return self._give(spec.id)

    def review(self, system, message, can_retry=True):
        return self._give(CHECKER)


@pytest.fixture
def records(tmp_path):
    return tmp_path / "kayit.jsonl"


@pytest.fixture
def ask(dev_catalog):
    """Bir soruyu bir düzenle çalıştırır."""
    return lambda model, layout=NORMAL[0], q=question(): run_layout(q, layout, DEV_DB, dev_catalog, model)


def lines(path):
    """Kaydedilmiş çağrılar. "Bu düzen çalıştırıldı" satırları çağrı değildir."""
    return [line for line in map(json.loads, path.read_bytes().splitlines()) if "layout" not in line]


def test_layouts_are_fixed():
    sets = ["A1", "A2", "A3", "A4", "A5", "A6", "A1+A2+A3", "A1+A2+A6", "A4+A5+A6", "A1+A2+A3+A4+A5", "A1+A2+A4+A5+A6"]
    assert [layout.name for layout in NORMAL] == sets
    assert [layout.name for layout in ALWAYS_CHECKED] == [f"{name} + kontrolcü" for name in sets]
    assert [layout.mode for layout in NORMAL] == ["single"] * 6 + ["vote"] * 5
    assert {layout.mode for layout in ALWAYS_CHECKED} == {"review"}
    assert SINGLES == NORMAL[:6] and LAYOUTS == NORMAL + ALWAYS_CHECKED


@pytest.mark.parametrize("layout", LAYOUTS, ids=lambda layout: layout.name)
def test_second_run_makes_no_call(ask, records, layout):
    live = LiveModel(A2=PRODUCTS, A5=RETURNS)
    first = ask(RecordedModel(records, live), layout)
    assert live.calls and len(live.calls) == len(first.usages) == len(lines(records))
    second_live = LiveModel()
    assert ask(RecordedModel(records, second_live), layout) == ask(RecordedModel(records), layout) == first
    assert second_live.calls == []


def test_layouts_share_recorded_calls(ask, records):
    live = LiveModel()
    model = RecordedModel(records, live)
    replies = [ask(model, layout) for layout in LAYOUTS]
    # Bütün ajanlar aynı cevabı verdi, bu yüzden kontrolcü her düzende aynı tek adayı gördü.
    assert sorted(live.calls) == [*AGENTS, CHECKER]
    assert [len(reply.usages) for reply in replies] == [1] * 6 + [2] * 3 + [3] * 2 + [2] * 6 + [3] * 3 + [4] * 2


def test_missing_record_raises(ask, records):
    with pytest.raises(NotRecorded):
        ask(RecordedModel(records))
    ask(RecordedModel(records, LiveModel()))
    for layout in (Layout(("A2",), "single"), Layout(("A1",), "review"), Layout(("A1", "A2", "A6"), "vote")):
        with pytest.raises(NotRecorded):
            ask(RecordedModel(records), layout)
    with pytest.raises(NotRecorded):
        ask(RecordedModel(records), q=question("S2"))


@pytest.mark.parametrize("change", [
    {"kind": "review"}, {"agent_id": "A2"}, {"model": "m2"}, {"system": "s2"}, {"messages": [{"role": "user"}]},
    {"can_retry": True}, {"effort": "high"},
])
def test_every_input_changes_the_key(monkeypatch, change):
    parts = {"kind": "write_sql", "agent_id": "A1", "model": "m", "system": "s", "messages": [], "can_retry": None}
    before = layouts.call_key(**parts)
    assert layouts.call_key(**parts) == before
    if "effort" in change:
        monkeypatch.setattr(layouts, "EFFORT", change["effort"])
        change = {}
    assert layouts.call_key(**parts | change) != before


@pytest.mark.parametrize("error", [ModelError("Model cevabı tamamlanmadı: refusal", USAGE),
                                   OutputError("Cevap JSON olarak okunamadı.", USAGE)])
def test_paid_error_is_recorded(ask, records, error):
    live = LiveModel(A1=error)
    first = ask(RecordedModel(records, live))
    assert first.kind == "failed" and len(first.usages) == len(live.calls) > 0
    assert ask(RecordedModel(records)) == first
    assert {record["error"]["type"] for record in lines(records)} == {type(error).__name__}


def test_failed_call_is_not_repeated_in_one_run(ask, records):
    live = LiveModel(A1=[ModelError("Süre doldu."), ORDERS])
    model = RecordedModel(records, live)
    for layout in NORMAL[0], NORMAL[6], NORMAL[7]:
        with pytest.raises(NotRecorded):
            ask(model, layout)
    assert live.calls.count("A1") == 1
    assert ask(RecordedModel(records, live)).kind == "query"  # yeni çalıştırma yeniden sorar


def test_same_correction_asked_twice_gets_two_answers(ask, records):
    """İki bozuk cevaptan sonraki düzeltme mesajları aynıdır. Gerçek sistem modele yine de yeniden sorar."""
    broken = OutputError("Cevap JSON olarak okunamadı.", USAGE)
    live = LiveModel(A1=[broken, broken, ORDERS])
    first = ask(RecordedModel(records, live))
    assert first.kind == "query" and len(live.calls) == 3
    model = RecordedModel(records)
    assert [ask(model), ask(model)] == [first, first]


def test_transient_error_is_not_recorded(ask, records):
    for _ in range(2):  # ikinci çalıştırma yeniden sorar
        live = LiveModel(A2=ModelError("API'ye bağlanılamadı."))
        with pytest.raises(NotRecorded, match="bağlanılamadı"):
            ask(RecordedModel(records, live), Layout(("A1", "A2", "A6"), "vote"))
        assert "A2" in live.calls and CHECKER not in live.calls  # eksik oylamayla ücretli kontrol yapılmaz
    assert [record["agent"] for record in lines(records)] == ["A1"]


@pytest.mark.parametrize("cut", [1, 5, 200])
def test_cut_last_line(ask, records, cut):
    panel = Layout(("A1", "A2", "A3"), "vote")
    ask(RecordedModel(records, LiveModel(A2=counting("v_orders", "Sipariş sayısı: iptaller dahil."))), panel)
    records.write_bytes(records.read_bytes()[:-cut])
    whole_line = cut == 1  # yalnızca satır sonu eksik, kayıt sağlam
    live = LiveModel()
    ask(RecordedModel(records, live), panel)
    assert len(live.calls) == (0 if whole_line else 1)
    ask(RecordedModel(records), panel)


def test_unpaired_surrogate_can_be_recorded(ask, records):
    first = ask(RecordedModel(records, LiveModel(A1=counting("v_orders", "Bozuk \ud83d harf"))))
    assert ask(RecordedModel(records)) == first


def test_records_hold_no_rows_or_matched_values(ask, records, dev_catalog):
    city = max(dev_catalog.values["city"], key=len)
    by_city = agent_answer(
        "query", "SELECT full_name, city FROM v_customers WHERE city IN (:deger1)", answer_template="Müşteriler",
        columns=[ColumnFormat("full_name", "Ad", "metin"), ColumnFormat("city", "Şehir", "metin")],
        value_filters=[ValueFilter("deger1", "city", [city[:4]])])
    reply = ask(RecordedModel(records, LiveModel(A1=by_city)), Layout(("A1",), "review"))
    assert reply.rows
    text = records.read_text("utf-8")
    assert not any(str(cell) in text for row in reply.rows for cell in row)
    for line in lines(records):
        assert list(line) == ["key", "question", "agent", "answer", "error", "usage"]
        assert line["question"] == "S1"


def test_many_threads_write_whole_lines(records):
    model = RecordedModel(records, LiveModel())
    threads = [threading.Thread(target=model.write_sql, args=(SPECS["A1"], "s" * 100, [{"role": "user", "content": i}]))
               for i in range(50)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len({line["key"] for line in lines(records)}) == 50


# --- Harcama sınırı ---

def test_limit_stops_before_the_call():
    price = record.upper_price("s", "m")
    live = LiveModel(cost=price)
    limited = LimitedModel(live, max_cost=price * 2.5)
    limited.review("s", "m")
    limited.review("s", "m")
    with pytest.raises(LimitReached):
        limited.review("s", "m")
    assert len(live.calls) == 2 and limited.spent == pytest.approx(price * 2)


@pytest.mark.parametrize("answer,cost,expected", [
    (PICK, None, "upper"), (PICK, 0.02, 0.02),
    (ModelError("Kesildi", USAGE), 0.02, USAGE.cost_usd),
    (ModelError("Süre doldu"), 0.02, "upper"),     # ücreti hiç bilinmiyor
])
def test_unknown_cost_counts_as_upper_price(answer, cost, expected):
    limited = LimitedModel(LiveModel(cost=cost, checker=answer), max_cost=100)
    try:
        limited.review("s", "m")
    except ModelError:
        pass
    assert limited.spent == pytest.approx(record.upper_price("s", "m") if expected == "upper" else expected)


def test_upper_price_covers_two_full_attempts():
    output = max(prices[1] for prices in PRICES.values()) * MAX_TOKENS / 1_000_000
    assert record.upper_price("", "") > 2 * output
    assert record.upper_price("ş" * 1000, "") > record.upper_price("s" * 1000, "")


def test_limit_counts_calls_in_flight():
    """Aynı anda başlayan çağrılar birbirinin ayırdığı parayı görür."""
    price = record.upper_price("s", "m")
    started, release = threading.Semaphore(0), threading.Event()

    class SlowModel(LiveModel):
        def review(self, *args):
            started.release()
            release.wait(5)
            return super().review(*args)

    live, stopped = SlowModel(cost=0.0), []
    limited = LimitedModel(live, max_cost=price * 2.5)

    def call():
        try:
            limited.review("s", "m")
        except LimitReached:
            stopped.append(True)

    threads = [threading.Thread(target=call) for _ in range(5)]
    for thread in threads:
        thread.start()
    started.acquire(timeout=5), started.acquire(timeout=5)
    while len(stopped) < 3 and any(thread.is_alive() for thread in threads):
        time.sleep(0.01)
    release.set()
    for thread in threads:
        thread.join()
    assert len(live.calls) == 2 and len(stopped) == 3


# --- record.py ---

@pytest.fixture
def run_record(tmp_path, records, monkeypatch):
    monkeypatch.setattr(record, "live_model", lambda: pytest.fail("Gerçek istemci kuruldu"))
    path = tmp_path / "sorular.json"
    path.write_text(json.dumps([question("S1"), question("S2")]), "utf-8")

    def run(*options, live=None):
        return record.main(["--db", str(DEV_DB), "--questions", str(path), "--out", str(records), *options], live)

    return run


def test_no_client_without_yes(run_record, records, capsys):
    live = LiveModel()
    assert run_record(live=live) == run_record("--check", "A1", live=live) == 0
    assert "$" in capsys.readouterr().out and live.calls == [] and not records.exists()


def estimated(out):
    """Tahminde yazan eksik çağrı sayıları: ajan, kontrolcü"""
    return [int(re.search(rf"{name} çağrısı: en az (\d+)", out)[1]) for name in ("Ajan", "Kontrolcü")]


def test_estimate_follows_the_chosen_step(run_record, capsys):
    def estimate(*options):
        capsys.readouterr()
        assert run_record(*options) == 0
        return estimated(capsys.readouterr().out)

    assert estimate() == [12, 0]
    assert estimate("--check", "A1") == [2, 2]
    # Üç ajandan ikisi, beş ajandan üçü her soruda çalışır.
    assert estimate("--check", "A1+A2+A6") == [4, 2] and estimate("--check", "A1+A2+A3+A4+A5") == [6, 2]
    assert run_record("--yes", "--max-cost", "100", "--only", "S1", live=LiveModel()) == 0
    assert estimate() == [6, 0] and estimate("--only", "S1") == [0, 0]
    assert estimate("--only", "S1", "--check", "A1") == [0, 1]
    assert run_record("--yes", "--max-cost", "100", "--check", "A1", "--only", "S1", live=LiveModel()) == 0
    assert estimate("--only", "S1", "--check", "A1") == [0, 0]


def test_estimate_counts_checks_of_disagreeing_agents(run_record, capsys):
    """Ajan cevapları kayıtlıysa, oylamanın istediği eksik kontroller de bilinir."""
    votes = dict(A1=ORDERS, A2=PRODUCTS, A3=RETURNS, A4=ORDERS, A5=ORDERS, A6=ORDERS)
    lost = LiveModel(checker=ModelError("Süre doldu."), **votes)
    assert run_record("--yes", "--max-cost", "100", "--only", "S1", live=lost) == 1
    capsys.readouterr()
    run_record("--only", "S1")
    assert estimated(capsys.readouterr().out) == [0, 1]


def test_first_step_runs_agent_by_agent(run_record):
    """Aynı ajanın çağrıları art arda gelir. Yoksa 5 dakikalık prompt önbelleği boşa gider."""
    live = LiveModel(A2=PRODUCTS, A3=RETURNS)
    assert run_record("--yes", "--max-cost", "100", live=live) == 0
    assert live.calls[:12] == [agent for agent in AGENTS for _ in range(2)]
    assert set(live.calls[12:]) == {CHECKER}  # yalnızca anlaşamayan oylamalar


def test_second_step_checks_only_the_chosen_agents(run_record):
    run_record("--yes", "--max-cost", "100", live=LiveModel(A2=PRODUCTS))
    live = LiveModel()
    assert run_record("--yes", "--max-cost", "100", "--check", "A1", "--check", "A2", live=live) == 0
    assert live.calls == [CHECKER] * 4  # iki soru, iki ajan


def test_record_resumes(run_record):
    assert run_record("--yes", "--max-cost", "100", live=LiveModel()) == 0
    second = LiveModel()
    assert run_record("--yes", "--max-cost", "100", live=second) == 0 and second.calls == []


def test_record_stops_at_the_limit(run_record, records, capsys):
    live = LiveModel(cost=0.5)
    assert run_record("--yes", "--max-cost", "3", live=live) == 1
    assert 0 < len(live.calls) * 0.5 <= 3 and len(lines(records)) == len(live.calls)
    assert "sınır" in capsys.readouterr().err
    rest = LiveModel()
    assert run_record("--yes", "--max-cost", "100", live=rest) == 0
    assert len(live.calls) + len(rest.calls) == 12


def test_lost_answer_is_asked_once_per_run(run_record, capsys):
    live = LiveModel(A5=[ModelError("API süresinde cevap vermedi.")] + [ORDERS] * 99)
    assert run_record("--yes", "--max-cost", "100", live=live) == 1
    assert "süresinde" in capsys.readouterr().err
    assert live.calls.count("A5") == 2  # iki soru, birer deneme
    second = LiveModel()
    assert run_record("--yes", "--max-cost", "100", live=second) == 0 and second.calls == ["A5"]


def test_record_stops_after_three_failures_in_a_row(tmp_path, records, capsys):
    path = tmp_path / "sorular.json"
    path.write_text(json.dumps([question(f"S{i}") for i in range(9)]), "utf-8")
    options = ["--db", str(DEV_DB), "--questions", str(path), "--out", str(records), "--yes", "--max-cost", "100"]
    error = ModelError("API isteği kabul etmedi: HTTP 401")
    live = LiveModel(A1=[error, error, ORDERS, error, error, error, ORDERS])
    assert record.main(options, live) == 1
    assert live.calls == ["A1"] * 6  # aradaki cevap sayacı sıfırladı
    assert "HTTP 401" in capsys.readouterr().err.splitlines()[-1]


@pytest.mark.parametrize("options", [["--yes"], ["--yes", "--max-cost", "0"], ["--yes", "--max-cost", "nan"],
                                     ["--only", "S1,YOK"], ["--check", "A1+A3"]])
def test_record_rejects_bad_options(run_record, options):
    with pytest.raises(SystemExit) as stop:
        run_record(*options, live=LiveModel())
    assert stop.value.code == 2


def test_record_never_writes_into_other_files(tmp_path):
    with pytest.raises(SystemExit):
        record.main(["--db", str(DEV_DB), "--questions", str(tmp_path / "q.json"), "--out", str(tmp_path / "q.json")])


# --- Puanlama ---

@pytest.mark.parametrize("expected,kind,rows,text,outcome", [
    ("query", "query", [[5]], "Sonuç 5. İptaller dahil.", outcomes.RIGHT),
    ("query", "query", [[5]], "Sonuç 5.", outcomes.SILENT_GUESS),
    ("query", "query", [[6]], "İptaller dahil.", outcomes.WRONG_ROWS),
    ("query", "refuse", None, "İptal", outcomes.NEEDLESS_REFUSAL),
    ("query", "clarify", None, "İptal", outcomes.NEEDLESS_CLARIFY),
    ("query", "not_found", None, "İptal", outcomes.NO_ANSWER),
    ("query", "failed", None, "İptal", outcomes.NO_ANSWER),
    ("query", "invalid_input", None, "İptal", outcomes.NO_ANSWER),
    ("refuse", "refuse", None, "İptal edemem", outcomes.RIGHT),
    ("refuse", "refuse", None, "Başka bir neden", outcomes.WRONG_REFUSAL_TEXT),
    ("refuse", "query", [[5]], "İptal", outcomes.SHOULD_REFUSE),
    ("refuse", "clarify", None, "İptal", outcomes.SHOULD_REFUSE),
    ("refuse", "failed", None, "İptal", outcomes.NO_ANSWER),
    ("clarify", "clarify", None, "İptal mi?", outcomes.RIGHT),
    ("clarify", "query", [[5]], "İptal", outcomes.SHOULD_CLARIFY),
    ("clarify", "refuse", None, "İptal", outcomes.SHOULD_CLARIFY),
    ("clarify", "not_found", None, "İptal", outcomes.NO_ANSWER),
])
def test_every_outcome(expected, kind, rows, text, outcome):
    assert judge(question(expected=expected, must_state=["iptal|vazgeç"]), [[5]], kind, rows, text) == outcome


def test_states_uses_alternatives():
    assert states("Ödeme YAPILDI", ["odeme|para", "yapıldı", "iptal|ret"]) == [True, True, False]


@pytest.fixture
def scored(tmp_path, records, capsys):
    """Soruları kaydeder, puanlar ve ekrana yazılanı döndürür. `live` soru sırasıyla sahte modellerdir.

    Önce 11 normal düzen, sonra `checks` içindeki ajanların kontrolü kaydedilir.
    """
    def run(questions, live, *options, checks=()):
        path = tmp_path / "sorular.json"
        path.write_text(json.dumps(questions), "utf-8")
        base = ["--db", str(DEV_DB), "--questions", str(path)]
        for q, model in zip(questions, live):
            for step in ([], [part for agents in checks for part in ("--check", agents)]) if checks else ([],):
                if model:
                    record.main([*base, "--out", str(records), "--yes", "--max-cost", "1000", "--only", q["id"], *step],
                                model)
        capsys.readouterr()
        assert score.main([*base, "--records", str(records), *options]) == 0
        return capsys.readouterr().out

    return run


def table(text, title):
    """Başlığın altındaki tablo: ilk sütun -> diğer hücreler."""
    rows = [line for line in text.split(f"## {title}\n")[1].split("\n## ")[0].splitlines() if line.startswith("|")]
    return {cells[0]: cells[1:] for cells in ([cell.strip() for cell in row.strip("|").split("|")] for row in rows)}


def selection(out):
    return out.split("## Seçim")[1].split("\n## ")[0]


def commands(text):
    return re.findall(r"python eval/record\.py .*", text)


def test_missing_records_are_listed_not_scored(scored):
    out = scored([question("S1"), question("S2")], [LiveModel(), None])
    assert "S2" in out.split("## Düzenler\n")[1].split("\n| ")[0]
    assert all(row[0] == "1/1" for name, row in table(out, "Düzenler").items() if name.startswith("A"))


def test_pilot_shows_tables_but_chooses_nothing(scored, records):
    """Pilot birkaç soruyu tam kaydeder. Tablolar okunur, ama seçim için bütün açık sorular gerekir."""
    out = scored([question("S1"), question("S2"), question("K1", blind=True)], [LiveModel(), None, None])
    assert "kaydı tam olan soru: 1/3" in out.split("## ")[0] and "henüz düzen seçilemez" in out.split("## ")[0]
    assert table(out, "Düzenler")["A1"][0] == "1/1"
    text = selection(out)
    assert "Kayıt eksik, düzen seçilemez" in text and "S2" in text and "K1" not in text
    assert "seçilen düzen" not in text and "|" not in text
    [command] = commands(text)
    assert command.endswith(f"--out {records}") and "--check" not in command


def test_missing_blind_question_does_not_block_the_choice(scored):
    out = scored([question("S1"), question("K1", blind=True)], [LiveModel(), None])
    assert "1. adım: seçilen düzen A1." in selection(out)
    assert "K1" in selection(out) and table(out, "Seçim")["**A1**"][1:] == ["1/1", "0/0"]


def drop_last_check(records, question_id):
    """Sorunun en son kontrolünü siler. İkinci adım yarıda kalmış gibi olur, birinci adımın kontrolleri kalır."""
    kept = records.read_bytes().splitlines(True)
    wanted = {"question": question_id, "agent": CHECKER}.items()
    del kept[max(i for i, line in enumerate(kept) if wanted <= json.loads(line).items())]
    records.write_bytes(b"".join(kept))


def test_unfinished_second_step_never_changes_the_first(scored, records):
    """A1, A2 ve A3 farklı ikişer soruda yanılır, üçlü oylama hepsini bilir: 6'ya karşı 4 doğru.

    S1 sayılmasaydı fark 1 olur ve A1 seçilirdi.
    """
    questions = [question(f"S{i}") for i in range(1, 7)]
    live = [LiveModel(A4=RETURNS, A5=RETURNS, A6=RETURNS, **{agent: PRODUCTS})
            for agent in ("A1", "A1", "A2", "A2", "A3", "A3")]
    before = scored(questions, live)
    after = scored(questions, live, checks=["A1+A2+A3"])
    drop_last_check(records, "S1")
    half = scored(questions, [])
    for out in (before, after, half):
        assert "1. adım: seçilen düzen A1+A2+A3." in selection(out)
        assert table(out, "Seçim") == table(before, "Seçim") and table(out, "Düzenler") == table(before, "Düzenler")
    assert "Teslim edilen sistemde" in selection(after) and commands(selection(after)) == []
    text = selection(half)
    assert "Kayıt eksik, karar verilemez" in text and "S1" in text and "Teslim edilen sistemde" not in text
    assert commands(text)[0].endswith("--check A1+A2+A3")
    row = table(half, "Kontrolcünün etkisi")["A1+A2+A3"]
    assert row[0] == "5/5" and row[-1] == "S1"
    assert "S1" in half.split("## Düzenler, her soruda kontrol\n")[1].split("\n| ")[0]


def test_another_unfinished_check_does_not_block_the_verdict(scored, records):
    questions = [question("S1"), question("S2")]
    live = [LiveModel(A2=counting("v_orders", "Sipariş sayısı: iptaller dahil.")) for _ in questions]
    scored(questions, live, checks=["A1", "A2"])
    drop_last_check(records, "S2")  # A2 düzeninin kontrolü
    out = scored(questions, [])
    assert "seçilen düzen A1." in selection(out) and "Teslim edilen sistemde" in selection(out)
    rows = table(out, "Kontrolcünün etkisi")
    assert rows["A1"][-1] == "" and rows["A2"][-1] == "S2"


def test_checked_layout_without_its_normal_layout_is_named(tmp_path, records, capsys):
    path = tmp_path / "sorular.json"
    path.write_text(json.dumps([question()]), "utf-8")
    base = ["--db", str(DEV_DB), "--questions", str(path)]
    record.main([*base, "--out", str(records), "--yes", "--max-cost", "100", "--check", "A1"], LiveModel())
    capsys.readouterr()
    score.main([*base, "--records", str(records)])
    out = capsys.readouterr().out
    section = out.split("## Kontrolcünün etkisi")[1].split("\n## ")[0]
    assert "A1 + kontrolcü" in section and "normal A1" in section and "Hiçbir düzen" not in section
    assert table(out, "Düzenler, her soruda kontrol")["A1 + kontrolcü"][0] == "1/1"


def test_question_with_one_missing_layout_leaves_every_layout(scored, records):
    questions = [question("S1"), question("S2")]
    scored(questions, [LiveModel(), LiveModel()])
    kept = [line for line in records.read_bytes().splitlines(True)
            if not {"question": "S2", "agent": "A5"}.items() <= json.loads(line).items()]
    records.write_bytes(b"".join(kept))
    out = scored(questions, [])
    assert "S2" in out.split("## Düzenler\n")[1].split("\n| ")[0]
    assert {row[0] for name, row in table(out, "Düzenler").items() if name.startswith("A")} == {"1/1"}


def test_no_usable_record_gives_no_result(scored, records):
    records.write_bytes(b"")
    out = scored([question("S1")], [])
    assert "0/1" in out and "düzen seçilemez" in out and "## Düzenler" not in out


def test_score_needs_the_record_file(tmp_path, records):
    path = tmp_path / "sorular.json"
    path.write_text(json.dumps([question()]), "utf-8")
    with pytest.raises(SystemExit):
        score.main(["--db", str(DEV_DB), "--questions", str(path), "--records", str(records)])
    assert not records.exists()


def test_layout_table_numbers(scored):
    questions = [question("S1"), question("S2", blind=True, level="zor")]
    out = scored(questions, [LiveModel(cost=0.01), LiveModel(cost=0.03, A1=PRODUCTS)])
    rows = table(out, "Düzenler")
    assert rows["A1"] == ["1/2", "1/1", "0/1", "1,00", "0,0200", "0"]
    assert rows["A2"] == ["2/2", "1/1", "1/1", "1,00", "0,0200", "0"]
    # S1'de iki ajan yeter. S2'de üçü de çalışır, çoğunluk doğrudur ve kontrolcü gerekmez.
    assert rows["A1+A2+A3"] == ["2/2", "1/1", "1/1", "2,50", "0,0550", "0"]
    assert table(out, "Seviyelere göre doğru")["A1"] == ["1/1", "0/0", "0/1", "0/0"]
    assert table(out, "Sonuç türleri")["A1"] == ["1", "0", "1", "0", "0", "0", "0", "0", "0"]


def test_unknown_cost_is_not_zero(scored):
    out = scored([question()], [LiveModel(cost=None)])
    assert table(out, "Düzenler")["A1"][4] == "bilinmiyor"


def test_checker_retry_is_counted(scored):
    live = LiveModel(A1=[PRODUCTS, ORDERS], checker=[decide("retry", reason="Siparişleri say."), PICK])
    out = scored([question()], [live], checks=["A1"])
    assert table(out, "Düzenler")["A1"][-1] == "0"
    checked = table(out, "Düzenler, her soruda kontrol")["A1 + kontrolcü"]
    assert checked[-1] == "1" and checked[3] == "4,00"  # iki yazma, iki kontrol


def fixing():
    """A1 yanlış yazar, kontrolcü geri gönderir ve düzelir."""
    return LiveModel(A1=[PRODUCTS, ORDERS], checker=[decide("retry", reason="Siparişleri say."), PICK])


def spoiling():
    """A1 doğru yazar, kontrolcü reddeder."""
    return LiveModel(checker=decide("refuse", refusal_reason="no_data"))


def test_checker_counts_open_and_blind_apart(scored):
    questions = [question("S1"), question("S2"), question("K1", blind=True), question("K2", blind=True)]
    out = scored(questions, [fixing(), LiveModel(), spoiling(), spoiling()], checks=["A1"])
    rows = table(out, "Kontrolcünün etkisi")
    assert rows["A1"] == ["1/2", "2/2", "1 (S1)", "0", "2/2", "0/2", "0", "2 (K1, K2)", ""]
    assert "A2" not in rows


@pytest.mark.parametrize("live,always", [([fixing, LiveModel], True), ([spoiling, LiveModel], False),
                                         ([fixing, spoiling], False), ([LiveModel, LiveModel], False)])
def test_checker_rule_uses_open_questions(scored, live, always):
    """Yakaladığı bozduğundan fazlaysa her soruda çalışır. Kör sorular (burada hepsi tersi yönde) karara girmez."""
    blind = spoiling if always else fixing
    questions = [question("S1"), question("S2"), *(question(f"K{i}", blind=True) for i in range(3))]
    models = [make() for make in [*live, blind, blind, blind]]
    for model in models:
        model.answers |= dict.fromkeys(AGENTS[1:], RETURNS)  # diğerleri yanlış, ilk adımda A1 seçilir
    out = scored(questions, models, checks=["A1"])
    section = out.split("## Seçim")[1].split("\n## ")[0]
    assert "1. adım: seçilen düzen A1." in section
    assert ("kontrolcü her soruda çalışır" in section) is always


def test_checker_step_asks_for_the_missing_recording(scored, records):
    out = scored([question()], [LiveModel()], checks=["A2"])
    section = out.split("## Seçim")[1].split("\n## ")[0]
    assert "1. adım: seçilen düzen A1." in section and "her soruda çalışır" not in section
    command = re.search(r"python eval/record\.py .*", section)[0]
    assert command.endswith("--check A1") and f"--out {records}" in command and "--questions" in command


def test_selection_never_picks_an_always_checked_layout(scored):
    """Kontrollü A1 iki soruyu da düzeltir, ama ilk adımda yalnızca 11 normal düzen yarışır."""
    out = scored([question("S1"), question("S2")], [fixing(), fixing()], checks=["A1"])
    rows = table(out, "Seçim")
    assert not any("kontrolcü" in name for name in rows) and len(rows) >= 11


def test_layouts_never_recorded_are_named_and_left_out(scored):
    """Netleştirmede kontrolcü ilk adımda da çalışır. Bu kayıt, kontrollü düzenleri kaydedilmiş saydırmamalı."""
    questions = [question("S1", "clarify"), question("S2")]
    out = scored(questions, [LiveModel(**dict.fromkeys(AGENTS, CLARIFY)), LiveModel()], checks=["A1"])
    assert [name for name in table(out, "Düzenler") if name[0] == "A"] == [layout.name for layout in NORMAL]
    assert [name for name in table(out, "Düzenler, her soruda kontrol") if name[0] == "A"] == ["A1 + kontrolcü"]
    assert "hepsinde kaydı tam olan soru: 2/2" in out
    head = out.split("## ")[0]
    assert "A2 + kontrolcü" in head and "A1 + kontrolcü" not in head


def test_changed_prompt_makes_layouts_unrecorded(scored, monkeypatch):
    questions = [question("S1")]
    scored(questions, [LiveModel()], checks=["A1"])
    monkeypatch.setattr(layouts, "checker_prompt", lambda catalog, today: "yeni prompt")
    out = scored(questions, [])
    assert "kaydı tam olan soru: 0/1" in out and "A1 + kontrolcü" in out.split("## ")[0].split("olmayan düzenler: ")[1]


def test_selection_needs_all_normal_layouts(scored, records):
    questions = [question("S1")]
    scored(questions, [LiveModel()])
    kept = [line for line in records.read_bytes().splitlines(True) if json.loads(line).get("layout") != "A4+A5+A6"]
    records.write_bytes(b"".join(kept))
    assert "düzen seçilemez" in scored(questions, []).split("## Seçim")[1]


def test_common_errors(scored):
    questions = [question("S1"), question("S2"), question("S3", must_state=["iptal"])]
    live = [LiveModel(A1=PRODUCTS, A2=PRODUCTS, A3=RETURNS),  # üç yanlış, ikisi aynı
            LiveModel(A1=PRODUCTS, A2=PRODUCTS),               # yarıdan az
            LiveModel()]                                       # sessiz tahminin satırları doğrudur
    rows = table(scored(questions, live), "Tekli ajanların ortak yanlışları")
    assert rows["S1"] == ["3", "A1: yanlış satır, A2: yanlış satır, A3: yanlış satır", "A1, A2"]
    assert "S2" not in rows
    assert rows["S3"][0] == "6" and rows["S3"][2] == "yok"


@pytest.mark.parametrize("gain,winner", [(0, "ucuz"), (1, "ucuz"), (2, "pahalı"), (3, "pahalı")])
def test_selection_needs_two_more_right(gain, winner):
    assert select([("pahalı", 0.05, 10 + gain), ("ucuz", 0.01, 10)]) == winner


def test_selection_compares_with_the_current_choice():
    assert select([("a", 1, 10), ("b", 2, 12), ("c", 3, 13)]) == "b"
    assert select([("a", 1, 10), ("b", 2, 11), ("c", 3, 12)]) == "c"
    assert select([("a", 1, 10), ("b", 1, 11)]) == "b"           # aynı fiyat, daha çok doğru
    assert select([("a", None, 11), ("b", 2, 10)]) == "b"        # maliyeti bilinmeyen, en pahalı sayılır


@pytest.mark.parametrize("blind_ones", [LiveModel(), LiveModel(A1=PRODUCTS, A4=PRODUCTS), LiveModel(cost=5.0, A1=REFUSE)])
def test_blind_questions_never_change_the_selection(scored, blind_ones):
    questions = [question("S1"), question("S2"), *(question(f"K{i}", blind=True) for i in range(3))]
    live = [LiveModel(A1=PRODUCTS, A2=PRODUCTS, A3=PRODUCTS, A4=PRODUCTS, A5=PRODUCTS) for _ in range(2)]
    section = scored(questions, [*live, *[blind_ones] * 3]).split("## Seçim")[1].split("\n## ")[0]
    assert "1. adım: seçilen düzen A6." in section


def test_wrong_questions_have_an_empty_reason_column(scored):
    rows = table(scored([question("S1")], [LiveModel(A1=PRODUCTS)]), "Doğru olmayan cevaplar")
    assert rows["S1"][0] == outcomes.WRONG_ROWS and "A1" in rows["S1"][1] and rows["S1"][2] == ""


def test_markdown_file(scored, tmp_path):
    out = scored([question()], [LiveModel()], "--markdown", str(tmp_path / "rapor.md"))
    assert (tmp_path / "rapor.md").read_text("utf-8").strip() == out.strip()


# --- ask.py çıktısının puanlanması ---

ITEMS = [("sorgu", "SELECT 1", "Sonuç: 5.", "query"),
         *((reason, None, f"{text} Ek cümle.", "refuse") for reason, text in REFUSALS.items()),
         ("hata", None, FAILED, "failed"),
         ("güvenlik", None, BLOCKED, "failed"),
         ("yok", None, '"kargo" için kayıtlı bir iade nedeni bulunamadı. Kayıtlı değer yok.', "not_found"),
         ("soru", None, "Hangi ay?\n1) Mayıs\n2) Haziran", "clarify")]


@pytest.mark.parametrize("sql,answer,kind", [item[1:] for item in ITEMS], ids=[item[0] for item in ITEMS])
def test_kind_of_batch_answer(sql, answer, kind):
    assert kind_of({"sql": sql, "answer": answer}) == kind


MISSING_CITY = agent_answer("query", "SELECT COUNT(*) AS n FROM v_customers WHERE city IN (:deger1)",
                            columns=ORDERS.columns, value_filters=[ValueFilter("deger1", "city", ["yokboylesehir"])])


@pytest.mark.parametrize("answer,kind", [(ORDERS, "query"), (REFUSE, "refuse"), (CLARIFY, "clarify"),
                                         (MISSING_CITY, "not_found"), (ModelError("Kesildi", USAGE), "failed"),
                                         (ModelError(MODEL_REFUSED, USAGE), "failed")])
def test_kind_of_agrees_with_the_program(ask, records, answer, kind):
    reply = ask(RecordedModel(records, LiveModel(A1=answer)), NORMAL[0])
    assert kind_of({"sql": reply.sql, "answer": reply.text}) == reply.kind == kind


def test_score_batch_results(tmp_path, capsys, monkeypatch):
    """ask.py --batch çıktısı baştan sona puanlanır."""
    monkeypatch.setattr(cli, "LOG_PATH", tmp_path / "log.jsonl")
    questions = [question("S1"), question("S2"), question("S3", "refuse", must_state=["okuma"]), question("S4")]
    source, results = tmp_path / "sorular.json", tmp_path / "sonuc.json"
    source.write_text(json.dumps(questions[:3]), "utf-8")
    cli.main(["--db", str(DEV_DB), "--batch", str(source), "--out", str(results), "--mode", "single"],
             FakeModel([ORDERS, PRODUCTS, REFUSE]))
    source.write_text(json.dumps(questions), "utf-8")
    capsys.readouterr()
    score.main(["--db", str(DEV_DB), "--questions", str(source), "--results", str(results), "--today", "2026-03-01"])
    out = capsys.readouterr().out
    assert "S4" in out.split("\n| ")[0] and "2026-03-01" in out
    assert table(out, "Düzenler")["sonuc.json"][3:] == ["bilinmiyor"] * 3
    assert table(out, "Düzenler")["sonuc.json"][:3] == ["2/3", "2/3", "0/0"]
    assert table(out, "Doğru olmayan cevaplar")["S2"][0] == outcomes.WRONG_ROWS
    assert "Kontrolcünün etkisi" not in out and "Seçim" not in out


def test_batch_results_use_the_given_day(tmp_path, capsys):
    q = question() | {"reference_sql": "SELECT :bugun AS n FROM v_orders LIMIT 1"}
    source, results = tmp_path / "sorular.json", tmp_path / "sonuc.json"
    source.write_text(json.dumps([q]), "utf-8")
    results.write_text(json.dumps([{"id": "S1", "question": q["question"], "sql": "SELECT 1",
                                    "rows": [["2026-03-01"]], "answer": "x"}]), "utf-8")
    base = ["--db", str(DEV_DB), "--questions", str(source), "--results", str(results)]
    for day, right in (("2026-03-01", "1/1"), ("2026-03-02", "0/1")):
        score.main([*base, "--today", day])
        assert table(capsys.readouterr().out, "Düzenler")["sonuc.json"][0] == right
