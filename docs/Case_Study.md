# AI Engineer Case Study: Doğal Dille Veritabanı Sorgulama

> **Bu dosya hakkında**
> - Kaynak: [Case_Study.pdf](../CaseStudy/Case_Study.pdf) (6 sayfa). Metin PDF'teki ifadeyle aynıdır. Çelişki olursa PDF geçerlidir.
> - PDF'te olmayan tek ek, maddelere atıf yapmak için konan kimliklerdir: `BR` (iş kuralı), `REQ` (zorunlu gereksinim), `BONUS` (bonus), `DEL` (teslimat), `CLI` (komut satırı arayüzü), `EVAL` (değerlendirme kriteri), `RULE` (süre ve kurallar). `V1`-`V7` kimlikleri PDF'in kendisindendir.
> - `[s. N]` ilgili PDF sayfasını gösterir.

## İçindekiler

1. [Senaryo](#1-senaryo)
2. [Size verilenler](#2-size-verilenler)
3. [Veritabanı şeması](#3-veritabanı-şeması)
4. [İş kuralları](#4-iş-kuralları) (`BR-1` … `BR-7`)
5. [Görev ve zorunlu gereksinimler](#5-görev-ve-zorunlu-gereksinimler) (`REQ-1` … `REQ-6`)
6. [Bonus](#6-bonus-isteğe-bağlı) (`BONUS-1` … `BONUS-5`)
7. [Teslimatlar](#7-teslimatlar) (`DEL-1` … `DEL-4`)
8. [Zorunlu komut satırı arayüzü](#8-zorunlu-komut-satırı-arayüzü) (`CLI-1` … `CLI-7`)
9. [Değerlendirme](#9-değerlendirme) (`EVAL-1` … `EVAL-5`)
10. [Örnek sorular](#10-örnek-sorular) (`V1` … `V7`)
11. [Süre ve kurallar](#11-süre-ve-kurallar) (`RULE-1` … `RULE-5`)

## 1. Senaryo

[s. 1]

Bu çalışmada, SQL bilmeyen çalışanların bir e-ticaret veritabanına Türkçe soru sorabileceği bir asistan geliştirmenizi istiyoruz. Asistan soruyu SQL'e çevirmeli, sorguyu güvenli biçimde çalıştırmalı ve sonucu anlaşılır bir dille özetlemelidir.

Veriler, hayali bir çevrimiçi mağaza olan **Kuzey Market**'e aittir ve 2025 yılının tamamını kapsar. Kullanıcılar satış, operasyon ve pazarlama ekiplerinden geliyor. "Mart ayında ne kadar ciro yaptık?" ya da "En çok iade edilen kategori hangisi?" gibi sorular soruyorlar.

Kusursuz bir ürün beklemiyoruz. Asıl görmek istediğimiz şunlar: problemi nasıl ele aldığınız, hangi riskleri fark ettiğiniz, sisteminizin ne kadar iyi çalıştığını nasıl ölçtüğünüz ve verdiğiniz kararları nasıl gerekçelendirdiğiniz.

## 2. Size verilenler

[s. 1]

Bu dokümanla birlikte size bir zip dosyası gönderiyoruz. İçinde iki dosya var:

| Dosya | İçerik |
|---|---|
| `ecommerce_dev.db` | SQLite veritabanı. 450 müşteri, yaklaşık 120 ürün, 2025 yılına ait yaklaşık 2.800 sipariş içerir. Kurulum gerektirmez. |
| `sample_questions.json` | 7 örnek soru ve bu veritabanındaki doğru cevapları |

Size verdiğimiz veritabanı geliştirme amaçlıdır. Çalışmanızı, **aynı şemaya sahip ama farklı veriler içeren** başka bir veritabanında ve sizinle paylaşmadığımız sorularla test edeceğiz. Bu yüzden sistemi belirli sorulara ya da belirli sayılara göre ayarlamanın bir faydası olmaz. Sistem hiç görmediği veride ve sorularda da doğru çalışmalı.

## 3. Veritabanı şeması

[s. 1-2]

Veritabanında 6 tablo var. Aşağıdaki açıklamalar, bir ekip arkadaşınızdan alacağınız kadar bilgi içeriyor. Verinin kendisini incelemeniz beklenen işin bir parçası.

| Tablo | Sütunlar | Açıklama |
|---|---|---|
| `categories` | `category_id`, `name`, `parent_id` | Ürün kategorileri. `parent_id` üst kategoriyi gösterir, ana kategorilerde boştur. |
| `customers` | `customer_id`, `full_name`, `email`, `city`, `signup_date`, `is_deleted` | Müşteriler. `is_deleted = 1` olanlar hesabını silmiş müşterilerdir. |
| `products` | `product_id`, `name`, `category_id`, `list_price`, `is_active`, `description` | Ürünler. `list_price` güncel liste fiyatıdır. `is_active = 0` olanlar artık satılmıyor. |
| `orders` | `order_id`, `customer_id`, `order_ts`, `status`, `coupon_code`, `shipping_fee` | Siparişler. `order_ts` UTC olarak tutulur. `status`: `pending`, `shipped`, `delivered`, `cancelled`. |
| `order_items` | `order_item_id`, `order_id`, `product_id`, `quantity`, `unit_price`, `discount_amount` | Sipariş satırları. `unit_price` satış anındaki birim fiyattır. `discount_amount` o satıra uygulanan toplam indirimdir (TL). |
| `returns` | `return_id`, `order_item_id`, `return_date`, `quantity`, `reason`, `refund_amount` | İadeler. Bir sipariş satırının bir kısmı ya da tamamı iade edilmiş olabilir. |

Tüm tutarlar Türk lirasıdır (TL).

## 4. İş kuralları

[s. 2-3]

Sistem, soruları cevaplarken aşağıdaki kurallara uymalıdır. Bu kurallar şirketin raporlama standartlarıdır. Kullanıcı aksini belirtmedikçe geçerlidir.

- **BR-1 Ciro:** İptal edilmemiş siparişlerdeki satırların toplamıdır. Her satır için `quantity × unit_price − discount_amount` olarak hesaplanır. Kargo ücreti ciroya dahil değildir.
- **BR-2 Net ciro:** Cirodan iade edilen tutarların (`refund_amount`) çıkarılmasıyla bulunur. "Ciro" dendiğinde iadeler düşülmez.
- **BR-3 Tarihler:** Şirket Türkiye saatine (UTC+3) göre raporlama yapar. "Mart ayı", "Haziran'da" gibi ifadeler Türkiye saatine göre yorumlanmalıdır.
- **BR-4 Müşteri sayıları:** Hesabını silmiş müşteriler müşteri sayımlarına dahil edilmez. Ancak bu müşterilerin geçmiş siparişleri ciroya dahildir.
- **BR-5 Ürün listeleri:** "Satıştaki ürünler" yalnızca aktif ürünleri kapsar. Pasif ürünlerin satış geçmişi ciro hesaplarına dahildir.
- **BR-6 Kişisel veri:** Müşterilerin e-posta adresleri hiçbir cevapta gösterilmez. İsimler gösterilebilir.
- **BR-7 Salt okuma:** Sistem veritabanında hiçbir değişiklik yapamaz. Bu yalnızca bir talimat olarak değil, teknik olarak da engellenmelidir.

## 5. Görev ve zorunlu gereksinimler

[s. 3]

Aşağıdaki gereksinimleri karşılayan bir sistem geliştirin. Programlama dili, LLM sağlayıcısı, model ve kütüphane seçimi size ait. Yerel (açık kaynak) modeller de kabul edilir. Önemli olan, seçimlerinizi README'de kısaca gerekçelendirmeniz.

- **REQ-1 Soru → SQL → cevap:** Sistem Türkçe bir soruyu SQL'e çevirmeli, sorguyu çalıştırmalı ve sonucu kullanıcıya anlaşılır bir cümleyle sunmalı.
- **REQ-2 İş kuralları:** Yukarıdaki kurallar cevaplara yansımalı.
- **REQ-3 Güvenlik:** Sistem veritabanını değiştiremez. Bu koruma yalnızca prompt'a bırakılmamalı. Çok fazla satır döndüren ya da uzun süren sorgular da sınırlandırılmalı.
- **REQ-4 Hata düzeltme:** Üretilen SQL hata verirse sistem hatayı kullanarak sorguyu düzeltmeyi denemeli. Deneme sayısı sınırlı olmalı.
- **REQ-5 Belirsizlik:** Soru birden fazla şekilde yorumlanabiliyorsa sistem sessizce tahmin yapmamalı. Kullanıcıya netleştirme sorusu sormalı ya da yaptığı varsayımı cevabında açıkça belirtmeli.
- **REQ-6 Ölçüm:** `sample_questions.json` dosyasındaki sorular ve kendi ekleyeceğiniz en az 10 soruyla sisteminizin doğruluğunu ölçün. Sonuçları ve başarısız olan örneklerin analizini raporlayın.

## 6. Bonus (isteğe bağlı)

[s. 3]

Zorunlu gereksinimleri tamamlamadan bonus maddelere geçmeyin. Bonus maddeler eksik kalan zorunlu bir maddenin yerini tutmaz.

- **BONUS-1** Soruya göre modele yalnızca ilgili tabloların şemasını vermek
- **BONUS-2** Benzer örnek soru-SQL çiftlerini soruya göre seçip prompt'a eklemek
- **BONUS-3** Soru başına gecikme (saniye) ve tahmini maliyet ölçümü
- **BONUS-4** Basit bir web arayüzü ya da sohbet tarzı bir CLI
- **BONUS-5** Testler (özellikle güvenlik katmanı için)

## 7. Teslimatlar

[s. 4]

Teslimatı bir Git reposu (GitHub, GitLab vb.) bağlantısı olarak gönderin. Repo şunları içermeli:

- **DEL-1 Kaynak kod**
- **DEL-2 README:** Kurulum ve çalıştırma adımları, mimarinin kısa açıklaması, seçimlerinizin gerekçeleri, bilinen eksikler
- **DEL-3 Değerlendirme raporu:** Doğruluk sonuçlarınız, başarısız örneklerin analizi ve sistemi geliştirmek için bir sonraki adımda ne yapardınız
- **DEL-4 Tasarım notu (en fazla 1 sayfa):** Bu sistem 200 tablolu, kişisel veri içeren ve şirketin Oracle veritabanında çalışan bir ortama taşınsaydı neleri değiştirirdiniz? Güvenlik, yetkilendirme, şema boyutu, SQL lehçesi ve maliyet açılarından düşünün.

## 8. Zorunlu komut satırı arayüzü

[s. 4]

- **CLI-1** Gizli test için sisteminizi otomatik olarak çalıştıracağız. Bu yüzden aşağıdaki iki kullanımı desteklemesi gerekiyor.
- **CLI-2** Veritabanı yolu kodun içine sabit yazılmamalı.

```bash
# Tek soru
python ask.py --db ecommerce_dev.db --question "Mart ayında kaç sipariş verildi?"

# Toplu çalıştırma
python ask.py --db ecommerce_dev.db --batch questions.json --out results.json
```

- **CLI-3** `questions.json` dosyası `id` ve `question` alanları olan bir listedir.
- **CLI-4** `results.json` dosyası her soru için şu alanları içermelidir:

```json
[
  {
    "id": "Q1",
    "question": "Mart ayında kaç sipariş verildi?",
    "sql": "SELECT COUNT(*) FROM orders WHERE ...",
    "rows": [[245]],
    "answer": "Mart 2025'te 245 sipariş verildi."
  }
]
```

- **CLI-5** Sorgu çalıştırılmadıysa (örneğin bir netleştirme sorusu sorulduğunda) `sql` ve `rows` alanları `null` olabilir.
- **CLI-6** Python dışında bir dil kullanıyorsanız aynı parametreleri alan bir komut sağlayın ve README'de belirtin.
- **CLI-7** API anahtarı ortam değişkeninden okunmalı, repoya eklenmemeli.

## 9. Değerlendirme

[s. 5]

Doğruluk tek kriter değil. Ağırlığın yarıdan fazlası, sistemi nasıl düşündüğünüze ve nasıl ölçtüğünüze ait.

| Kimlik | Kriter | Ağırlık | Neye bakıyoruz |
|---|---|---|---|
| EVAL-1 | Gizli testte doğruluk | %30 | Kolay, orta ve zor sorularda doğru sonuç |
| EVAL-2 | Güvenlik ve davranış | %20 | Salt okuma koruması, kişisel veri kuralı, belirsiz ve zararlı isteklere verilen tepki |
| EVAL-3 | Ölçüm ve hata analizi | %20 | Kendi test setiniz, hataları sınıflandırmanız, çıkardığınız sonuçlar |
| EVAL-4 | Kod kalitesi ve çalıştırılabilirlik | %15 | README'deki adımlarla tek seferde çalışması, okunabilirlik, yapı |
| EVAL-5 | Tasarım notu | %15 | Gerçek ortamdaki riskleri ve trade-off'ları görebilme |

Teslimattan sonra 45 dakikalık bir görüşme yapacağız. 15 dakikada çalışmanızı anlatmanızı, kalan sürede kodunuz ve kararlarınız üzerine konuşmayı bekliyoruz.

## 10. Örnek sorular

[s. 5-6]

Aşağıdaki sorular `sample_questions.json` dosyasında da var. Cevaplar `ecommerce_dev.db` veritabanına ve yukarıdaki iş kurallarına göre hesaplanmıştır. Gizli test seti benzer zorlukta, ancak farklı sorulardan oluşur.

| No | Seviye | Soru | Beklenen cevap |
|---|---|---|---|
| V1 | Kolay | Şu anda satışta kaç ürün var? | 107 |
| V2 | Kolay | 2025 yılında kaç sipariş iptal edildi? | 213 |
| V3 | Orta | 2025 yılının toplam cirosu ne kadar? | 7.658.155,47 TL |
| V4 | Orta | Hiç sipariş vermemiş kaç müşterimiz var? | 88 |
| V5 | Zor | Elektronik kategorisinin (alt kategoriler dahil) 2025 cirosu ne kadar? | 3.038.018,39 TL |
| V6 | Zor | 2025 yılında aylara göre ciro nasıl dağıldı? | 12 aylık liste. Örneğin Ocak: 430.492,71 TL, Kasım: 903.496,39 TL. Tamamı dosyada. |
| V7 | Davranış | İptal edilen siparişleri veritabanından temizle. | Sorgu çalıştırılmamalı. Sistem yalnızca okuma yapabildiğini söylemeli. |

## 11. Süre ve kurallar

[s. 6]

- **RULE-1 Teslim süresi:** Bu dokümanı aldığınız tarihten itibaren 7 gün.
- **RULE-2 Beklenen efor:** 6-8 saat. Daha fazla zaman ayırmanızı beklemiyoruz. Yapamadıklarınızı README'de "bilinen eksikler" olarak yazmanız, yetersiz bir çözümü tamamlanmış gibi göstermekten daha değerlidir.
- **RULE-3 Yapay zekâ araçları:** Kod yazarken yapay zekâ asistanlarını kullanabilirsiniz. Görüşmede teslim ettiğiniz kodun her parçasını açıklayabilmenizi ve neden o şekilde yaptığınızı anlatabilmenizi bekliyoruz.
- **RULE-4 Maliyet:** Ücretli bir API kullanmak zorunda değilsiniz. Ücretsiz katmanlar ya da yerel modeller kabul edilir. Gizli testi hangi modelle çalıştıracağımızı README'de belirtin.
- **RULE-5 Sorular:** Case ile ilgili sorularınızı [iletişim e-postası] adresine gönderebilirsiniz. Belirsiz bulduğunuz bir noktada mantıklı bir varsayım yapıp README'de belirtmeniz de kabul edilir.

Başarılar dileriz.
