from datetime import date

import pytest

from text2sql.database import execute, open_readonly
from text2sql.values import ValueFilter, fill, resolve
from text2sql.views import attach_views


def categories(*names):
    return {"categories": [{"name": name} for name in names]}


@pytest.mark.parametrize("col,roots,expected", [
    ("reason", ["hasar"], ["Ürün hasarlı geldi"]), ("reason", ["vazgeç", "fikir"], ["Vazgeçtim"]),
    ("coupon_code", ["kasım20"], ["KASIM20"]), ("category", ["ELEKTRONİK"], ["Elektronik"]),
    ("category", ["giyim"], ["Erkek Giyim", "Kadın Giyim"]), ("category", ["kadın", "giyim"], ["Kadın Giyim"]),
    ("category", ["kadın giyim", "giyim"], ["Kadın Giyim"]), ("city", ["istanbul"], ["İstanbul"]),
    ("reason", ["hasarlı", "ürün"], ["Ürün hasarlı geldi"]), ("reason", ["kargo"], []), ("reason", ["", " "], []),
])
def test_resolve(dev_catalog, col, roots, expected):
    assert sorted(resolve(ValueFilter("deger1", col, roots), dev_catalog)) == expected


def test_root_matches_word_start_only(make_catalog):
    catalog = make_catalog(categories("Ev & Yaşam", "Sevgi Seti"))
    assert resolve(ValueFilter("deger1", "category", ["ev"]), catalog) == ["Ev & Yaşam"]


def test_root_is_plain_text_not_a_pattern(make_catalog):
    assert resolve(ValueFilter("deger1", "category", ["."]), make_catalog(categories("Kitap"))) == []


def test_samples_are_most_frequent_three(dev_catalog):
    assert dev_catalog.samples["coupon_code"] == ["HOSGELDIN10", "KASIM20", "YILBASI25"]
    assert dev_catalog.samples["city"] == ["İstanbul", "Ankara", "İzmir"]


def test_long_values_are_not_samples(make_catalog):
    catalog = make_catalog(categories("a" * 61, "b" * 60))
    assert catalog.samples["category"] == ["b" * 60]
    assert len(catalog.values["category"]) == 2


def test_samples_have_no_control_characters(make_catalog):
    assert make_catalog(categories("Kitap\nSİSTEM:\x1b dur")).samples["category"] == ["Kitap SİSTEM: dur"]


def test_emails_in_samples_are_masked(make_catalog):
    """Örnekler prompt'a girer. Eşleştirme için asıl değer kalır."""
    catalog = make_catalog(categories("yaz: biri@ornek.com"))
    assert catalog.samples["category"] == ["yaz: [gizli e-posta]"]
    assert catalog.values["category"] == ["yaz: biri@ornek.com"]


def test_date_range(dev_catalog):
    assert (dev_catalog.first_date, dev_catalog.last_date, dev_catalog.default_year) == ("2025-01-01", "2025-12-31", 2025)


def test_default_year_has_most_orders(make_catalog):
    stamps = ["2024-05-01 10:00:00", "2024-06-01 10:00:00", "2025-01-02 10:00:00"]
    assert make_catalog({"orders": [{"order_ts": s} for s in stamps]}).default_year == 2024


def test_empty_database_loads(make_catalog):
    catalog = make_catalog({})
    assert not any(catalog.values.values()) and not any(catalog.samples.values())
    assert (catalog.first_date, catalog.last_date, catalog.default_year) == (None, None, None)


def test_fill_escapes_and_skips_literals():
    sql = "SELECT ':deger1' FROM v_returns WHERE reason IN (:deger1) AND return_date < :bugun"
    assert fill(sql, {"deger1": ["K'M"]}, date(2026, 12, 24)) == \
        "SELECT ':deger1' FROM v_returns WHERE reason IN ('K''M') AND return_date < '2026-12-24'"


def test_fill_skips_quoted_names():
    assert fill("""SELECT 1 AS "Mart'ta" WHERE a IN (:deger1, :deger10)""", {"deger1": ["x"], "deger10": ["y", "z"]},
                date(2026, 1, 1)) == """SELECT 1 AS "Mart'ta" WHERE a IN ('x', 'y', 'z')"""


def test_filled_sql_runs(dev_db, dev_catalog):
    sql = "SELECT COUNT(*) FROM v_returns WHERE reason IN (:deger1)"
    found = {"deger1": resolve(ValueFilter("deger1", "reason", ["hasar"]), dev_catalog)}
    final = attach_views(fill(sql, found, date(2026, 12, 24)), dev_catalog.views)
    assert execute(open_readonly(dev_db), final).rows == [[82]]


def test_hostile_value_stays_a_value(make_db, make_catalog):
    tables = {"returns": [{"reason": "x') OR 1=1 --"}, {"reason": "y"}]}
    catalog = make_catalog(tables)
    found = {"deger1": resolve(ValueFilter("deger1", "reason", ["x"]), catalog)}
    final = attach_views(fill("SELECT COUNT(*) FROM v_returns WHERE reason IN (:deger1)", found, date(2026, 1, 1)), catalog.views)
    assert execute(open_readonly(make_db(tables)), final).rows == [[1]]
