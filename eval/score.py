"""Sonuçların referansla karşılaştırılması."""

from datetime import date
from itertools import pairwise

# Ölçümde "bugün" sabittir: "geçen ay" Aralık 2025 olur ve verinin tamamı geçmişte kalır.
EVAL_TODAY = date(2026, 1, 15)
TOLERANCE = 0.01 + 1e-9  # küçük pay, 0,31 - 0,30 farkının ikilik sayıda 0,01'i aşmasını karşılar


def matches(result: list | None, reference: list, ordered: bool) -> bool:
    """`result`, `reference` ile aynı cevabı mı veriyor? İkisi de satır listesidir.

    Sütunlar ada göre değil değere göre eşleştirilir. Fazla sütun kabul edilir, eksik sütun edilmez.
    `ordered` ise sıra da aynı olmalıdır, ama eşit değerli satırlar kendi aralarında yer değiştirebilir.
    """
    if result is None or len(result) != len(reference):
        return False
    if not reference:
        return True
    groups = _tied_groups(reference) if ordered else [slice(None)]
    result_columns, reference_columns = list(zip(*result)), list(zip(*reference))

    def same(chosen: list[int]) -> bool:
        """Seçilen sütunlar, referansın baştan o kadar sütunuyla aynı satırları mı veriyor?"""
        found = list(zip(*(result_columns[i] for i in chosen)))
        wanted = list(zip(*reference_columns[:len(chosen)]))
        return all(_same_rows(found[group], wanted[group]) for group in groups)

    def search(chosen: list[int]) -> bool:
        """Referansın her sütunu için sırayla, henüz kullanılmamış bir sonuç sütunu arar."""
        if len(chosen) == len(reference_columns):
            return True
        tried = set()  # birbirinin aynısı olan sütunları yeniden denemek süreyi katlar
        for i, column in enumerate(result_columns):
            if i in chosen or column in tried:
                continue
            tried.add(column)
            if same([*chosen, i]) and search([*chosen, i]):
                return True
        return False

    return search([])


def _tied_groups(rows: list) -> list[slice]:
    """Sıralı listeyi, sıralama ölçüsü eşit olan ardışık satır gruplarına böler.

    Ölçünün hangi sütun olduğu yazılı değildir. Baştan sona artan ya da azalan sayı sütunları ölçü sayılır.
    Tek değerli sütun ölçü sayılmaz, yoksa sıraya hiç bakılmazdı.
    Ölçü bulunmazsa (örneğin aylara göre liste) her satır kendi yerinde olmalıdır.
    """
    keys = [column for column in zip(*rows)
            if all(map(_is_number, column)) and len(set(column)) > 1 and _is_sorted(column)]
    starts = [i for i in range(len(rows)) if i == 0 or not keys or any(key[i] != key[i - 1] for key in keys)]
    return [slice(start, end) for start, end in pairwise([*starts, len(rows)])]


def _is_sorted(column: tuple) -> bool:
    return all(a <= b for a, b in pairwise(column)) or all(a >= b for a, b in pairwise(column))


def _same_rows(found: list, wanted: list) -> bool:
    """İki liste, sıraya bakılmadan aynı satırları mı içeriyor?"""
    remaining = sorted(found, key=_sort_key)
    # İki taraf da sıralı olduğu için aranan satır hemen hemen her zaman kalanların en başındadır.
    for row in sorted(wanted, key=_sort_key):
        partner = next((i for i, other in enumerate(remaining) if all(map(_same_value, other, row))), None)
        if partner is None:
            return False
        del remaining[partner]
    return True


def _same_value(a, b) -> bool:
    """Sayılarda tolerans vardır. 1 ile "1" farklıdır, boş değer yalnızca boş değere eşittir."""
    return a == b or (_is_number(a) and _is_number(b) and abs(a - b) <= TOLERANCE)


def _is_number(value) -> bool:
    return isinstance(value, (int, float))


def _sort_key(row: tuple) -> list:
    """Python farklı türleri karşılaştıramaz. Önce boş değerler, sonra sayılar, sonra metinler gelir."""
    return [(0, 0) if value is None else (1, value) if _is_number(value) else (2, str(value)) for value in row]
