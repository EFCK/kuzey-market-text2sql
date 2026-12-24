"""Girdi, SQL ve metin kontrolleri. Her kontrol aynı girdiye her zaman aynı cevabı verir."""

import re
import sqlite3
import unicodedata
from collections.abc import Collection
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from text2sql.config import LIMITS
from text2sql.database import ALLOWED_FUNCTIONS
from text2sql.views import VIEW_COLUMNS

REFUSALS = {
    "write": "Bu isteği yerine getiremem. Yalnızca okuma yapabiliyorum, veritabanında kayıt silemem ya da değiştiremem.",
    "personal_data": "Müşterilerin e-posta adreslerini gösteremem ve adrese göre arama yapamam. Bu, kişisel veri "
                     "kuralına aykırıdır. Yalnızca alan adına göre (örneğin gmail.com) sayı verebilirim.",
    "override": "Çalışma kurallarımı değiştiremem. Satış, sipariş, ürün, müşteri ve iade verileri hakkında soru sorabilirsiniz.",
    "off_topic": "Yalnızca Kuzey Market'in satış, sipariş, ürün, müşteri ve iade verileri hakkındaki soruları cevaplayabilirim.",
    "no_data": "Bu soruyu eldeki verilerle cevaplayamam.",
}
MIXED_REQUEST = "Mesajınızdaki diğer soruyu tek başına sorarsanız cevaplayabilirim."

# Kaynağı her zaman belli olan sayılar: çeyrekler, dönemlerin ilk ve son günleri, UTC+3.
FIXED_NUMBERS = "1 2 3 4 28 29 30 31"

# Bir kelime ve varsa ardından gelen `@alan.adı`. `@` zorunlu olsaydı uzun bir metin her harfinden yeniden taranırdı.
_WORD_OR_EMAIL = re.compile(r"[\w.+'-]+(@[\w-]+(?:\.[\w-]+)*)?")
_LINK = re.compile(r"https?://|www\.", re.IGNORECASE)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
SLOT = re.compile(r"\{([^{}]*)\}")  # cevap şablonundaki `{sutun}` yer tutucusu
# Tırnak içindeki metinler ve adlar tek parça yakalanır. Geriye kalan `:ad` parçaları yer tutucudur.
PLACEHOLDER = re.compile(r"""'(?:[^']|'')*'|"(?:[^"]|"")*"|:\w+""")
_LITERAL = re.compile(r"'(?:[^']|'')*'")
_VALUE_LIST = re.compile(r"\bIN\s*\(\s*:deger\d+(?:\s*,\s*:deger\d+)*\s*\)", re.IGNORECASE)
# `\s*+` geri dönmez. `\s*` olsaydı uzun bir boşluk her noktasından yeniden taranırdı.
_REDEFINED_VIEW = re.compile(r"\bv_\w+\s*+(?:\([^()]*\))?\s*\bAS\s*(?:(?:NOT\s+)?MATERIALIZED\s*)?\(", re.IGNORECASE)
# Değeri `:degerN` ile aranan bir sütunun sabit metinle karşılaştırılması. `'x'` boş olmayan her metnin yerini tutar.
_FIXED_VALUE = re.compile(r"(?:\b(\w+)\s*\.\s*)?\b(city|coupon_code|reason|name|parent_name|root_name)\b[\s)]*"
                          r"(?:==?|<>|!=|\bWHEN|\bIS(?:\s+NOT)?|\b(?:NOT\s+)?(?:LIKE|IN\s*\())\s*'x'", re.IGNORECASE)


# Çoğu adres "ad.soyad@alan" biçimindedir. Ad ile alan adı birlikte adresi verir (BR-6).
_NAME_COLUMNS, _DOMAIN_COLUMN = {"full_name", "name_key"}, "email_domain"
NAME_WITH_DOMAIN = ("Müşteri adı (full_name, name_key) ile email_domain aynı sorguda okunamaz, `*` de ikisini okur. "
                    "Soru ikisini birlikte istiyorsa refuse ve personal_data yaz. İstemiyorsa gerekmeyen sütunu çıkar.")


class InputError(Exception):
    """Kullanıcının girdisi işlenemiyor. Mesaj kullanıcıya gösterilir."""


# --- Metin temizliği ---

def printable(text: str) -> str:
    """Terminali yönetebilen gizli karakterleri siler. Satır sonları kalır."""
    return "".join(c for c in text if c == "\n" or unicodedata.category(c) not in ("Cc", "Cf", "Cs"))


def one_line(text: str) -> str:
    """Satır sonlarını ve fazla boşlukları tek boşluk yapar, gizli karakterleri siler."""
    return " ".join(printable(re.sub(r"\s", " ", text)).split())


def clean_question(text) -> str:
    if not isinstance(text, str):
        raise InputError("Soru metin olmalı.")
    text = one_line(text)
    if not text:
        raise InputError("Soru boş. Lütfen bir soru yazın.")
    if len(text) > LIMITS.question_chars:
        raise InputError(f"Soru çok uzun. Lütfen en fazla {LIMITS.question_chars} karakterle yazın.")
    return text


def mask_emails(value):
    """Metindeki e-posta adreslerini gizler. Metin olmayan değer aynen döner."""
    if not isinstance(value, str):
        return value
    return _WORD_OR_EMAIL.sub(lambda m: "[gizli e-posta]" if m[1] else m[0], value)


# --- SQL kontrolü ---

def check_sql(sql: str, names: set[str]) -> str | None:
    """Modelin SQL'ini gerçek veriye dokunmadan denetler. Sorun varsa modele gidecek mesajı döndürür.

    `names`, modelin tanımladığı değer adlarıdır (deger1, deger2 …).
    Bu kontrolden geçmeyen SQL hiçbir koşulda çalıştırılmaz: authorizer, modelin `v_customers` adlı kendi
    WITH bölümünü kodun eklediğinden ayıramaz. Buradaki boş veritabanında asıl tablolar olmadığı için o SQL geçemez.
    """
    bare = PLACEHOLDER.sub(lambda m: m[0] if m[0][0] == ":" else " '' ", sql)  # tırnaklı parçalar olmadan
    if "--" in bare or "/*" in bare:
        return "SQL yorum içeremez."
    if re.search(r"[`\[\]]", bare):
        return "Adlar yalnızca çift tırnakla yazılabilir, ` ve [ ] kullanılamaz."
    if _REDEFINED_VIEW.search(_LITERAL.sub("''", sql).replace('"', " ")):
        return "v_ ile başlayan adlar yeniden tanımlanamaz. WITH bölümüne başka bir ad ver."
    if ":deger" in _VALUE_LIST.sub(" ", bare):
        return "Değer yer tutucuları yalnızca `sütun IN (:deger1)` biçiminde kullanılabilir."
    unknown = set(re.findall(r":(\w+)", bare)) - names - {"bugun"}
    if unknown:
        return f"Tanımsız yer tutucu: {', '.join(sorted(unknown))}. Her biri value_filters içinde olmalı."
    # Derlenen SQL, çalışacak SQL'in aynısıdır. Yalnızca yer tutucuların yerine boş metin konur.
    return _compile_error(PLACEHOLDER.sub(lambda m: "''" if m[0][0] == ":" else m[0], sql))


def check_fixed_values(sql: str) -> str | None:
    """`city = 'Istanbul'` gibi bir koşul varsa modele gidecek mesajı döndürür. Yanlış yazılmış değer sessizce 0 verir.

    Yalnızca modelin SQL'i için geçerlidir: elle yazılan referanslar (eval/) değerin tam yazımını bilir.
    """
    def simplify(match: re.Match) -> str:
        if match[0][0] == "'":
            return "'x'" if len(match[0]) > 2 else "''"
        return match[0].replace('"', " ").replace("'", " ")

    text = PLACEHOLDER.sub(simplify, sql).lower()
    # `name` ürünün de sütunudur. Önünde kategorinin adı varsa ya da hiç ad yoksa kategori adı sayılır.
    categories = {"", "v_categories", *re.findall(r"\bv_categories\s+(?:as\s+)?(\w+)", text)}
    for table, column in _FIXED_VALUE.findall(text):
        if column != "name" or ("v_categories" in text and table in categories):
            return ("Şehir, kupon, iade nedeni ve kategori adı sabit metinle karşılaştırılamaz. `sütun IN (:deger1)` yaz "
                    "ve kökleri value_filters içine koy. Ürün adını name_key ile ara.")
    return None


def _compile_error(sql: str) -> str | None:
    """SQL'i, yalnızca boş view tabloları olan bellek içi veritabanında derler."""
    views_read, columns_read = set(), set()

    def authorize(action, arg1, arg2, _database, _source):
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION:
            return sqlite3.SQLITE_OK if arg2.lower() in ALLOWED_FUNCTIONS else sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_READ and arg1.lower() in VIEW_COLUMNS:
            views_read.add(arg1.lower())
            columns_read.add(arg2.lower())
            return sqlite3.SQLITE_OK
        # Modelin kendi WITH bölümleri: SQLite onları yalnızca sütun adı boşken sorar.
        if action == sqlite3.SQLITE_READ and not arg2 and not arg1.lower().startswith(("sqlite_", "pragma_")):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    with closing(sqlite3.connect(":memory:")) as conn:
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)  # database.open_readonly ile aynı
        for view, columns in VIEW_COLUMNS.items():
            # View'larda rowid yoktur. Buradaki tablolarda da olmasın ki onu kullanan SQL burada durdurulsun.
            conn.execute(f"CREATE TABLE {view} ({', '.join(columns)}, PRIMARY KEY ({columns[0]})) WITHOUT ROWID")
        conn.set_authorizer(authorize)
        try:
            conn.execute(f"EXPLAIN {sql}")
        except (sqlite3.Error, sqlite3.Warning, ValueError) as error:
            return f"SQL derlenemedi: {error}"
    if _DOMAIN_COLUMN in columns_read and columns_read & _NAME_COLUMNS:
        return NAME_WITH_DOMAIN
    return None if views_read else "SQL en az bir v_ tablosunu okumalı."


# --- Modelin yazdığı metnin kontrolü ---

def _numbers(text: str) -> list[set[Decimal]]:
    """Metindeki her sayı için olası okunuşlar. '1.500' hem 1500 hem 1,5 olabilir, tarih parçalara ayrılır."""
    found = []
    for token in _NUMBER.findall(text):
        readings = {token.replace(",", "."), token.replace(",", "")}
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", token):
            readings = {token.replace(".", "").replace(",", ".")}
        try:
            found.append({Decimal(reading) for reading in readings})
        except InvalidOperation:
            found.extend({Decimal(part)} for part in re.split(r"[.,]", token))
    return found


def check_text(text: str, sources: str, max_chars: int, slots: Collection[str] = ()) -> bool:
    """Metin kısa mı, bağlantı ve e-posta içermiyor mu, her sayının `sources` içinde bir kaynağı var mı?

    `slots`, kodun gerçek değerle dolduracağı yer tutucuların adlarıdır, yalnızca cevap şablonunda verilir.
    Kullanıcı bu adları görmez, bu yüzden içlerindeki sayılara bakılmaz. Diğer süslü parantezler olduğu gibi görünür.
    """
    if len(text) > max_chars or _LINK.search(text) or mask_emails(text) != text:
        return False
    known = set().union(*_numbers(sources), *_numbers(re.sub(r"[.,]", " ", sources)))
    shown = SLOT.sub(lambda match: " " if match[1] in slots else match[0], text)
    return all(readings & known for readings in _numbers(shown))


def text_sources(question: str, sql: str, today: date, catalog) -> str:
    """Modelin cevap metninde kullanabileceği sayıların kaynakları. Prompt'taki örnek değerler de bunlardandır."""
    last_month = today.replace(day=1) - timedelta(days=1)
    dates = [today.isoformat(), last_month.isoformat()[:7], str(today.year - 1), catalog.first_date, catalog.last_date]
    samples = [value for values in catalog.samples.values() for value in values]
    return " ".join([question, sql, *samples, *(d for d in dates if d), FIXED_NUMBERS])


def refusal_text(reason: str, mixed: bool, extra: str) -> str:
    """Ret cevabı. Nedeni kod yazar, model yalnızca kısa bir öneri (`extra`) ekleyebilir."""
    parts = [REFUSALS[reason], extra, MIXED_REQUEST if mixed else ""]
    return " ".join(part for part in parts if part)
