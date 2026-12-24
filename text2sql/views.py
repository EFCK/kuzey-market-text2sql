"""Temizlenmiş view katmanı.

View'lar veritabanında oluşturulmaz. Kullanılanlar, modelin SQL'inin başına WITH bölümü olarak eklenir.
Bu yüzden veritabanı değişmez ve ortaya çıkan SQL her SQLite bağlantısında tek başına çalışır.
"""

import re

from text2sql.text import TURKISH, fold, quote

VIEW_COLUMNS: dict[str, tuple[str, ...]] = {
    "v_orders": ("order_id", "customer_id", "order_ts", "order_date", "order_month",
                 "status", "coupon_code", "shipping_fee"),
    "v_order_items": ("order_item_id", "order_id", "product_id", "quantity",
                      "unit_price", "discount_amount", "line_revenue"),
    "v_customers": ("customer_id", "full_name", "name_key", "city", "email_domain", "signup_date", "is_deleted"),
    "v_products": ("product_id", "name", "name_key", "category_id", "list_price", "is_active"),
    "v_categories": ("category_id", "name", "parent_id", "parent_name", "root_name"),
    "v_returns": ("return_id", "order_item_id", "return_date", "quantity", "reason", "refund_amount"),
}

PROVINCES = """
Adana Adıyaman Afyonkarahisar Ağrı Aksaray Amasya Ankara Antalya Ardahan Artvin Aydın Balıkesir Bartın Batman
Bayburt Bilecik Bingöl Bitlis Bolu Burdur Bursa Çanakkale Çankırı Çorum Denizli Diyarbakır Düzce Edirne Elazığ
Erzincan Erzurum Eskişehir Gaziantep Giresun Gümüşhane Hakkari Hatay Iğdır Isparta İstanbul İzmir Kahramanmaraş
Karabük Karaman Kars Kastamonu Kayseri Kilis Kırıkkale Kırklareli Kırşehir Kocaeli Konya Kütahya Malatya Manisa
Mardin Mersin Muğla Muş Nevşehir Niğde Ordu Osmaniye Rize Sakarya Samsun Siirt Sinop Sivas Şanlıurfa Şırnak
Tekirdağ Tokat Trabzon Tunceli Uşak Van Yalova Yozgat Zonguldak
""".split()
_PROVINCE_BY_KEY = {fold(name): name for name in PROVINCES}

_WITH = re.compile(r"\s*WITH\b(\s+RECURSIVE\b)?", re.IGNORECASE)


def _name_key(column: str) -> str:
    """fold() işlevinin harf dönüşümünü SQL ifadesi olarak yazar."""
    for letter, plain in TURKISH.items():
        column = f"replace({column}, '{letter}', '{plain}')"
    return f"lower({column})"


def _city(raw_cities: list[str]) -> str:
    """Farklı yazılmış şehir adlarını tek yazıma indiren SQL ifadesi (DATA-2)."""
    fixes = [(raw, _PROVINCE_BY_KEY[fold(raw)]) for raw in raw_cities if fold(raw) in _PROVINCE_BY_KEY]
    cases = " ".join(f"WHEN {quote(raw)} THEN {quote(name)}" for raw, name in fixes if raw != name)
    return f"CASE city {cases} ELSE trim(city) END" if cases else "trim(city)"


def build_views(raw_cities: list[str]) -> dict[str, str]:
    """Her view için bir SELECT gövdesi üretir. `raw_cities`, veritabanındaki farklı şehir yazımlarıdır.

    Asıl tablolar `main.` ile yazılır. Yoksa modelin `orders` adlı bir WITH bölümü view'ı kendine bağlar.
    """
    return {
        # order_ts UTC'dir, raporlama Türkiye saatiyledir (BR-3).
        "v_orders":
            "SELECT order_id, customer_id, datetime(order_ts, '+3 hours') AS order_ts, "
            "date(order_ts, '+3 hours') AS order_date, strftime('%Y-%m', order_ts, '+3 hours') AS order_month, "
            "status, coupon_code, shipping_fee FROM main.orders",
        "v_order_items":
            "SELECT order_item_id, order_id, product_id, quantity, unit_price, discount_amount, "
            "quantity * unit_price - discount_amount AS line_revenue FROM main.order_items",
        # Adresin kendisi hiçbir sütunda yoktur, yalnızca alan adı vardır (BR-6).
        "v_customers":
            f"SELECT customer_id, full_name, {_name_key('full_name')} AS name_key, {_city(raw_cities)} AS city, "
            "CASE WHEN email LIKE '%_@_%' AND email NOT LIKE '%@%@%' "
            "THEN lower(substr(email, instr(email, '@') + 1)) END AS email_domain, "
            "signup_date, is_deleted FROM main.customers",
        "v_products":
            f"SELECT product_id, name, {_name_key('name')} AS name_key, category_id, list_price, is_active "
            "FROM main.products",
        # Ana kategorinin üst adı kendi adıdır. NULL olsaydı `NOT (… OR parent_name IN (…))` ana kategorileri düşürürdü.
        "v_categories":
            "WITH RECURSIVE tree(category_id, name, parent_id, parent_name, root_name) AS ("
            "SELECT category_id, name, parent_id, name, name FROM main.categories WHERE parent_id IS NULL "
            "UNION ALL SELECT c.category_id, c.name, c.parent_id, t.name, t.root_name "
            "FROM main.categories c JOIN tree t ON c.parent_id = t.category_id) "
            "SELECT category_id, name, parent_id, parent_name, root_name FROM tree",
        "v_returns":
            "SELECT return_id, order_item_id, return_date, quantity, reason, refund_amount FROM main.returns",
    }


def attach_views(sql: str, views: dict[str, str]) -> str:
    """SQL'in kullandığı view'ları başına ekler. SQL kendi WITH bölümüyle başlıyorsa ikisini birleştirir."""
    sql = sql.strip().rstrip("; \n\t")
    used = [name for name in views if re.search(rf"\b{name}\b", sql, re.IGNORECASE)]
    if not used:
        return sql
    attached = ",\n".join(f"{name} AS ({views[name]})" for name in used)
    own_with = _WITH.match(sql)
    if own_with:
        recursive = " RECURSIVE" if own_with[1] else ""
        return f"WITH{recursive} {attached},\n{sql[own_with.end():].lstrip()}"
    return f"WITH {attached}\n{sql}"
