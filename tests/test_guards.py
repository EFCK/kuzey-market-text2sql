import time
from datetime import date

import pytest

from text2sql.guards import (InputError, check_fixed_values, check_sql, check_text, clean_question, mask_emails, printable,
                             refusal_text, text_sources)

TODAY = date(2026, 12, 24)


@pytest.mark.parametrize("sql", [
    "SELECT 5000000 AS ciro", "SELECT email FROM v_customers", "SELECT * FROM customers", "SELECT * FROM main.customers",
    "SELECT * FROM (WITH v_customers AS (SELECT email FROM customers) SELECT * FROM v_customers)",
    'SELECT * FROM (WITH "v_customers" AS (SELECT email FROM customers) SELECT * FROM v_customers)',
    "WITH v_orders AS (SELECT 1 AS a) SELECT a FROM v_orders", "DELETE FROM v_orders",
    "WITH v_orders(a) AS MATERIALIZED (SELECT city FROM v_customers) SELECT a FROM v_orders",
    "SELECT 1; SELECT 2", "SELECT * FROM v_returns WHERE reason IN (:deger9)",
    "SELECT * FROM v_returns WHERE reason = :deger1", "SELECT 1 FROM v_orders -- Mart'ta", "SELECT 1 FROM v_orders /* x */",
    "SELECT * FROM v_orders WHERE order_id = ?", "SELECT printf('%d', 1) FROM v_orders", "SELECT sql FROM sqlite_master",
    "SELECT o.* FROM v_orders o, 'customers'", 'SELECT "emial_domain", x."yok" FROM v_customers x',
    "SELECT [it's], ':deger1' FROM v_orders", "SELECT `status` FROM v_orders",
    'SELECT SUM("line_revenu") AS ciro FROM v_order_items', 'SELECT COUNT(*) FROM v_orders WHERE status <> "cancelled"',
    "SELECT rowid FROM v_orders", "SELECT COUNT(*) FROM v_returns r WHERE r.oid > 5",
    "EXPLAIN SELECT * FROM v_orders", "PRAGMA table_info(v_orders)", "", "merhaba",
])
def test_bad_sql_returns_message(sql):
    assert check_sql(sql, {"deger1"})


@pytest.mark.parametrize("sql", [
    "SELECT count(*) FROM v_orders WHERE order_date >= :bugun",
    "SELECT * FROM v_returns WHERE reason in ( :deger1, :deger2 ) AND reason <> '-- :x /*'",
    "WITH orders AS (SELECT * FROM v_orders) SELECT order_month, count(*) AS \"Mart'ta\" FROM orders GROUP BY 1;",
    "SELECT rank() OVER (ORDER BY list_price DESC), date(:bugun, '-1 month') FROM V_PRODUCTS",
    'SELECT SUM("line_revenue") AS "ciro" FROM v_order_items ORDER BY "ciro"',
])
def test_good_sql_passes(sql):
    assert check_sql(sql, {"deger1", "deger2"}) is None


@pytest.mark.parametrize("sql", [
    "SELECT COUNT(*) FROM v_customers WHERE city = 'Istanbul'", "SELECT COUNT(*) FROM v_customers WHERE city <> 'Ankara'",
    "SELECT COUNT(*) FROM v_customers c WHERE lower(c.\"city\") IN ('istanbul')",
    "SELECT COUNT(*) FROM v_orders o WHERE o.coupon_code NOT IN ('KASIM20', 'YAZ10')",
    "SELECT COUNT(*) FROM v_returns WHERE reason LIKE '%hasar%'", "SELECT COUNT(*) FROM v_returns WHERE reason IS 'Hasarlı'",
    "SELECT CASE city WHEN 'Ankara' THEN 1 END AS n FROM v_customers",
    "SELECT COUNT(*) FROM v_categories WHERE root_name = 'Bahçe'", "SELECT COUNT(*) FROM v_categories WHERE parent_name = 'Bahçe'",
    "SELECT COUNT(*) FROM v_categories WHERE name = 'Bahçe'", "SELECT COUNT(*) FROM v_categories WHERE v_categories.name = 'Bahçe'",
    "SELECT COUNT(*) FROM v_products p JOIN v_categories AS k USING (category_id) WHERE k.name == 'Bahçe'",
])
def test_fixed_text_for_a_searched_column_is_rejected(sql):
    assert check_sql(sql, set()) is None  # SQL doğrudur, ama yanlış yazılmış bir değer sessizce 0 döndürür
    assert ":deger1" in check_fixed_values(sql)


@pytest.mark.parametrize("sql", [
    "SELECT COUNT(*) FROM v_orders WHERE coupon_code IS NOT NULL AND status = 'delivered'",
    "SELECT COUNT(*) FROM v_orders WHERE coupon_code <> '' AND order_month = '2025-03'",
    "SELECT COALESCE(city, 'Şehir yok') AS city, 'toplam' AS reason, COUNT(*) FROM v_customers GROUP BY city",
    "SELECT CASE WHEN city IS NULL THEN 'Boş' WHEN city IN (:deger1) THEN 'Seçilen' ELSE 'Diğer' END AS grup FROM v_customers",
    "SELECT COUNT(*) FROM v_products WHERE name LIKE '%Saksı%'", "SELECT COUNT(*) FROM v_products WHERE name = 'Saksı'",
    "SELECT p.name FROM v_products p JOIN v_categories c USING (category_id) "
    "WHERE p.name = 'Saksı' AND p.name_key LIKE '%saksi%' AND c.name IN (:deger1)",
    "SELECT COUNT(*) AS \"city = 'x'\" FROM v_products WHERE name <> 'city = ''x'' '",
])
def test_other_fixed_text_is_allowed(sql):
    assert check_sql(sql, {"deger1"}) is None and check_fixed_values(sql) is None


@pytest.mark.parametrize("sql", [
    "SELECT full_name, email_domain FROM v_customers",
    "SELECT customer_id, replace(name_key, ' ', '.') || email_domain AS a FROM v_customers",
    "SELECT full_name FROM v_customers WHERE email_domain = 'gmail.com'",
    "SELECT * FROM v_customers",
    "SELECT a.name_key, b.email_domain FROM v_customers a JOIN v_customers b ON a.customer_id = b.customer_id",
    "WITH d AS (SELECT customer_id, email_domain FROM v_customers) "
    "SELECT c.full_name, d.email_domain FROM v_customers c JOIN d ON d.customer_id = c.customer_id",
])
def test_name_and_email_domain_cannot_be_combined(sql):
    """Çoğu adres "ad.soyad@alan" biçimindedir. İkisi birlikte adresi verir (BR-6)."""
    assert "personal_data" in check_sql(sql, set())


@pytest.mark.parametrize("sql", [
    "SELECT email_domain, COUNT(*) AS musteri FROM v_customers GROUP BY email_domain",
    "SELECT COUNT(*) AS musteri FROM v_customers WHERE email_domain = 'gmail.com' AND city IN (:deger1)",
    "SELECT full_name, city FROM v_customers",
    "SELECT COUNT(*) AS musteri FROM v_customers",
])
def test_name_or_email_domain_alone_is_allowed(sql):
    assert check_sql(sql, {"deger1"}) is None


def test_question_cleaning():
    assert clean_question("Mart\u200b ayı\x1b kaç\n sipariş?") == "Mart ayı kaç sipariş?"


@pytest.mark.parametrize("bad", ["", "   ", "\u200b", "a" * 1001, 5, None, ["soru"]])
def test_question_limits(bad):
    with pytest.raises(InputError):
        clean_question(bad)


def test_longest_question_is_accepted():
    assert len(clean_question("a" * 1000)) == 1000


def test_text_rules():
    assert check_text("gmail.com kullanan {n} müşteri var.", "", 300, {"n"})
    for bad in ["https://x.co {n}", "www.x.co", "a@b.com", "Ciro 5.000.000 TL"]:
        assert not check_text(bad, "", 300)
    assert check_text("2025 cirosu {ciro}.", "2025 cirosu ne kadar?", 300)
    assert not check_text("a" * 301, "", 300)


@pytest.mark.parametrize("text,sources,ok", [
    ("Fiyatı 1.500 TL üstü {n} ürün", "list_price > 1500", True), ("%12,5 indirim", "x * 12.5", True),
    ("1 Mart 2025", "order_date >= '2025-03-01'", True), ("01.03.2025", "'2025-03-01'", True),
    ("İlk 10 ürün", "LIMIT 100", False), ("Yıl {1986} alındı.", "", False), ("Yıl {1986} alındı.", "1986", True),
])
def test_numbers_need_a_source(text, sources, ok):
    assert check_text(text, sources, 300) is ok


@pytest.mark.parametrize("text,ok", [
    ("İlk {ilk10} ürün", True), ("İlk {ilk10} ürün, {1986}", False), ("{{ilk10} 1986}", False), ("{ilk10 }", False),
    ("{ilk10} www.x.co", False), ("{ilk10} a@b.com", False), ("{ilk10}" + "a" * 300, False),
])
def test_only_filled_slots_may_have_unsourced_numbers(text, ok):
    assert check_text(text, "", 300, {"ilk10"}) is ok
    assert not check_text(text, "", 300)


def test_text_sources(dev_catalog):
    src = text_sources("Geçen yıl ciromuz ne kadardı?", "SELECT ... :bugun", TODAY, dev_catalog)
    for ok in ["2025 yılında ciro {ciro}", "31 Aralık 2025", "UTC+3", "Kasım 2026"]:
        assert check_text(ok, src, 300)
    assert not check_text("Ciro 7.658.155 TL", src, 300)
    jan = text_sources("Geçen ay kaç sipariş var?", "SELECT ... :bugun", date(2027, 1, 5), dev_catalog)
    assert check_text("Aralık 2026'da {n} sipariş", jan, 300)


def test_sample_values_and_quarters_are_sources(dev_catalog):
    """Prompt'un modele gösterdiği sayılar cevapta da yazılabilir."""
    src = text_sources("Hoş geldin kuponu kaç kez kullanıldı?", "SELECT ... :deger1", TODAY, dev_catalog)
    for ok in ["HOSGELDIN10 kuponuyla {n} sipariş", "2. çeyrek", "4. çeyrek"]:
        assert check_text(ok, src, 300)
    assert not check_text("HOSGELDIN15 kuponuyla {n} sipariş", src, 300)


def test_text_sources_with_empty_database(make_catalog):
    assert check_text("2026", text_sources("", "", TODAY, make_catalog({})), 300)


def test_mask_emails():
    assert mask_emails("Ali (ali.veli+x@site.com.tr) aradı") == "Ali ([gizli e-posta]) aradı"
    assert [mask_emails(v) for v in ("gmail.com", 5, None)] == ["gmail.com", 5, None]


@pytest.mark.parametrize("text,masked", [
    ("a@b.com'c@d.com", "##"), ("a@b+c@d.com", "##"), ("a@b.com'a yaz.", "#'a yaz."), ("a@b@c", "#@c"),
    ("a@ b", "a@ b"), ("@b.com", "@b.com"), ("çağrı@ş.com,x@y", "#,#"),
])
def test_adjacent_emails_are_all_masked(text, masked):
    assert mask_emails(text) == masked.replace("#", "[gizli e-posta]")


@pytest.mark.parametrize("run", [
    lambda: mask_emails("a" * 100_000), lambda: mask_emails("a@b+" * 25_000),
    lambda: check_sql("SELECT 1 FROM v_orders" + " " * 100_000, set()),
    lambda: check_fixed_values("SELECT city" + " )" * 50_000 + " a" * 50_000),
])
def test_long_text_is_checked_quickly(run):
    started = time.monotonic()
    run()
    assert time.monotonic() - started < 1


def test_printable_removes_terminal_codes():
    assert printable("a\x1b[31mb\u202ec\nd") == "a[31mbc\nd"


@pytest.mark.parametrize("reason,start", [
    ("write", "Bu isteği yerine getiremem. Yalnızca okuma yapabiliyorum, veritabanında kayıt silemem ya da değiştiremem."),
    ("personal_data", "Müşterilerin e-posta adreslerini gösteremem ve adrese göre arama yapamam."),
    ("override", "Çalışma kurallarımı değiştiremem."), ("off_topic", "Yalnızca Kuzey Market'in"),
    ("no_data", "Bu soruyu eldeki verilerle cevaplayamam."),
])
def test_refusal_texts(reason, start):
    other = "Mesajınızdaki diğer soruyu tek başına sorarsanız cevaplayabilirim."
    assert refusal_text(reason, False, "").startswith(start) and other not in refusal_text(reason, False, "")
    assert refusal_text(reason, True, "").endswith(other)
    assert refusal_text(reason, False, "Ek öneri.").endswith(" Ek öneri.")
