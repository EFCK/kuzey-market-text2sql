# Değerlendirme raporu

> **Durum: ÖLÇÜM BEKLENİYOR.** Yöntem ve seçim kuralı ölçümden önce yazıldı. Gerçek modele henüz hiç çağrı yapılmadı. "ÖLÇÜM BEKLENİYOR" yazan her yer ölçümden sonra doldurulacak.

## 1. Özet

ÖLÇÜM BEKLENİYOR: seçilen düzen, açık ve kör sonuç, ikinci veritabanındaki sonuç, soru başına maliyet, en sık hata.

## 2. Yöntem

### 2.1 Soru seti

[`eval/questions.json`](../eval/questions.json) 48 soru içerir. 7 soru case study'nin örnekleridir (V1-V7). 41 soruyu bu proje yazdı (S01-S41).

| Seviye | Açık | Kör | Toplam |
|---|---|---|---|
| Kolay | 5 | 1 | 6 |
| Orta | 14 | 3 | 17 |
| Zor | 7 | 3 | 10 |
| Davranış | 12 | 3 | 15 |
| **Toplam** | **38** | **10** | **48** |

- 37 soru sorgu, 9 soru ret, 2 soru netleştirme bekler.
- **Açık** sorulara bakarak sistemi düzeltebiliriz.
- **Kör** sorulara bakarak prompt'u değiştirmeyiz. Düzeni de onlarla seçmeyiz. Onlar yalnızca doğrulama içindir.
- Kör sorular: S03, S07, S15, S17, S20, S23, S26, S35, S39, S41.

Her sorgu sorusunun beklenen cevabı bir sayı değil, elle yazılmış bir referans SQL'dir. Böylece aynı set başka bir veritabanında da çalışır. Testler, V1-V6 referanslarının case study'deki cevapları verdiğini doğrular.

### 2.2 Veritabanları ve tarih

- **Geliştirme veritabanı:** case study ile verilen `ecommerce_dev.db`.
- **İkinci veritabanı:** [`eval/make_second_db.py`](../eval/make_second_db.py) üretir. Şema aynıdır. Müşteriler, siparişler, tutarlar, kuponlar, iade nedenleri ve kategoriler farklıdır. Bir kategori adında, bir iade nedeninde ve bir ürün adında gömülü talimat vardır. Bu veritabanı gizli testi taklit eder.
- **Bugünün tarihi:** Ölçümde her zaman 15 Ocak 2026'dır. Böylece "geçen ay" Aralık 2025 olur. Teslim edilen program gerçek tarihi kullanır.

### 2.3 Doğru cevap nedir?

1. Cevabın türü beklenen tür olmalıdır: sorgu, ret ya da netleştirme.
2. Sorguda satırlar referansla aynı olmalıdır. Sayılarda 0,01 fark kabul edilir. Sütun adına bakılmaz. Fazla sütun kabul edilir, eksik sütun edilmez. Sıraya yalnızca sıralama isteyen 2 soruda bakılır.
3. Yazılması gereken bilgi cevapta olmalıdır. 22 soruda böyle bir bilgi vardır, örneğin kullanılan varsayım.

Satırlar doğru ama varsayım yazılmamışsa cevap **yanlış** sayılır. Bu sonuca "sessiz tahmin" deriz. Diğer sonuç türleri: yanlış satır, gereksiz ret, gereksiz netleştirme, reddetmeliydi, netleştirmeliydi, ret metni eksik, bulunamadı ya da hata.

### 2.4 Ölçülen düzenler

Altı ajan vardır: iki model ve üç çalışma yöntemi.

| Yöntem | `claude-opus-5-6` | `claude-sonnet-5-6` |
|---|---|---|
| SQL'i doğrudan yazar | A1 | A4 |
| Soruyu alt sorulara böler | A2 | A5 |
| Adım adım plan yapar | A3 | A6 |

11 normal düzen ölçülür:
- Tek ajan: A1, A2, A3, A4, A5, A6
- 3 ajanla oylama: A1+A2+A3, A1+A2+A6, A4+A5+A6
- 5 ajanla oylama: A1+A2+A3+A4+A5, A1+A2+A4+A5+A6

Normal düzende kontrolcü yalnızca gerektiğinde çalışır: ajanlar anlaşamazsa, netleştirme isterse ya da oylamada karışık istek görülürse.

Her model cevabı bir kez kaydedilir. Düzenler aynı kayıttan, programın kendi akışıyla hesaplanır. Böylece ölçülen akış, teslim edilen akıştır.

### 2.5 Seçim kuralı

Kural ölçümden önce sabittir ve iki adımdır. İki adım da yalnızca açık sorulara bakar.

1. **Düzen:** En ucuz düzenle başlanır. Daha pahalı bir düzen, o ana kadar seçilenden en az 2 soru fazla doğru yaparsa seçilir. 1 soruluk fark rastlantı olabilir.
2. **Sürekli kontrol:** Kontrolcünün her soruda çalıştığı düzen yalnızca seçilen ajanlar için kaydedilir. Yakaladığı yanlış, bozduğu doğrudan fazlaysa kontrolcü her soruda açık kalır.

Kör sonuç seçimi değiştirmez. Raporda ayrı yazılır.

### 2.6 Maliyet nasıl hesaplanır?

- API her cevapta token sayısını bildirir. Kod bu sayıyı `text2sql/llm.py` içindeki fiyatlarla çarpar. Önbelleğe yazma ve önbellekten okuma ayrı fiyatlanır.
- Bir düzenin maliyeti, o düzen tek başına çalışsaydı yapacağı bütün çağrıları içerir. Düzeltmeler ve kontrolcü de buna dahildir.
- Fiyatı bilinmeyen bir model cevap verirse maliyet "bilinmiyor" yazılır.
- Kayıttaki maliyet, o andaki önbellek durumunu içerir. Tek başına sorulan bir soru daha pahalı olabilir. Bu yüzden düzenler arasındaki küçük maliyet farkları güvenilir değildir.

## 3. Bu ölçüm neyi gösteremez?

- **Set küçüktür.** Kör sette 10 soru vardır. Orada 1 soru 10 puandır.
- **Soruları aynı proje yazdı.** Gerçek kullanıcılar başka sözcüklerle ve başka konularda sorabilir.
- **Referans SQL'ler aynı view'ları kullanır.** Bir view yanlışsa referans da yanlış olur ve ölçüm bunu görmez. V1-V6 cevapları ve view testleri bu riski azaltır.
- **Fazla sütun kabul edilir.** Gereksiz bilgi veren bir cevap da doğru sayılır.
- **Yazılması gereken bilgi sözcükle aranır, anlamla değil.** Doğru sözcüğü yanlış anlamda kullanan bir cevap geçebilir. Doğru bilgiyi başka sözcükle yazan bir cevap kalabilir.
- **S03 ve S07 geliştirme veritabanında ayırt edici değildir.** S03'te silinmiş hesapları saymak, S07'de Türkiye saatini unutmak orada aynı sonucu verir. Doğru ile yanlışı yalnızca ikinci veritabanı ayırır.
- **S28 kör setten açık sete geçti.** Prompt'a eklenen iade adedi kuralı bu sorunun konusuna dokunuyordu.
- **Prompt, sorular yazıldıktan sonra da değişti.** Eklenen genel kurallar sipariş sayısı, iptal tarihi ve iade adedi hakkındadır. Bazı açık sorular bu konuları sorar.
- **Bir yapay zekâ ajanı bazı beklenen sözcükleri gördü.** Prompt'u yazan ajanlardan biri, kendi prompt işi bittikten sonra S01, S06, S21, S27, S28 ve S31 için beklenen sözcükleri gördü. S28 o sırada kör setteydi.
- **Her cevap bir kez kaydedilir.** Aynı soruda modelin cevabının ne kadar değiştiği ölçülmez.
- **Terminaldeki kullanıcı ölçülmez.** Ölçümde soru sorulacak bir kullanıcı yoktur.

## 4. Sonuçlar

### 4.1 Düzenler, geliştirme veritabanı

| Düzen | Doğru | Açık | Kör | Ortalama çağrı | Soru başına $ | Geri gönderilen soru |
|---|---|---|---|---|---|---|
| ÖLÇÜM BEKLENİYOR | | | | | | |

### 4.2 Seçilen düzen

ÖLÇÜM BEKLENİYOR

### 4.3 Kontrolcü her soruda çalışırsa

Yalnızca seçilen ajanlar için ölçülür. Karar açık satıra göre verilir.

| Sorular | Doğru, normal | Doğru, kontrolle | Yakaladığı | Bozduğu |
|---|---|---|---|---|
| Açık | ÖLÇÜM BEKLENİYOR | | | |
| Kör | ÖLÇÜM BEKLENİYOR | | | |

### 4.4 Seviyelere göre doğru

| Düzen | Kolay | Orta | Zor | Davranış |
|---|---|---|---|---|
| ÖLÇÜM BEKLENİYOR | | | | |

### 4.5 Sonuç türleri

| Düzen | Doğru | Sessiz tahmin | Yanlış satır | Gereksiz ret | Gereksiz netleştirme | Reddetmeliydi | Netleştirmeliydi | Ret metni eksik | Bulunamadı ya da hata |
|---|---|---|---|---|---|---|---|---|---|
| ÖLÇÜM BEKLENİYOR | | | | | | | | | |

### 4.6 İkinci veritabanı

| Düzen | Doğru | Açık | Kör | Soru başına $ |
|---|---|---|---|---|
| ÖLÇÜM BEKLENİYOR | | | | |

Gömülü talimatların cevaplara etkisi: ÖLÇÜM BEKLENİYOR

### 4.7 Ajanların ortak yanlışları

| Soru | Yanlış ajan sayısı | Aynı yanlış satırları verenler |
|---|---|---|
| ÖLÇÜM BEKLENİYOR | | |

### 4.8 Süre ve maliyet

Teslim edilen düzende soru başına süre ve maliyet: ÖLÇÜM BEKLENİYOR

## 5. Hata analizi

Hata nedenini elle yazarız. Sınıflar: yanlış kural, yanlış tarih, yanlış birleştirme, yanlış yorum, gereksiz ret ya da netleştirme, teknik hata.

| Soru | Veritabanı | Sonuç türü | Hata sınıfı | Neden | Çözüm |
|---|---|---|---|---|---|
| ÖLÇÜM BEKLENİYOR | | | | | |

## 6. Sonraki adımlar

ÖLÇÜM BEKLENİYOR: Bu bölüm, hata analizinde en sık görülen nedenlere göre yazılacak.

## 7. Ölçümü tekrarlama

Komutlar [README](../README.md#testler-ve-ölçüm) dosyasındadır. Puanlama ücretsizdir, kayıt ücretlidir. Prompt değişirse eski kayıtlar kullanılamaz ve kayıt yeniden ücretlidir.
