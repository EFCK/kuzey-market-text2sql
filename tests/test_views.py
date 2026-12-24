import json
import sqlite3

import pytest

from conftest import DEV_DB
from text2sql.database import execute, open_readonly
from text2sql.text import fold, quote
from text2sql.views import VIEW_COLUMNS, attach_views, build_views

REVENUE = "SELECT ROUND(SUM(i.line_revenue), 2) AS ciro FROM v_order_items i JOIN v_orders o USING (order_id)"
YEAR = "o.status <> 'cancelled' AND o.order_date >= '2025-01-01' AND o.order_date < '2026-01-01'"
SAMPLE_SQL = {
    "V1": "SELECT COUNT(*) AS n FROM v_products WHERE is_active = 1",
    "V2": "SELECT COUNT(*) AS n FROM v_orders WHERE status = 'cancelled' AND order_date LIKE '2025-%'",
    "V3": f"{REVENUE} WHERE {YEAR}",
    "V4": "SELECT COUNT(*) AS n FROM v_customers c WHERE c.is_deleted = 0 "
          "AND NOT EXISTS (SELECT 1 FROM v_orders o WHERE o.customer_id = c.customer_id)",
    "V5": f"{REVENUE} JOIN v_products p USING (product_id) JOIN v_categories k USING (category_id) "
          f"WHERE {YEAR} AND (k.name IN ('Elektronik') OR k.parent_name IN ('Elektronik') OR k.root_name IN ('Elektronik'))",
    "V6": "SELECT o.order_month, ROUND(SUM(i.line_revenue), 2) AS ciro FROM v_order_items i "
          f"JOIN v_orders o USING (order_id) WHERE {YEAR} GROUP BY 1 ORDER BY 1",
}
SAMPLES = {q["id"]: q for q in json.loads((DEV_DB.parent / "sample_questions.json").read_text("utf-8"))}


def views_of(path):
    raw = execute(open_readonly(path), "SELECT DISTINCT city FROM customers WHERE city IS NOT NULL").rows
    return build_views([city for (city,) in raw])


def run(path, sql):
    return execute(open_readonly(path), attach_views(sql, views_of(path))).rows


@pytest.mark.parametrize("text,expected", [
    ("İSTANBUL", "istanbul"), ("ISPARTA", "isparta"), ("  Ev  &\tYaşam ", "ev & yasam"), ("ÇĞÖŞÜçğıöşü", "cgosucgiosu"),
    ("i\u0307stanbul", "istanbul"), ("Kâğıt", "kagit"),
])
def test_fold(text, expected):
    assert fold(text) == expected


def test_quote():
    assert quote("K'Maraş") == "'K''Maraş'"


@pytest.mark.parametrize("qid", SAMPLE_SQL)
def test_sample_questions_match(dev_db, qid):
    rows, expected = run(dev_db, SAMPLE_SQL[qid]), SAMPLES[qid]["expected_rows"]
    assert len(rows) == len(expected)
    for row, wanted in zip(rows, expected):
        assert row == pytest.approx(wanted, abs=0.01) if len(row) == 1 else (
            row[0] == wanted[0] and row[1] == pytest.approx(wanted[1], abs=0.01))


@pytest.mark.parametrize("view", VIEW_COLUMNS)
def test_view_columns_match_definition(dev_db, view):
    result = execute(open_readonly(dev_db), attach_views(f"SELECT * FROM {view}", views_of(dev_db)))
    assert tuple(result.columns) == VIEW_COLUMNS[view]


def test_cities_become_twelve(dev_db):
    cities = [c for (c,) in run(dev_db, "SELECT DISTINCT city FROM v_customers WHERE city IS NOT NULL ORDER BY 1")]
    assert len(cities) == 12 and {"İstanbul", "Eskişehir", "İzmir"} <= set(cities)


def test_unknown_city_with_quote_works(make_db):
    path = make_db({"customers": [{"city": c} for c in (" K'Maraş ", "k'maraş", "ŞANLIURFA", None)]})
    assert run(path, "SELECT city FROM v_customers ORDER BY customer_id") == [
        ["K'Maraş"], ["k'maraş"], ["Şanlıurfa"], [None]]


@pytest.mark.parametrize("sql", [
    "WITH s AS (SELECT customer_id, COUNT(*) n FROM v_orders GROUP BY 1) SELECT SUM(n) FROM s",
    "  with recursive t(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM t WHERE n < 3) "
    "SELECT COUNT(*) FROM v_orders WHERE (SELECT MAX(n) FROM t) = 3 ;",
    "WITH s AS (WITH u AS (SELECT * FROM v_orders) SELECT * FROM u) SELECT COUNT(*) FROM s",
])
def test_model_with_clause_is_merged(dev_db, sql):
    assert run(dev_db, sql) == [[2850]]


@pytest.mark.parametrize("name,count", [
    ("orders", 2850), ("customers", 450), ("products", 119), ("returns", 355), ("categories", 13), ("order_items", 5020)])
def test_model_cte_named_like_table(dev_db, name, count):
    assert run(dev_db, f"WITH {name} AS (SELECT * FROM v_{name}) SELECT COUNT(*) FROM {name}") == [[count]]


def test_uppercase_view_name_works(dev_db):
    assert run(dev_db, "SELECT COUNT(email_domain) FROM V_CUSTOMERS") == [[450]]


def test_only_used_views_are_attached(dev_db):
    sql = attach_views("SELECT COUNT(*) FROM v_orders", views_of(dev_db))
    assert "v_orders AS" in sql and "v_customers" not in sql and "v_order_items" not in sql


def test_name_key_finds_turkish_names(dev_db):
    assert run(dev_db, "SELECT COUNT(*) FROM v_products WHERE name_key LIKE '%caydanlik%'") == [[3]]


def test_name_key_equals_fold(make_db):
    names = ["ÇAYDANLIK İnci", "Şık Kâse", "IŞIK ığüöç ÂÎÛ"]
    path = make_db({"products": [{"name": n} for n in names]})
    assert run(path, "SELECT name_key FROM v_products ORDER BY product_id") == [[fold(n)] for n in names]


@pytest.mark.parametrize("email,domain", [
    ("Ali@Gmail.com", "gmail.com"), ("bozuk", None), ("a@", None), ("@b.com", None), ("a@b@c.com", None)])
def test_email_domain(make_db, email, domain):
    path = make_db({"customers": [{"email": email}]})
    assert run(path, "SELECT email_domain FROM v_customers") == [[domain]]


def test_order_times_are_turkish_time(make_db):
    path = make_db({"orders": [{"order_ts": "2025-03-31 21:30:00"}]})
    assert run(path, "SELECT order_ts, order_date, order_month FROM v_orders") == [
        ["2025-04-01 00:30:00", "2025-04-01", "2025-04"]]


def test_parent_and_root_name_of_deep_category(make_db):
    """Ana kategoride iki ad da kendi adıdır. NULL olsaydı `NOT (…)` filtresi ana kategorileri düşürürdü."""
    path = make_db({"categories": [{"category_id": 1, "name": "A"}, {"category_id": 2, "name": "B", "parent_id": 1},
                                   {"category_id": 3, "name": "C", "parent_id": 2}]})
    assert run(path, "SELECT name, parent_name, root_name FROM v_categories ORDER BY 1") == [
        ["A", "A", "A"], ["B", "A", "A"], ["C", "B", "A"]]


def test_attached_sql_runs_on_plain_connection(dev_db):
    """results.json içindeki SQL, projeden bağımsız düz bir bağlantıda da aynı sonucu verir."""
    sql = attach_views(SAMPLE_SQL["V5"], views_of(dev_db))
    with sqlite3.connect(dev_db.as_uri() + "?mode=ro", uri=True) as plain:
        assert plain.execute(sql).fetchone()[0] == pytest.approx(3038018.39, abs=0.01)
