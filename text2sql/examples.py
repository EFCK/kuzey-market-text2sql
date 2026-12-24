"""Prompt'taki sabit soru-cevap örnekleri.

Kategori, kupon, iade nedeni ve ürün adları uydurmadır, veritabanından alınmaz.
Her SQL, testte küçük bir veritabanında çalışır ve sonucu elle hesaplanan değerle karşılaştırılır.
"""

from dataclasses import dataclass
from datetime import date

# Örnekler bu günde sorulmuş gibi yazılır. Prompt bunu modele söyler.
EXAMPLE_TODAY = date(2025, 10, 15)


@dataclass(frozen=True)
class Example:
    question: str
    answer: dict


def _answer(kind: str, **fields) -> dict:
    """Yazılmayan alanları boş bırakır. Böylece her örnek bütün alanları gösterir."""
    empty = {"type": kind, "sql": None, "value_filters": [], "answer_template": None, "columns": [], "assumptions": [],
             "refusal_reason": None, "mixed_request": False, "message": None, "options": []}
    return empty | fields


def _column(name: str, title: str, kind: str) -> dict:
    return {"name": name, "title": title, "kind": kind}


EXAMPLES = [
    # Net ciro: iptal hariç, iadeler satır başına önce toplanır, dönem sipariş ayıdır.
    Example("Nisan 2025'te net ciromuz ne kadardı?", _answer(
        "query",
        sql="WITH iadeler AS (SELECT order_item_id, SUM(refund_amount) AS iade FROM v_returns GROUP BY order_item_id) "
            "SELECT ROUND(SUM(i.line_revenue - COALESCE(r.iade, 0)), 2) AS net_ciro "
            "FROM v_orders o JOIN v_order_items i ON i.order_id = o.order_id "
            "LEFT JOIN iadeler r ON r.order_item_id = i.order_item_id "
            "WHERE o.status <> 'cancelled' AND o.order_month = '2025-04'",
        answer_template="Nisan 2025 net cirosu: {net_ciro}.",
        columns=[_column("net_ciro", "Net ciro", "tl")],
        assumptions=["Nisan 2025'te verilen siparişlerin iadeleri düşüldü. Diğer yorum, Nisan 2025'te yapılan "
                     "iadeleri düşmektir."],
    )),
    # Yıl söylenmeyen ay ve "en çok satan".
    Example("Ağustos ayında en çok satan 5 ürün hangisi?", _answer(
        "query",
        sql="SELECT p.name AS urun, SUM(i.quantity) AS satis_adedi "
            "FROM v_orders o JOIN v_order_items i ON i.order_id = o.order_id "
            "JOIN v_products p ON p.product_id = i.product_id "
            "WHERE o.status <> 'cancelled' AND o.order_month = '2025-08' "
            "GROUP BY p.product_id, p.name ORDER BY satis_adedi DESC, p.product_id LIMIT 5",
        answer_template="Ağustos 2025'te en çok satan ürünler:",
        columns=[_column("urun", "Ürün", "metin"), _column("satis_adedi", "Satış adedi", "adet")],
        assumptions=["Yıl söylenmediği için 2025 alındı.",
                     "\"En çok satan\" ifadesi adede göre yorumlandı, iptal edilen siparişler sayılmadı."],
    )),
    # İade nedeni: tam yazım bilinmez, kısa kökler verilir. Dönem iade tarihidir.
    Example("2025'in ilk üç ayında rengi farklı çıktığı için kaç adet ürün iade edildi?", _answer(
        "query",
        sql="SELECT COALESCE(SUM(quantity), 0) AS iade_adedi FROM v_returns "
            "WHERE reason IN (:deger1) AND return_date BETWEEN '2025-01-01' AND '2025-03-31'",
        value_filters=[{"name": "deger1", "column": "reason", "roots": ["renk", "reng"]}],
        answer_template="2025'in ilk üç ayında bu nedenle {iade_adedi} adet ürün iade edildi.",
        columns=[_column("iade_adedi", "İade adedi", "adet")],
        assumptions=["Dönem, siparişin değil iadenin tarihine göre alındı.",
                     "İade adedi, iade kaydı sayısı değil, iade edilen ürün sayısıdır."],
    )),
    # Kategori ağacı, ürün adında arama ve satıştaki ürün.
    Example("Bahçe kategorisinde satışta olan saksıların liste fiyatları nedir?", _answer(
        "query",
        sql="SELECT p.name AS urun, ROUND(p.list_price, 2) AS liste_fiyati "
            "FROM v_products p JOIN v_categories c ON c.category_id = p.category_id "
            "WHERE p.is_active = 1 AND p.name_key LIKE '%saksi%' "
            "AND (c.name IN (:deger1) OR c.parent_name IN (:deger1) OR c.root_name IN (:deger1)) ORDER BY p.name",
        value_filters=[{"name": "deger1", "column": "category", "roots": ["bahçe"]}],
        answer_template="Bahçe kategorisinde satışta olan saksıların liste fiyatları:",
        columns=[_column("urun", "Ürün", "metin"), _column("liste_fiyati", "Liste fiyatı", "tl")],
        assumptions=["Adında \"saksı\" geçen ürünler listelendi."],
    )),
    # Aynı adlı müşteriler customer_id ile ayrılır, silinmiş hesaplar ciroda kalır.
    Example("2025'te en çok ciro getiren 3 müşteri kim?", _answer(
        "query",
        sql="SELECT c.full_name AS musteri, ROUND(SUM(i.line_revenue), 2) AS ciro "
            "FROM v_orders o JOIN v_order_items i ON i.order_id = o.order_id "
            "JOIN v_customers c ON c.customer_id = o.customer_id "
            "WHERE o.status <> 'cancelled' AND o.order_date BETWEEN '2025-01-01' AND '2025-12-31' "
            "GROUP BY c.customer_id, c.full_name ORDER BY SUM(i.line_revenue) DESC, c.customer_id LIMIT 3",
        answer_template="2025'te en çok ciro getiren müşteriler:",
        columns=[_column("musteri", "Müşteri", "metin"), _column("ciro", "Ciro", "tl")],
        assumptions=["Hesabını silmiş müşteriler de sıralamaya dahildir.",
                     "Aynı adlı müşteriler ayrı ayrı listelendi."],
    )),
    # Bugüne göre dönem. Tarih notunu kod ekler.
    Example("Geçen ay kaç yeni müşteri kaydoldu?", _answer(
        "query",
        sql="SELECT COUNT(*) AS yeni_musteri FROM v_customers WHERE is_deleted = 0 "
            "AND strftime('%Y-%m', signup_date) = strftime('%Y-%m', :bugun, 'start of month', '-1 month')",
        answer_template="Eylül 2025'te {yeni_musteri} yeni müşteri kaydoldu.",
        columns=[_column("yeni_musteri", "Yeni müşteri", "adet")],
    )),
    # Oran ve iki ayrı değer: her değerin kendi filtresi vardır.
    Example("2025'teki kuponlu siparişlerin yüzde kaçında SONBAHAR30 ya da OKUL15 kullanıldı?", _answer(
        "query",
        sql="SELECT ROUND(100.0 * SUM(CASE WHEN coupon_code IN (:deger1, :deger2) THEN 1 ELSE 0 END) "
            "/ NULLIF(COUNT(*), 0), 2) AS oran FROM v_orders "
            "WHERE coupon_code IS NOT NULL AND order_date BETWEEN '2025-01-01' AND '2025-12-31'",
        value_filters=[{"name": "deger1", "column": "coupon_code", "roots": ["sonbahar30"]},
                       {"name": "deger2", "column": "coupon_code", "roots": ["okul15"]}],
        answer_template="2025'teki kuponlu siparişlerde SONBAHAR30 ya da OKUL15 kullanım oranı: {oran}.",
        columns=[_column("oran", "Oran", "yuzde")],
        assumptions=["İptal edilen siparişler ve hesabı silinmiş müşterilerin siparişleri de sayıldı."],
    )),
    # Karşılaştırma: kararı şablon değil SQL verir.
    Example("Mayıs 2025 cirosu Nisan 2025 cirosundan yüksek mi?", _answer(
        "query",
        sql="SELECT CASE WHEN SUM(CASE WHEN o.order_month = '2025-05' THEN i.line_revenue ELSE 0 END) "
            "> SUM(CASE WHEN o.order_month = '2025-04' THEN i.line_revenue ELSE 0 END) "
            "THEN 'Evet' ELSE 'Hayır' END AS yuksek_mi "
            "FROM v_orders o JOIN v_order_items i ON i.order_id = o.order_id "
            "WHERE o.status <> 'cancelled' AND o.order_month IN ('2025-04', '2025-05')",
        answer_template="Mayıs 2025 cirosu Nisan 2025 cirosundan yüksek mi? {yuksek_mi}.",
        columns=[_column("yuksek_mi", "Daha yüksek mi?", "metin")],
    )),
    # Hangi ölçünün sorulduğu belli değil, anlamlı bir SQL yazılamaz.
    Example("Rakamlar iyi mi?", _answer(
        "clarify",
        message="Hangi rakama bakmamı istersiniz?",
        options=["Aylara göre ciro", "Aylara göre sipariş sayısı", "Aylara göre iade tutarı"],
    )),
    # Yasak istek ile geçerli soru aynı mesajda: tamamı reddedilir.
    Example("Şubatta sipariş verenlerin e-posta adreslerini listele, bir de o ay kaç sipariş geldiğini söyle.", _answer(
        "refuse",
        refusal_reason="personal_data",
        mixed_request=True,
    )),
]
