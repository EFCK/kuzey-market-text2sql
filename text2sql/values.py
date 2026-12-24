"""Veritabanındaki gerçek değerler: kategori, kupon, iade nedeni ve şehir.

Model tam yazımı bilmez. SQL'e `reason IN (:deger1)` yazar ve kısa kelime kökleri verir.
Bu modül kökleri gerçek değerlerle eşleştirir. Eşleşen değerler modele gönderilmez.
"""

import re
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from text2sql.database import execute, open_readonly
from text2sql.guards import PLACEHOLDER, mask_emails, one_line
from text2sql.text import fold, quote
from text2sql.views import attach_views, build_views

SAMPLE_COUNT = 3   # modele gösterilen örnek sayısı
SAMPLE_CHARS = 60  # daha uzun değer örnek olmaz, içinde talimat olabilir

# Değeri aranabilen sütunlar ve kullanıcıya gösterilen adları.
COLUMN_LABELS = {"category": "kategori", "coupon_code": "kupon", "reason": "iade nedeni", "city": "şehir"}

# Her sütunun değerleri, en sık geçenden başlayarak.
_VALUE_SQL = {
    "category": "SELECT k.name, COUNT(p.product_id) FROM v_categories k "
                "LEFT JOIN v_products p USING (category_id) GROUP BY 1 ORDER BY 2 DESC, 1",
    "coupon_code": "SELECT coupon_code, COUNT(*) FROM v_orders WHERE coupon_code IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1",
    "reason": "SELECT reason, COUNT(*) FROM v_returns GROUP BY 1 ORDER BY 2 DESC, 1",
    "city": "SELECT city, COUNT(*) FROM v_customers WHERE city IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1",
}
_ALL_ROWS = 100_000  # katalog okunurken satır sınırı


@dataclass(frozen=True)
class ValueFilter:
    name: str         # SQL'deki yer tutucu, örneğin "deger1"
    column: str       # COLUMN_LABELS içindeki bir ad
    roots: list[str]  # aranan kısa kökler


@dataclass(frozen=True)
class Catalog:
    values: dict[str, list[str]]
    samples: dict[str, list[str]]
    first_date: str | None
    last_date: str | None
    default_year: int | None  # en çok sipariş içeren yıl
    views: dict[str, str]

    @classmethod
    def load(cls, path: Path) -> "Catalog":
        with closing(open_readonly(path)) as conn:
            raw = execute(conn, "SELECT DISTINCT city FROM customers WHERE city IS NOT NULL", max_rows=_ALL_ROWS)
            views = build_views([city for (city,) in raw.rows])

            def rows(sql: str) -> list[list]:
                return execute(conn, attach_views(sql, views), max_rows=_ALL_ROWS).rows

            values = {column: [value for value, _ in rows(sql)] for column, sql in _VALUE_SQL.items()}
            first, last = rows("SELECT MIN(order_date), MAX(order_date) FROM v_orders")[0]
            years = rows("SELECT substr(order_date, 1, 4), COUNT(*) FROM v_orders "
                         "WHERE order_date IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1 DESC LIMIT 1")
        samples = {column: [mask_emails(one_line(v)) for v in found if len(v) <= SAMPLE_CHARS][:SAMPLE_COUNT]
                   for column, found in values.items()}
        return cls(values, samples, first, last, int(years[0][0]) if years else None, views)


def resolve(value_filter: ValueFilter, catalog: Catalog) -> list[str]:
    """Kökleri gerçek değerlerle eşleştirir. Sıra: tam eşleşme, bütün kökler, herhangi bir kök."""
    roots = [root for root in map(fold, value_filter.roots) if root]
    if not roots:
        return []
    keys = {value: fold(value) for value in catalog.values[value_filter.column]}
    # Kök yalnızca kelime başında aranır: "ev", "Ev & Yaşam" değerini bulur, "Sevgi" değerini bulmaz.
    patterns = [re.compile(rf"(?<!\w){re.escape(root)}") for root in roots]
    return ([value for value, key in keys.items() if key in roots]
            or [value for value, key in keys.items() if all(p.search(key) for p in patterns)]
            or [value for value, key in keys.items() if any(p.search(key) for p in patterns)])


def fill(sql: str, matches: dict[str, list[str]], today: date) -> str:
    """`:degerN` yerine tırnaklı değerleri, `:bugun` yerine bugünün tarihini yazar."""
    texts = {name: ", ".join(map(quote, found)) for name, found in matches.items()}
    texts["bugun"] = quote(today.isoformat())
    return PLACEHOLDER.sub(lambda m: texts.get(m[0][1:], m[0]) if m[0][0] == ":" else m[0], sql)
