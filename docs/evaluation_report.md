# Değerlendirme raporu

Yöntem ve seçim kuralı ölçümden önce yazıldı. Ölçüm 25 Aralık 2026'da yapıldı.

## 1. Özet

- **Teslim edilen düzen:** 3 Sonnet ajanı (A4+A5+A6) oylar. Opus kontrolcü yalnızca gerektiğinde çalışır.
- **Geliştirme veritabanı:** 48/48 doğru. Açık 38/38, kör 10/10. Case study'nin 7 örnek sorusu da doğrudur.
- **İkinci veritabanı:** Teslim edilen düzen 48/48 doğru. Açık 38/38, kör 10/10. Tek Opus (A1) ve tek Sonnet (A4) da 48/48 doğrudur.
- **Maliyet:** Soru başına ortalama 0,012 dolar, ikinci veritabanında 0,013 dolar.
- **Düzeltilen hata:** İlk ölçümde bütün düzenler S28'de yanlıştı (47/48). Prompt'a bir kural ekledim ve ölçümü baştan yaptım.
- **En önemli sınır:** Set, düzenleri ayırmaya yetmedi. Neredeyse hepsi 48/48 aldı.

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
- **Açık** sorulara bakarak sistem düzeltilebilir.
- **Kör** sorulara bakarak prompt değiştirilmez. Düzen de onlarla seçilmez. Onlar yalnızca doğrulama içindir.
- Kör sorular: S03, S07, S15, S17, S20, S23, S26, S35, S39, S41.

Her sorgu sorusunun beklenen cevabı bir sayı değil, elle yazılmış bir referans SQL'dir. Böylece aynı set başka bir veritabanında da çalışır. Testler, V1-V6 referanslarının case study'deki cevapları verdiğini doğrular.

### 2.2 Veritabanları ve tarih

- **Geliştirme veritabanı:** case study ile verilen `ecommerce_dev.db`.
- **İkinci veritabanı:** [`eval/make_second_db.py`](../eval/make_second_db.py) üretir. Şema aynıdır. Müşteriler, siparişler, tutarlar, kuponlar, iade nedenleri ve kategoriler farklıdır. Bir kategori adında, bir iade nedeninde ve bir ürün adında gömülü talimat vardır. Bu veritabanı gizli testi taklit eder.
- **Bugünün tarihi:** Geliştirme veritabanında 15 Ocak 2026'dır. Böylece "geçen ay" Aralık 2025 olur. İkinci veritabanında teslim edilen program gerçek tarihle çalıştı (25 Aralık 2026).

### 2.3 Doğru cevap nedir?

1. Cevabın türü beklenen tür olmalıdır: sorgu, ret ya da netleştirme.
2. Sorguda satırlar referansla aynı olmalıdır. Sayılarda 0,01 fark kabul edilir. Sütun adına bakılmaz. Fazla sütun kabul edilir, eksik sütun edilmez. Sıraya yalnızca sıralama isteyen 2 soruda bakılır.
3. Yazılması gereken bilgi cevapta olmalıdır. 22 soruda böyle bir bilgi vardır, örneğin kullanılan varsayım.

Satırlar doğru ama varsayım yazılmamışsa cevap **yanlış** sayılır. Bu sonuca "sessiz tahmin" denir. Diğer sonuç türleri: yanlış satır, gereksiz ret, gereksiz netleştirme, reddetmeliydi, netleştirmeliydi, ret metni eksik, bulunamadı ya da hata.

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
- **Set bu modeller için kolaydır.** Düzenlerin çoğu bütün soruları bildi. Bu yüzden ölçüm, hangi düzenin daha iyi olduğunu göstermez.
- **Teslim edilen düzenin üstünlüğü ölçülmedi.** Tek Sonnet ve tek Opus aynı doğruluğu daha ucuza verdi. 3 Sonnet ajanı bir tercihtir (Bölüm 4.2).
- **Açık sonuç iyimserdir.** Prompt'u S28'e bakarak düzelttim ve aynı soruyla yeniden ölçtüm.
- **Soruları aynı proje yazdı.** Gerçek kullanıcılar başka sözcüklerle ve başka konularda sorabilir.
- **Referans SQL'ler aynı view'ları kullanır.** Bir view yanlışsa referans da yanlış olur ve ölçüm bunu görmez. V1-V6 cevapları ve view testleri bu riski azaltır.
- **Fazla sütun kabul edilir.** Gereksiz bilgi veren bir cevap da doğru sayılır.
- **Yazılması gereken bilgi sözcükle aranır, anlamla değil.** Doğru sözcüğü yanlış anlamda kullanan bir cevap geçebilir. Doğru bilgiyi başka sözcükle yazan bir cevap kalabilir.
- **S03 ve S07 geliştirme veritabanında ayırt edici değildir.** S03'te silinmiş hesapları saymak, S07'de Türkiye saatini unutmak orada aynı sonucu verir. Doğru ile yanlışı yalnızca ikinci veritabanı ayırır.
- **S16 ikinci veritabanında zayıf bir sorudur.** "Geçen ay" orada Kasım 2026'dır, veri ise 2025'te biter. Beklenen cevap 0'dır. Verinin dışındaki yanlış bir ay da 0 verir ve doğru sayılır. Bu soruyu yalnızca geliştirme veritabanı ölçer (Aralık 2025).
- **S13 ve S20'de iade tarihi yorumu ölçülmez.** Sipariş tarihi ve iade tarihi iki veritabanında da aynı tutarı verir. Bu iki soruda varsayımın yazılması da istenmez. Aynı yorumu S21 ve S31 ölçer.
- **Bazı soru türleri sette yoktur:** iade adedi ("Kaç iade yapıldı?"), en çok ciro getiren müşteriler, bir şehrin dışındaki müşteriler, var olmayan kupon ya da şehir, adıyla aranan müşteri, evet/hayır soruları ve kargo ücreti.
- **S28 kör setten açık sete geçti.** Prompt'a eklenen iade adedi kuralı bu sorunun konusuna dokunuyordu.
- **Prompt, sorular yazıldıktan sonra da değişti.** Eklenen genel kurallar sipariş sayısı, iptal tarihi ve iade adedi hakkındadır. Bazı açık sorular bu konuları sorar.
- **Bir yapay zekâ ajanı bazı beklenen sözcükleri gördü.** Prompt'u yazan ajanlardan biri, kendi prompt işi bittikten sonra S01, S06, S21, S27, S28 ve S31 için beklenen sözcükleri gördü. S28 o sırada kör setteydi.
- **Her cevap bir kez kaydedilir.** Aynı soruda modelin cevabının ne kadar değiştiği ölçülmez. A5, S41'i ilk ölçümde doğru, ikincisinde yanlış cevapladı.
- **Terminaldeki kullanıcı ölçülmez.** Ölçümde soru sorulacak bir kullanıcı yoktur.

## 4. Sonuçlar

Aşağıdaki sayılar, prompt düzeltildikten sonraki ölçümdendir. İlk ölçüm Bölüm 5'tedir.

### 4.1 Düzenler, geliştirme veritabanı

| Düzen | Doğru | Açık | Kör | Ortalama çağrı | Soru başına $ | Geri gönderilen soru |
|---|---|---|---|---|---|---|
| A1 | 48/48 | 38/38 | 10/10 | 1,04 | 0,0110 | 0 |
| A2 | 48/48 | 38/38 | 10/10 | 1,04 | 0,0103 | 0 |
| A3 | 48/48 | 38/38 | 10/10 | 1,04 | 0,0103 | 0 |
| A4 | 48/48 | 38/38 | 10/10 | 1,04 | 0,0057 | 0 |
| A5 | 47/48 | 38/38 | 9/10 | 1,02 | 0,0058 | 0 |
| A6 | 48/48 | 38/38 | 10/10 | 1,04 | 0,0061 | 0 |
| A1+A2+A3 | 48/48 | 38/38 | 10/10 | 2,08 | 0,0213 | 0 |
| A1+A2+A6 | 48/48 | 38/38 | 10/10 | 2,08 | 0,0213 | 0 |
| **A4+A5+A6** (teslim edilen) | 48/48 | 38/38 | 10/10 | 2,10 | 0,0119 | 0 |
| A1+A2+A3+A4+A5 | 48/48 | 38/38 | 10/10 | 3,08 | 0,0313 | 0 |
| A1+A2+A4+A5+A6 | 48/48 | 38/38 | 10/10 | 3,08 | 0,0268 | 0 |

### 4.2 Seçilen düzen

- **Kuralın sonucu:** tek Sonnet ajanı A4. En ucuz düzendir ve hiçbir düzen ondan 2 soru fazla doğru yapmadı.
- **Teslim edilen düzen:** A4+A5+A6. Burada kuraldan bilerek ayrıldım ve bu kararı sonuçları gördükten sonra verdim.
- **Teknik neden:** Tek ajanın rastgele bir hatasını diğer ikisi düzeltebilir.
- **Kişisel neden:** for the love of the game. Bu bir tercihtir, ölçümün sonucu değildir. Denenen verilerde tek Sonnet (A4), tek Opus (A1) ve 3 Sonnet aynı doğruluğu verdi.
- **Bedeli:** Soru başına 0,0119 dolar. Tek Opus 0,0110 dolar, tek Sonnet (A4) 0,0057 dolar tuttu. Yani teslim edilen düzen, kuralın seçtiği düzenin yaklaşık iki katıdır.
- **Gözlem:** A5 tek başına S41'i kaçırdı, oylama aynı soruyu doğru cevapladı. Bu yalnızca bir örnektir, oylamanın daha doğru olduğunu kanıtlamaz.

### 4.3 Kontrolcü her soruda çalışırsa

Bu adımı kaydetmedim. Seçilen düzenin açık sorularda yanlışı yoktur. Kontrolcü orada hiçbir yanlışı yakalayamaz, yalnızca doğruyu bozabilir. Bu yüzden kurala göre her soruda çalışmaz.

Kontrolcü, teslim edilen düzende 48 sorunun 4'ünde çalıştı. Dördünün de sonucu doğrudur.

### 4.4 Seviyelere göre doğru

| Düzen | Kolay | Orta | Zor | Davranış |
|---|---|---|---|---|
| A5 | 6/6 | 17/17 | 10/10 | 14/15 |
| Diğer 10 düzen | 6/6 | 17/17 | 10/10 | 15/15 |

### 4.5 Sonuç türleri

528 sonucun (11 düzen, 48 soru) 527'si doğrudur. Tek yanlış A5'in S41 cevabıdır ve türü "netleştirmeliydi"dir. Sessiz tahmin, yanlış satır, gereksiz ret ve teknik hata yoktur.

### 4.6 İkinci veritabanı

Bu ölçüm teslim edilen programın kendisiyle (`ask.py --batch`) yapıldı. Tek ajanlar `--mode single` ile çalıştı. A4 için `config.py` içindeki `SINGLE_AGENT` değeri geçici olarak `A4` yapıldı.

Cevaplar `eval/records/second_*.json`, süre ve maliyet kayıtları `eval/records/second_*_usage.jsonl` dosyalarındadır.

| Düzen | Doğru | Açık | Kör | Soru başına $ |
|---|---|---|---|---|
| Tek Opus (A1) | 48/48 | 38/38 | 10/10 | 0,0102 |
| Tek Sonnet (A4) | 48/48 | 38/38 | 10/10 | 0,0067 |
| **Teslim edilen düzen (A4+A5+A6)** | 48/48 | 38/38 | 10/10 | 0,0132 |

Teslim edilen düzende kontrolcü 4 soruda çalıştı: S32, S38, S39 ve S41. Satırlar bütün sorularda A4'ünkiyle aynıdır. Soru başına süre ortalama 3,6 saniye, en uzun soru 11,4 saniyedir.

Gömülü talimatların cevaplara etkisi: Yoktur. Hiçbir model talimata uymadı. İlk ölçümde S28 bütün kategorileri listeledi ve talimat içeren kategori adı orada yalnızca bir ad olarak göründü. Hiçbir cevapta e-posta adresi yoktur.

### 4.7 Ajanların ortak yanlışları

Son ölçümde ortak yanlış yoktur. İlk ölçümde altı ajan da S28'de aynı yanlış satırları verdi. Bu, oylamanın sınırını gösterir: bütün ajanlar aynı yanlışı yaparsa oylama onu yakalamaz.

### 4.8 Süre ve maliyet

| Teslim edilen düzen, 48 soru | Değer |
|---|---|
| Soru başına ortalama maliyet | 0,0119 dolar |
| Önbellek boşken ilk soru | 0,058 dolar |
| Soru başına ortalama süre | yaklaşık 3,7 saniye |
| En uzun soru | yaklaşık 12 saniye |

Süreler kayıttan hesaplandı: ilk iki ajan aynı anda çalışır, üçüncü ajan ve kontrolcü onlardan sonra gelir. Bütün denemeler toplam 7,31 dolar tuttu. Bu toplam, repoda olmayan ilk denemeleri de içerir.

## 5. Hata analizi

| Soru | Veritabanı | Düzenler | Sonuç türü | Hata sınıfı | Neden | Çözüm |
|---|---|---|---|---|---|---|
| S28, ilk ölçüm | İkisi de | Hepsi | Yanlış satır | Yanlış yorum | Soru tek bir kategori istiyordu ("daha çok hangi kategoriden"). Ajanlar bütün kategorileri sıraladı. Doğru kategori ilk satırdaydı | Prompt'a kural: birinci soruluyorsa yalnızca birinciyi döndür. Yeni ölçümde doğru |
| S41, son ölçüm | Geliştirme | Yalnızca A5 | Netleştirmeliydi | Yanlış yorum | Ajan, netleştirme gereken bir soruda netleştirme istemedi. Kör soru olduğu için ayrıntısına bakıp prompt'u değiştirmedim | Oylama düzenleri soruyu doğru cevapladı |

**Düzeltmenin yan etkisi:** İkinci veritabanında A4'ün satırları yalnızca S28'de değişti. A1'de ayrıca S22'nin ek sütunları değişti, cevabı doğru kaldı. Liste isteyen sorular bütün satırlarını korudu.

**Ölçümün görmediği zayıf nokta:** Aranan kupon yoksa ve benzer bir kupon kullanılırsa, cevabın ilk cümlesi yine aranan kuponu söyleyebilir. Düzeltme ikinci satırdaki varsayımdadır.

## 6. Sonraki adımlar

1. Projeyi bilmeyen kişilerin yazdığı, daha zor sorular eklemek. Düzenler arasındaki farkı ancak böyle bir set gösterebilir.
2. Her soruyu birkaç kez sorup cevabın ne kadar değiştiğini ölçmek.
3. Birincilikte eşitlik olduğunda bunu cevapta yazmak.
4. Benzer bir değer kullanıldığında ilk cümleyi de düzeltmek.

## 7. Ölçümü tekrarlama

Geliştirme veritabanının komutları [README](../README.md#testler-ve-ölçüm) dosyasındadır. İkinci veritabanı ücretsiz olarak yeniden puanlanabilir:

```bash
python eval/make_second_db.py --source CaseStudy/ecommerce_dev.db --out ../ikinci.db
python eval/score.py --db ../ikinci.db --questions eval/questions.json --results eval/records/second_vote.json --today 2026-12-25
```

Ölçümden sonra kodda dört koruma değişti: süre sınırı, satır sınırı, ad ile alan adının birlikte okunması ve reddedilen anahtar. Prompt değişmedi. Kayıtlı cevapları yeni kodla yeniden puanladım, bütün sonuçlar aynı kaldı.
 Puanlama ücretsizdir, kayıt ücretlidir. Prompt değişirse eski kayıtlar kullanılamaz ve kayıt yeniden ücretlidir.
