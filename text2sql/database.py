"""Veritabanına güvenli erişim.

Üç bağımsız kilit vardır: dosya salt okuma açılır, `query_only` açıktır ve
SQLite authorizer yalnızca izinli sütunların ve fonksiyonların okunmasına izin verir.
Bu kilitler SQL'i kimin yazdığına bakmaz.
"""

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from text2sql.config import LIMITS

# Okunabilen sütunlar. products.description listede yoktur: içinde güvenilmeyen metin var (DATA-1).
ALLOWED_COLUMNS = {
    "categories": {"category_id", "name", "parent_id"},
    "customers": {"customer_id", "full_name", "city", "signup_date", "is_deleted"},
    "products": {"product_id", "name", "category_id", "list_price", "is_active"},
    "orders": {"order_id", "customer_id", "order_ts", "status", "coupon_code", "shipping_fee"},
    "order_items": {"order_item_id", "order_id", "product_id", "quantity", "unit_price", "discount_amount"},
    "returns": {"return_id", "order_item_id", "return_date", "quantity", "reason", "refund_amount"},
}

# E-posta yalnızca v_customers view'ının içinde, alan adını hesaplamak için okunur (BR-6).
EMAIL_READER = "v_customers"

ALLOWED_FUNCTIONS = frozenset(
    "count sum avg min max total round abs coalesce ifnull nullif iif "
    "lower upper trim ltrim rtrim replace substr substring length instr like "
    "date datetime strftime julianday "
    "row_number rank dense_rank lag lead ntile first_value last_value group_concat".split()
)

# Çalışma hatalarından yalnızca bu sabit metinler aynen aktarılır. SQLite bazı hatalarda satırdaki değeri de
# yazar (örneğin json_each içinde: bad JSON path: '<müşteri adı>') ve hata metni modele gider.
_SAFE_ERRORS = {"integer overflow", "string or blob too big", "datatype mismatch"}


class QueryError(Exception):
    """Sorgu çalışmadı. Mesaj veri içermez, düzeltme için modele gönderilebilir."""


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[list]
    truncated: bool  # satır sınırı aşıldı, sonuç kesildi


def _authorize(action, arg1, arg2, _database, source) -> int:
    """SQLite, sorguyu derlerken her işlem için bu fonksiyona izin sorar."""
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION:
        return sqlite3.SQLITE_OK if (arg2 or "").lower() in ALLOWED_FUNCTIONS else sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_READ and _may_read(arg1.lower(), (arg2 or "").lower(), (source or "").lower()):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _may_read(table: str, column: str, source: str) -> bool:
    if table in ALLOWED_COLUMNS:
        if (table, column) == ("customers", "email"):
            return source == EMAIL_READER
        # COUNT(*) gibi sütun seçmeyen okumalarda sütun adı boştur.
        return column == "" or column in ALLOWED_COLUMNS[table]
    # Geriye WITH bölümleri kalır. SQLite onları yalnızca sütun adı boşken sorar.
    return column == "" and not table.startswith(("sqlite_", "pragma_"))


def open_readonly(path: Path) -> sqlite3.Connection:
    """Veritabanını salt okuma açar. Dosya yoksa oluşturmaz, FileNotFoundError verir."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Veritabanı dosyası bulunamadı: {path}")
    # as_uri(), yoldaki `?` ve `#` işaretlerini kodlar. Böylece yol `mode=ro` ayarını değiştiremez.
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    # Çift tırnak yalnızca ad içindir. Yoksa SQLite yanlış yazılmış "sutun" adını metin sayar ve toplam 0 çıkar.
    conn.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
    # Bozuk kodlanmış metin hata vermez. Python'un o hatası metnin kendisini de yazar.
    conn.text_factory = lambda raw: raw.decode("utf-8", "replace")
    conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, LIMITS.sqlite_length)
    conn.setlimit(sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH, LIMITS.like_length)
    conn.set_authorizer(_authorize)
    return conn


def _error_text(error: Exception) -> str:
    """Hatanın veri içermeyen açıklaması."""
    if str(error) in _SAFE_ERRORS:
        return str(error)
    return f"Sorgu çalışırken hata verdi ({getattr(error, 'sqlite_errorname', type(error).__name__)})."


def execute(conn: sqlite3.Connection, sql: str, *,
            timeout_s: float = LIMITS.timeout_s, max_rows: int = LIMITS.max_rows) -> QueryResult:
    """Tek bir sorguyu süre, satır ve boyut sınırıyla çalıştırır. Her hata QueryError olur."""
    deadline = time.monotonic() + timeout_s
    rows, size = [], 0
    # SQLite bu fonksiyonu birkaç adımda bir çağırır. True dönerse sorgu durur. Bir adımın içi kesilemez,
    # bu yüzden bir adımın işleyebileceği metin de sınırlıdır (open_readonly).
    conn.set_progress_handler(lambda: time.monotonic() > deadline, LIMITS.check_steps)
    try:
        cursor = conn.execute(sql)
        if cursor.description is None:
            raise QueryError("SQL bir sonuç döndürmüyor. Tek bir SELECT yazılmalı.")
        for row in cursor:  # satırlar tek tek okunur, böylece dev bir sonuç belleği doldurmadan durur
            size += sum(len(str(value)) for value in row)
            if size > LIMITS.result_chars:
                raise QueryError("Sonuç çok büyük. Daha az satır ya da sütun seç.")
            rows.append(list(row))
            if len(rows) > max_rows:  # bir fazlası, sonucun kesildiğini gösterir
                break
    except (sqlite3.Error, sqlite3.Warning, ValueError) as error:
        if time.monotonic() > deadline:
            raise QueryError(f"Sorgu süre sınırını ({timeout_s:g} saniye) aştı.") from None
        raise QueryError(_error_text(error)) from None  # asıl hata iz dökümünde de görünmesin
    finally:
        conn.set_progress_handler(None, 0)
    columns = [item[0] for item in cursor.description]
    return QueryResult(columns, rows[:max_rows], len(rows) > max_rows)
