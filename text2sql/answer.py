"""Cevap metni. Model şablonu sorgu çalışmadan yazar, gerçek değerleri burada kod yerleştirir."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from text2sql.config import LIMITS
from text2sql.database import QueryResult
from text2sql.guards import SLOT, check_text, mask_emails, one_line
from text2sql.text import fold

NOT_FOUND = "Bu koşula uyan kayıt bulunamadı."
UNKNOWN_ASSUMPTION = "Soru birden fazla şekilde yorumlanabilir. Kullanılan yorum `sql` alanındaki sorgudadır."

_MONTHS = "Ocak Şubat Mart Nisan Mayıs Haziran Temmuz Ağustos Eylül Ekim Kasım Aralık".split()
_TURKISH_SEPARATORS = str.maketrans(",.", ".,")  # 1,234.5 -> 1.234,5
_PREFIX = re.compile(r"^(?:varsay[ıiİI]m:\s*)+", re.IGNORECASE)
_NOTHING = re.compile(r"[\W\d_]*(?:yok(?:tur)?[\W\d_]*)?")  # harf içermeyen ya da yalnızca "yok" diyen metin
_NAME_CHARS = 60  # başlık olarak gösterilen SQL sütun adının en fazla uzunluğu


@dataclass(frozen=True)
class ColumnFormat:
    name: str   # SQL'deki sütun adı
    title: str  # kullanıcıya gösterilen başlık
    kind: str   # tl, adet, yuzde, sayi, tarih, ay, metin


def _number(value, decimals: int) -> str:
    return f"{value:,.{decimals}f}".translate(_TURKISH_SEPARATORS)


def _short_number(value) -> str:
    """En fazla iki ondalık basamak, sondaki sıfırlar yazılmaz."""
    if isinstance(value, int):
        return f"{value:,}".translate(_TURKISH_SEPARATORS)
    # `+ 0` eksi sıfırı sıfır yapar.
    return _number(round(value, 2) + 0, 2).rstrip("0").rstrip(",")


def _date(value: str, kind: str) -> str:
    """'2025-12-31' -> '31 Aralık 2025', '2025-03' -> 'Mart 2025'. Uymayan metin aynen kalır."""
    pattern = r"(\d{4})-(\d\d)-(\d\d)" if kind == "tarih" else r"(\d{4})-(\d\d)"
    match = re.fullmatch(pattern, value)
    if not match:
        return value
    try:
        day = date(*map(int, match.groups()), *([1] if kind == "ay" else []))
    except ValueError:
        return value
    month_year = f"{_MONTHS[day.month - 1]} {day.year}"
    return month_year if kind == "ay" else f"{day.day} {month_year}"


def format_value(value, kind: str) -> str:
    """Bir değeri Türkçe biçimde tek satır olarak yazar. Türe uymayan değer olduğu gibi yazılır."""
    if value is None:
        return "yok"
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    if isinstance(value, str):
        value = one_line(value)
        return _date(value, kind) if kind in ("tarih", "ay") else value
    if kind == "tl":
        return f"{_number(round(value, 2) + 0, 2)} TL"
    if kind == "yuzde":
        text = _short_number(value)
        return f"-%{text[1:]}" if text.startswith("-") else f"%{text}"
    if kind in ("adet", "sayi"):
        return _short_number(value)
    # `metin`, `tarih`, `ay`: tam sayı olduğu gibi kalır, böylece yıl "2025" yazılır.
    return _short_number(value) if isinstance(value, float) else str(value)


def _safe(text: str, sources: str) -> bool:
    """Modelin yazdığı metin kullanıcıya gösterilebilir mi?"""
    return check_text(text, sources, LIMITS.template_chars)


def _title(column: ColumnFormat | None, name: str, position: int, sources: str) -> str:
    """Modelin başlığı, o geçmezse SQL'deki sütun adı, o da geçmezse sütunun sırası."""
    title = one_line(column.title) if column else ""
    if title and _safe(title, sources):
        return title
    name = one_line(name)
    # Ad da modelin metnidir. Sayıları SQL'de zaten geçtiği için kaynak olarak adın kendisi verilir.
    return name if name and check_text(name, name, _NAME_CHARS) else f"Sütun {position}"


def _row(cells) -> str:
    """Listenin bir satırı. Metindeki `|` fazladan sütun gibi görünmesin diye `/` olur."""
    return " | ".join(cell.replace("|", "/") for cell in cells)


def _list(result: QueryResult, titles: list[str], kinds: list[str]) -> list[str]:
    lines = [_row(titles)]
    for number, row in enumerate(result.rows[:LIMITS.shown_rows], 1):
        lines.append(f"{number}. {_row(map(format_value, row, kinds))}")
    total, shown = len(result.rows), min(len(result.rows), LIMITS.shown_rows)
    if result.truncated:
        lines.append(f"Sonuç kesildi: yalnızca ilk {total} satır alındı, ilk {shown} satır gösteriliyor.")
    elif total > shown:
        lines.append(f"Toplam {total} satır, ilk {shown} satır gösteriliyor.")
    return lines


def _body(template: str, columns: list[ColumnFormat], result: QueryResult, sources: str) -> list[str]:
    """Doldurulmuş şablon ve gerekiyorsa sonuç listesi."""
    formats = {column.name: column for column in columns}
    titles = [_title(formats.get(name), name, position, sources) for position, name in enumerate(result.columns, 1)]
    # Biçimi yazılmayan sütun düz metin sayılır.
    kinds = [formats[name].kind if name in formats else "metin" for name in result.columns]

    template = one_line(template)
    slots = set(SLOT.findall(template))
    # Kontrol doldurulmamış şablona yapılır: gerçek bir ürün adında sayı geçebilir.
    usable = (template and len(set(result.columns)) == len(result.columns)
              and slots <= set(result.columns) and check_text(template, sources, LIMITS.template_chars, slots))
    if not usable:
        return _list(result, titles, kinds)

    first = {name: format_value(value, kind) for name, value, kind in zip(result.columns, result.rows[0], kinds)}
    # Tek geçişte doldurulur: veritabanından gelen `{...}` metni yeniden doldurulmaz.
    lines = [SLOT.sub(lambda match: first[match[1]], template)]
    # Şablon her sütunu kullanmıyorsa liste de gösterilir, böylece hiçbir veri kaybolmaz.
    if len(result.rows) > 1 or result.truncated or slots != set(result.columns):
        lines += _list(result, titles, kinds)
    return lines


def clean_note(text: str) -> str:
    """Tek satır yapar. Baştaki "Varsayım:" silinir, onu kod ekler. "-" ya da "Yok" gibi bir metin boş sayılır."""
    text = _PREFIX.sub("", one_line(text)).strip()
    return "" if _NOTHING.fullmatch(fold(text)) else text


def render(template: str, columns: list[ColumnFormat], result: QueryResult,
           assumptions: list[str], sources: str, notes: Sequence[str] = ()) -> str:
    """Cevap metnini kurar. `sources`, model metnindeki sayıların kaynağı olan metindir.

    `notes`, kodun yazdığı varsayımlardır (bugünün tarihi, eşleşen değerler). Model metni
    kontrolünden geçmezler: gerçek değerlerdeki sayıları içerebilir ve uzun olabilirler.
    """
    empty = not result.rows or (len(result.rows) == 1 and all(value is None for value in result.rows[0]))
    lines = [NOT_FOUND] if empty else _body(template, columns, result, sources)

    checked = [clean_note(text) for text in assumptions]
    # Geri çevrilen varsayımın yerine genel cümle yazılır, böylece varsayım sessizce kaybolmaz.
    checked = [text if _safe(text, sources) else UNKNOWN_ASSUMPTION for text in checked if text]
    written = [text for text in map(clean_note, notes) if text]
    lines += [f"Varsayım: {text}" for text in dict.fromkeys(checked + written)]
    return mask_emails("\n".join(lines))
