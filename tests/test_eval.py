"""Soru seti, ikinci veritabanı ve sonuç karşılaştırması."""

import json
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing

import pytest

from conftest import DEV_DB, sha256
from eval.make_second_db import build
from eval.score import EVAL_TODAY, matches
from text2sql.database import execute, open_readonly
from text2sql.examples import EXAMPLES
from text2sql.guards import REFUSALS, check_sql, refusal_text
from text2sql.text import fold
from text2sql.values import Catalog, fill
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


def states(text, must_state):
    return [any(fold(part) in fold(text) for part in wanted.split("|")) for wanted in must_state]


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
