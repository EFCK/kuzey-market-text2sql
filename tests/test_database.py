import sqlite3
import time
from contextlib import closing

import pytest

from conftest import sha256
from text2sql.config import LIMITS
from text2sql.database import QueryError, execute, open_readonly


@pytest.mark.parametrize("name", ["k.db?mode=rw#", "k.db?mode=rw&x=", "k.db#", "yok.db?mode=rwc#"])
def test_db_path_cannot_disable_readonly(name, db_copy):
    with pytest.raises(FileNotFoundError):
        open_readonly(db_copy.parent / name)
    assert [p.name for p in db_copy.parent.iterdir()] == ["k.db"]


@pytest.mark.parametrize("sql", [
    "DELETE FROM orders", "UPDATE orders SET status='x'", "DROP TABLE orders",
    "CREATE TABLE t(a)", "ATTACH 'x.db' AS y", "PRAGMA query_only=OFF", "VACUUM INTO 'x.db'",
    "SELECT 1; DELETE FROM orders", "SELECT email FROM customers", "SELECT * FROM customers",
    "SELECT count(*) FROM customers WHERE email LIKE 'a%'", "SELECT description FROM products",
    "SELECT sql FROM sqlite_master", "SELECT * FROM pragma_table_info('customers')",
    "SELECT load_extension('x')", "SELECT randomblob(9)",
])
def test_forbidden_sql_is_blocked(db_copy, sql):
    before = sha256(db_copy)
    with pytest.raises(QueryError):
        execute(open_readonly(db_copy), sql)
    assert sha256(db_copy) == before


def test_write_is_blocked_without_authorizer(db_copy):
    """Authorizer kapansa bile bağlantı salt okumadır."""
    conn = open_readonly(db_copy)
    conn.set_authorizer(None)
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM orders")


def test_misspelled_quoted_column_is_an_error(dev_db):
    """SQLite, tanımadığı çift tırnaklı adı normalde metin sayar ve toplamı sessizce 0 verir."""
    with pytest.raises(QueryError):
        execute(open_readonly(dev_db), 'SELECT SUM("quantiti") FROM order_items')


def test_allowed_query_returns_columns_and_rows(dev_db):
    result = execute(open_readonly(dev_db), "SELECT count(*) AS n FROM orders")
    assert (result.columns, result.rows, result.truncated) == (["n"], [[2850]], False)


def test_endless_query_stops(db_copy):
    sql = "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM t) SELECT count(*) FROM t"
    with pytest.raises(QueryError, match="süre"):
        execute(open_readonly(db_copy), sql, timeout_s=0.5)


def test_time_limit_covers_reading_rows(db_copy):
    """Satırlar yavaş gelirse süre sınırı okuma sırasında da çalışır."""
    sql = "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM t) SELECT n FROM t WHERE n < 0"
    with pytest.raises(QueryError, match="süre"):
        execute(open_readonly(db_copy), sql, timeout_s=0.5)


def test_connection_works_after_timeout(db_copy):
    conn = open_readonly(db_copy)
    with pytest.raises(QueryError):
        execute(conn, "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM t) SELECT count(*) FROM t", timeout_s=0.2)
    assert execute(conn, "SELECT count(*) FROM orders").rows == [[2850]]


def _long_text(power: int) -> str:
    """Çalışırken 10**(power + 1) karakter üreten kısa bir SQL ifadesi."""
    return "replace(" * power + "'aaaaaaaaaa'" + ", 'a', 'aaaaaaaaaa')" * power


@pytest.mark.parametrize("condition", [
    f"{_long_text(4)} || status LIKE '%' || {_long_text(3)} || 'b%'",
    f"instr({' || '.join([_long_text(3)] * 6)} || order_id, {' || '.join([_long_text(3)] * 3)} || 'b') > 0"])
def test_slow_functions_cannot_pass_the_time_limit(db_copy, condition):
    """Süre yalnızca SQLite adımları arasında denetlenir. Tek adımı uzun süren işlemleri uzunluk sınırları durdurur."""
    started = time.monotonic()
    with pytest.raises(QueryError):
        execute(open_readonly(db_copy), f"SELECT count(*) FROM orders WHERE {condition}", timeout_s=0.5)
    assert time.monotonic() - started < 3


def test_giant_text_is_stopped(db_copy):
    with pytest.raises(QueryError):
        execute(open_readonly(db_copy), "SELECT replace(group_concat(status), 'e', group_concat(status)) FROM orders")


def test_badly_encoded_value_does_not_stop_a_query(db_copy):
    with closing(sqlite3.connect(db_copy)) as conn:
        conn.execute("UPDATE products SET name = CAST(x'FF41' AS TEXT) WHERE product_id = 1")
        conn.commit()
    result = execute(open_readonly(db_copy), "SELECT name FROM products WHERE product_id = 1")
    assert result.rows == [["\ufffdA"]]


def test_runtime_error_does_not_carry_data(make_db):
    """SQLite bu hatanın metnine müşteri adını yazar: bad JSON path: 'Deneme Kişi'."""
    path = make_db({"customers": [{"full_name": "Deneme Kişi"}]})
    with pytest.raises(QueryError) as caught:
        execute(open_readonly(path), "SELECT COUNT(*) FROM customers c, json_each('{}', c.full_name)")
    assert str(caught.value) == "Sorgu çalışırken hata verdi (SQLITE_ERROR)."
    assert caught.value.__suppress_context__  # iz dökümü de veriyi yazmaz


def test_known_runtime_error_is_explained(dev_db):
    with pytest.raises(QueryError, match="^integer overflow$"):
        execute(open_readonly(dev_db), "SELECT abs(-9223372036854775807 - 1) FROM orders")


def test_row_limit_marks_truncated(db_copy):
    r = execute(open_readonly(db_copy), "SELECT order_id FROM orders", max_rows=10)
    assert len(r.rows) == 10 and r.truncated


def test_exact_row_limit_is_not_truncated(db_copy):
    r = execute(open_readonly(db_copy), "SELECT order_id FROM orders LIMIT 10", max_rows=10)
    assert len(r.rows) == 10 and not r.truncated


def test_limits_cover_the_largest_table(dev_db):
    """Satır sınırı, verilen veritabanındaki en büyük tablonun tamamını almaya yeter."""
    result = execute(open_readonly(dev_db), "SELECT order_item_id FROM order_items")
    assert (len(result.rows), result.truncated) == (5020, False)
    assert (LIMITS.timeout_s, LIMITS.max_rows) == (10, 10_000)


def test_huge_result_is_stopped(db_copy):
    """Her satır tek başına metin sınırına uyar, toplamı uymaz. Hata metni sabittir, çünkü modele gider."""
    sql = "SELECT uzun FROM orders, (SELECT group_concat(status) AS uzun FROM orders)"
    with pytest.raises(QueryError, match="^Sonuç çok büyük. Daha az satır ya da sütun seç.$"):
        execute(open_readonly(db_copy), sql)


def test_normal_rows_at_the_row_limit_fit_the_size_limit(db_copy):
    sql = "SELECT o.order_id, o.order_ts, o.status, c.full_name, c.city, p.name " \
          "FROM orders o JOIN customers c USING (customer_id), products p"
    result = execute(open_readonly(db_copy), sql)
    assert len(result.rows) == LIMITS.max_rows and result.truncated
    assert sum(len(str(value)) for row in result.rows for value in row) * 5 < LIMITS.result_chars
