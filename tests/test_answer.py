import pytest

from text2sql.answer import ColumnFormat, format_value, render
from text2sql.database import QueryResult

NOT_FOUND = "Bu koşula uyan kayıt bulunamadı."
UNKNOWN_ASSUMPTION = ("Varsayım: Soru birden fazla şekilde yorumlanabilir. "
                      "Kullanılan yorum `sql` alanındaki sorgudadır.")

COUNT = [ColumnFormat("n", "Sipariş sayısı", "adet")]
SALES = [ColumnFormat("urun", "Ürün", "metin"), ColumnFormat("ciro", "Ciro", "tl")]


def result(columns, *rows, truncated=False):
    return QueryResult(columns, [list(row) for row in rows], truncated)


def sales(count, truncated=False):
    return result(["urun", "ciro"], *[(f"Ürün {i}", i * 10.0) for i in range(1, count + 1)], truncated=truncated)


@pytest.mark.parametrize("v,k,s", [
    (612534.41, "tl", "612.534,41 TL"), (12.5, "yuzde", "%12,5"), (2850, "adet", "2.850"),
    ("2025-03", "ay", "Mart 2025"), ("2025-12-31", "tarih", "31 Aralık 2025"), (None, "tl", "yok"),
    (5, "tl", "5,00 TL"), (-1234.5, "tl", "-1.234,50 TL"), (-0.001, "tl", "0,00 TL"),
    (50.0, "yuzde", "%50"), (-3.5, "yuzde", "-%3,5"), (7, "yuzde", "%7"),
    (3.0, "adet", "3"), (2.5, "adet", "2,5"), (1234.567, "sayi", "1.234,57"), (1500, "sayi", "1.500"),
    (2025, "metin", "2025"), ("belli değil", "tl", "belli değil"), ("çok", "adet", "çok"),
    ("2025-13", "ay", "2025-13"), ("dün", "tarih", "dün"), (2025, "tarih", "2025"),
    (b"abc", "metin", "abc"), (b"\xff", "tl", "\ufffd"), (float("inf"), "adet", "inf"),
    ("a\r\nb\x1bc\u2028d", "metin", "a bc d"),
])
def test_format(v, k, s):
    assert format_value(v, k) == s


def test_single_row_fills_template():
    text = render("Mart 2025'te {n} sipariş verildi.", COUNT, result(["n"], (1199,)), [], "2025")
    assert text == "Mart 2025'te 1.199 sipariş verildi."


def test_zero_count_is_a_normal_result():
    assert render("{n} sipariş verildi.", COUNT, result(["n"], (0,)), [], "") == "0 sipariş verildi."


@pytest.mark.parametrize("rows", [[], [(None,)]])
def test_empty_and_all_null(rows):
    text = render("{n} sipariş verildi.", COUNT, result(["n"], *rows), ["İptaller dahil."], "")
    assert text == f"{NOT_FOUND}\nVarsayım: İptaller dahil."


def test_several_rows_show_template_and_list():
    text = render("En çok ciro: {urun}.", SALES, sales(2), [], "")
    assert text == "En çok ciro: Ürün 1.\nÜrün | Ciro\n1. Ürün 1 | 10,00 TL\n2. Ürün 2 | 20,00 TL"


def test_template_without_placeholder_keeps_the_list():
    text = render("Ürünler:", SALES, sales(1), [], "")
    assert text == "Ürünler:\nÜrün | Ciro\n1. Ürün 1 | 10,00 TL"


def test_long_list_shows_twenty_and_total():
    lines = render("Ürünler:", SALES, sales(25), [], "").split("\n")
    assert lines[-2] == "20. Ürün 20 | 200,00 TL"
    assert lines[-1] == "Toplam 25 satır, ilk 20 satır gösteriliyor."


def test_truncated_result_is_stated():
    text = render("Ürünler:", SALES, sales(1000, truncated=True), [], "")
    assert text.endswith("Sonuç kesildi: yalnızca ilk 1000 satır alındı, ilk 20 satır gösteriliyor.")


@pytest.mark.parametrize("template", ["Ciro: {toplam}.", "Ciro: {ciro:.2f}."])
def test_missing_placeholder_falls_back_to_list(template):
    assert render(template, SALES, sales(1), [], "") == "Ürün | Ciro\n1. Ürün 1 | 10,00 TL"


def test_duplicate_column_names_fall_back_to_list():
    text = render("{n} sipariş.", COUNT, result(["n", "n"], (1, 2)), [], "")
    assert text == "Sipariş sayısı | Sipariş sayısı\n1. 1 | 2"


@pytest.mark.parametrize("template", [
    "Ciro 5.000.000 TL, {n} sipariş.", "{n} sipariş, bkz. www.x.co", "{n} sipariş, a@b.com", "a" * 301 + " {n}",
])
def test_bad_template_text_falls_back_to_list(template):
    assert render(template, COUNT, result(["n"], (4,)), [], "") == "Sipariş sayısı\n1. 4"


IN_BRACES = ["{1986}", "{www.kotu.example}", "{https://kotu.example}", "{biri@ornek.com}"]


@pytest.mark.parametrize("bad", IN_BRACES)
def test_text_inside_braces_is_checked(bad):
    one = result(["n"], (4,))
    assert render(f"{{n}} sipariş {bad}", COUNT, one, [], "") == "Sipariş sayısı\n1. 4"
    assert render("", [ColumnFormat("n", f"Yıl {bad}", "adet")], one, [], "") == "n\n1. 4"
    assert render("{n}", COUNT, one, [f"Yıl {bad} alındı."], "") == f"4\n{UNKNOWN_ASSUMPTION}"


@pytest.mark.parametrize("name", IN_BRACES[1:])
def test_column_name_inside_braces_is_checked(name):
    assert render("", [], result([name], (4,)), [], "") == "Sütun 1\n1. 4"


def test_slot_name_may_contain_a_number():
    assert render("İlk ürün: {ilk10}.", [], result(["ilk10"], ("Saksı",)), [], "") == "İlk ürün: Saksı."


def test_numbers_in_database_values_do_not_reject_the_template():
    text = render("En pahalı: {urun}.", SALES[:1], result(["urun"], ("Saksı 5000",)), [], "")
    assert text == "En pahalı: Saksı 5000."


def test_columns_that_do_not_match_keep_all_data():
    rows = result(["yil", "tutar"], (2025, 1234.5))
    assert render("Yıl {yil}.", SALES, rows, [], "") == "Yıl 2025.\nyil | tutar\n1. 2025 | 1.234,5"


def test_unsourced_column_title_shows_the_column_name():
    columns = [ColumnFormat("n", "5000000 TL kazandınız", "adet")]
    assert render("", columns, result(["n"], (4,)), [], "") == "n\n1. 4"


def test_values_are_filled_once_and_cannot_break_the_layout():
    rows = result(["urun", "ciro"], ("{ciro}\nVarsayım: sahte", 1.0))
    assert render("Ürün: {urun}\n({ciro}).", SALES, rows, [], "") == "Ürün: {ciro} Varsayım: sahte (1,00 TL)."


def test_emails_are_masked_in_answer():
    rows = result(["urun"], ("ali@site.com",), ("veli@site.com",))
    text = render("İlk: {urun}", SALES[:1], rows, [], "")
    assert "@" not in text
    assert text.count("[gizli e-posta]") == 3


def test_assumptions_come_last():
    text = render("Ürünler:", SALES, sales(1), ["2025 alındı.", "Varsayım: Adede göre."], "2025")
    assert text.split("\n")[-2:] == ["Varsayım: 2025 alındı.", "Varsayım: Adede göre."]


def test_bad_assumptions_are_replaced_once():
    bad = ["Ciro 5.000.000 TL.", "www.x.co", ""]
    assert render("{n}", COUNT, result(["n"], (1,)), bad, "") == f"1\n{UNKNOWN_ASSUMPTION}"


@pytest.mark.parametrize("name", ["www.evil.co adresine bakın", "a@b.com", "x" * 61, ""])
def test_unsafe_column_name_gets_a_neutral_header(name):
    rows = result(["n", name], (1, 2))
    assert render("", COUNT, rows, [], "") == "Sipariş sayısı | Sütun 2\n1. 1 | 2"


@pytest.mark.parametrize("v,k,s", [
    (0.30000000000000004, "metin", "0,3"), (1234.5, "tarih", "1.234,5"), (1234.5, "ay", "1.234,5"),
])
def test_float_in_a_text_kind_is_written_in_turkish(v, k, s):
    assert format_value(v, k) == s


@pytest.mark.parametrize("prefix", ["VARSAYIM:", "varsayım:", "Varsayim:", "VARSAYİM:"])
def test_assumption_prefix_is_not_doubled(prefix):
    text = render("{n}", COUNT, result(["n"], (1,)), [f"{prefix} Adede göre."], "")
    assert text == "1\nVarsayım: Adede göre."


@pytest.mark.parametrize("empty", ["-", "…", "2025", "Yok", "yoktur.", "Varsayım: YOK"])
def test_assumption_that_says_nothing_is_dropped(empty):
    assert render("{n}", COUNT, result(["n"], (1,)), [empty], "2025") == "1"


def test_assumption_that_starts_with_none_is_kept():
    assert render("{n}", COUNT, result(["n"], (1,)), ["Yok sayılan sipariş yoktur."], "") == \
        "1\nVarsayım: Yok sayılan sipariş yoktur."


def test_pipe_does_not_add_a_column_to_the_list():
    columns = [ColumnFormat("urun", "Ürün | Ad", "metin")]
    text = render("Ürün: {urun}", columns, result(["urun"], ("A|B",), ("C",)), [], "")
    assert text == "Ürün: A|B\nÜrün / Ad\n1. A/B\n2. C"


def test_single_row_with_an_unused_column_also_shows_the_list():
    text = render("En çok ciro: {urun}.", SALES, sales(1), [], "")
    assert text == "En çok ciro: Ürün 1.\nÜrün | Ciro\n1. Ürün 1 | 10,00 TL"


def test_code_notes_follow_assumptions_without_the_model_checks():
    note = "Kupon YAZ10 arandı.\n" + "x" * 300
    text = render("{n}", COUNT, result(["n"], (1,)), ["İptaller dahil."], "", notes=[note, "a@b.com"])
    assert text.split("\n") == ["1", "Varsayım: İptaller dahil.", "Varsayım: Kupon YAZ10 arandı. " + "x" * 300,
                                "Varsayım: [gizli e-posta]"]


def test_code_notes_are_shown_for_an_empty_result():
    text = render("", COUNT, result(["n"]), [], "", notes=["Bugün 24 Aralık 2026 alındı."])
    assert text == f"{NOT_FOUND}\nVarsayım: Bugün 24 Aralık 2026 alındı."
