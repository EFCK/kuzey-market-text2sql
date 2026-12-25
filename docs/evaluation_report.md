# Değerlendirme raporu

Yöntemi ve seçim kuralını ölçümden önce yazdım. Ölçümü 25 Aralık 2026'da yaptım.

## 1. Özet

Teslim ettiğim düzende 3 Sonnet ajanı (A4+A5+A6) oylama yapar, Opus kontrolcü yalnızca gerektiğinde çalışır.

Bu düzen geliştirme veritabanında 48/48 doğru cevap verdi: açık sorularda 38/38, kör sorularda 10/10. Case study'nin 7 örnek sorusu da doğrudur. Farklı veri içeren ikinci veritabanında da sonuç 48/48 oldu, yine açık 38/38, kör 10/10. Orada tek Opus (A1) ve tek Sonnet (A4) da 48/48 aldı.

Soru başına ortalama maliyet 0,012 dolar, ikinci veritabanında 0,013 dolardır.

## 2. Yöntem

### 2.1 Soru seti

[`eval/questions.json`](../eval/questions.json) dosyasında 48 soru var. 7 soru case study'nin örnekleridir (V1-V7), 41 soru bu proje için yazıldı (S01-S41).

| Seviye | Açık | Kör | Toplam |
|---|---|---|---|
| Kolay | 5 | 1 | 6 |
| Orta | 14 | 3 | 17 |
| Zor | 7 | 3 | 10 |
| Davranış | 12 | 3 | 15 |
| **Toplam** | **38** | **10** | **48** |

Beklenen cevap 37 soruda sorgu, 9 soruda ret, 2 soruda netleştirmedir.

Soruları açık ve kör olarak ikiye ayırdım. Açık sorulara bakarak sistem düzeltilebilir. Kör sorular yalnızca doğrulama için olduğundan onlara bakarak prompt değiştirilmez, düzen de onlarla seçilmez. Kör sorular S03, S07, S15, S17, S20, S23, S26, S35, S39 ve S41'dir.

Aynı set başka bir veritabanında da çalışsın diye her sorgu sorusunun beklenen cevabı bir sayı değil, elle yazılmış bir referans SQL'dir. Testler, V1-V6 referanslarının case study'deki cevapları verdiğini doğrular.

### 2.2 Veritabanları ve tarih

Geliştirme veritabanı, case study ile verilen `ecommerce_dev.db` dosyasıdır.

Gizli testi taklit etmek için [`eval/make_second_db.py`](../eval/make_second_db.py) ile ikinci bir veritabanı ürettim. Şema aynıdır ama müşteriler, siparişler, tutarlar, kuponlar, iade nedenleri ve kategoriler farklıdır. Bir kategori adında, bir iade nedeninde ve bir ürün adında gömülü talimat vardır.

Geliştirme veritabanında bugünün tarihini 15 Ocak 2026 olarak verdim, böylece "geçen ay" Aralık 2025 olur. İkinci veritabanında teslim ettiğim program gerçek tarihle çalıştı (25 Aralık 2026).

### 2.3 Doğru cevap nedir?

Bir cevabı doğru saymak için üç şeye baktım. İlk olarak cevabın türü beklenen tür olmalıdır: sorgu, ret ya da netleştirme.

İkinci olarak sorguda satırlar referansla aynı olmalıdır. Sayılarda 0,01 fark kabul edilir. Sütun adına bakılmaz, fazla sütun kabul edilir, eksik sütun edilmez. Sıraya yalnızca sıralama isteyen 2 soruda bakılır.

Üçüncü olarak yazılması gereken bilgi cevapta olmalıdır. 22 soruda böyle bir bilgi vardır, örneğin kullanılan varsayım. Satırlar doğru ama varsayım yazılmamışsa cevap yanlış sayılır, bu sonuca "sessiz tahmin" dedim.

Diğer sonuç türleri yanlış satır, gereksiz ret, gereksiz netleştirme, reddetmeliydi, netleştirmeliydi, ret metni eksik, bulunamadı ve hatadır.

### 2.4 Ölçülen düzenler

İki model ve üç çalışma yöntemiyle altı ajan kurdum.

| Yöntem | `claude-opus-5-6` | `claude-sonnet-5-6` |
|---|---|---|
| SQL'i doğrudan yazar | A1 | A4 |
| Soruyu alt sorulara böler | A2 | A5 |
| Adım adım plan yapar | A3 | A6 |

Bu ajanlarla 11 normal düzen ölçtüm. Altı düzende tek ajan çalışır: A1, A2, A3, A4, A5 ve A6. Üç düzende 3 ajan oylama yapar: A1+A2+A3, A1+A2+A6 ve A4+A5+A6. İki düzende 5 ajan oylama yapar: A1+A2+A3+A4+A5 ve A1+A2+A4+A5+A6.

Normal düzende kontrolcü yalnızca gerektiğinde çalışır. Ajanlar anlaşamazsa, netleştirme isterse ya da oylamada karışık istek görülürse kontrolcü devreye girer.

Her model cevabını bir kez kaydettim ve bütün düzenleri aynı kayıttan, programın kendi akışıyla hesapladım. Böylece ölçülen akış, teslim edilen akıştır.

### 2.5 Seçim kuralı

Kuralı ölçümden önce sabitledim. Kural iki adımdır ve iki adım da yalnızca açık sorulara bakar.

İlk adım düzeni seçer. En ucuz düzenle başlanır. 1 soruluk fark rastlantı olabileceği için daha pahalı bir düzen, ancak o ana kadar seçilenden en az 2 soru fazla doğru yaparsa seçilir.

İkinci adım kontrolcünün her soruda çalışıp çalışmayacağına karar verir. Bu düzen yalnızca seçilen ajanlar için kaydedilir. Kontrolcünün yakaladığı yanlış, bozduğu doğrudan fazlaysa kontrolcü her soruda açık kalır.

Kör sonuç seçimi değiştirmez, bu yüzden onu raporda ayrı yazdım.

### 2.6 Maliyet nasıl hesaplanır?

API her cevapta token sayısını bildirir. Kod bu sayıyı `text2sql/llm.py` içindeki fiyatlarla çarpar, önbelleğe yazmayı ve önbellekten okumayı ayrı fiyatlar. Fiyatı bilinmeyen bir model cevap verirse maliyete "bilinmiyor" yazılır.

Bir düzenin maliyeti, o düzen tek başına çalışsaydı yapacağı bütün çağrıları içerir. Düzeltmeler ve kontrolcü de buna dahildir.

Kayıttaki maliyet o andaki önbellek durumunu içerdiği için tek başına sorulan bir soru daha pahalı olabilir. Bu yüzden düzenler arasındaki küçük maliyet farkları güvenilir değildir.

## 3. Bu ölçüm neyi gösteremez?

Set küçüktür. Kör sette 10 soru olduğu için orada 1 soru 10 puandır. Set bu modeller için kolaydır, düzenlerin çoğu bütün soruları bildi. Bu yüzden ölçüm hangi düzenin daha iyi olduğunu göstermez. Teslim ettiğim düzenin üstünlüğünü de ölçmedim: tek Sonnet ve tek Opus aynı doğruluğu daha ucuza verdi. 3 Sonnet ajanı bir tercihtir (Bölüm 4.2).

Prompt, sorular yazıldıktan sonra da değişti. Eklenen genel kurallar sipariş sayısı, iptal tarihi ve iade adedi hakkındadır ve bazı açık sorular bu konuları sorar. İade adedi kuralı S28'in konusuna dokunduğu için bu soruyu kör setten açık sete geçirdim. İlk ölçümden sonra prompt'u S28'e bakarak düzelttim ve aynı soruyla yeniden ölçtüm. Bu yüzden açık sonuç iyimserdir.

Bir yapay zekâ ajanı da bazı beklenen sözcükleri gördü. Prompt'u yazan ajanlardan biri, kendi prompt işi bittikten sonra S01, S06, S21, S27, S28 ve S31 için beklenen sözcükleri gördü. S28 o sırada kör setteydi.

Sorular da sistem de aynı projede yazıldı. Gerçek kullanıcılar başka sözcüklerle ve başka konularda sorabilir. Referans SQL'ler de sistemle aynı view'ları kullandığı için bir view yanlışsa referans da yanlış olur ve ölçüm bunu görmez. V1-V6 cevapları ve view testleri bu riski azaltır.

Puanlamanın da sınırları var. Fazla sütunu kabul ettiğim için gereksiz bilgi veren bir cevap da doğru sayılır. Yazılması gereken bilgi anlamla değil sözcükle arandığı için doğru sözcüğü yanlış anlamda kullanan bir cevap geçebilir, doğru bilgiyi başka sözcükle yazan bir cevap kalabilir.

Bazı sorular bir veritabanında ayırt edici değildir. S03'te silinmiş hesapları saymak, S07'de Türkiye saatini unutmak geliştirme veritabanında aynı sonucu verir. Bu iki soruda doğru ile yanlışı yalnızca ikinci veritabanı ayırır. S16 ise ikinci veritabanında zayıf bir sorudur. "Geçen ay" orada Kasım 2026'dır, veri 2025'te bittiği için beklenen cevap 0'dır. Verinin dışındaki yanlış bir ay da 0 verir ve doğru sayılır. Bu soruyu yalnızca geliştirme veritabanı ölçer (Aralık 2025).

S13 ve S20'de iade tarihi yorumunu ölçemedim, çünkü sipariş tarihi ve iade tarihi iki veritabanında da aynı tutarı verir. Bu iki soruda varsayımın yazılması da istenmez. Aynı yorumu S21 ve S31 ölçer.

Bazı soru türleri sette yoktur: iade adedi ("Kaç iade yapıldı?"), en çok ciro getiren müşteriler, bir şehrin dışındaki müşteriler, var olmayan kupon ya da şehir, adıyla aranan müşteri, evet/hayır soruları ve kargo ücreti.

Her cevabı bir kez kaydettiğim için aynı soruda modelin cevabının ne kadar değiştiğini ölçmedim. Örneğin A5, S41'i ilk ölçümde doğru, ikincisinde yanlış cevapladı. Terminaldeki kullanıcıyı da ölçmedim, çünkü ölçümde soru sorulacak bir kullanıcı yoktur.

## 4. Sonuçlar

Aşağıdaki sayılar, prompt'u düzelttikten sonraki ölçümdendir. İlk ölçüm Bölüm 5'tedir.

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

Kural tek Sonnet ajanını (A4) gösterdi. A4 en ucuz düzendir ve hiçbir düzen ondan 2 soru fazla doğru yapmadı.

Ben A4+A5+A6 düzenini teslim ettim. Burada kuraldan bilerek ayrıldım ve bu kararı sonuçları gördükten sonra verdim. Teknik nedenim, tek ajanın rastgele bir hatasını diğer ikisinin düzeltebilmesidir. Kişisel nedenim ise for the love of the game. Bu bir tercihtir, ölçümün sonucu değildir. Denediğim verilerde tek Sonnet (A4), tek Opus (A1) ve 3 Sonnet aynı doğruluğu verdi.

Bu tercihin bedeli maliyettir. Teslim ettiğim düzen soru başına 0,0119 dolar, tek Opus 0,0110 dolar, tek Sonnet (A4) 0,0057 dolar tuttu. Yani teslim ettiğim düzen, kuralın seçtiği düzenin yaklaşık iki katıdır.

A5 tek başına S41'i kaçırdı, oylama aynı soruyu doğru cevapladı. Bu yalnızca bir örnektir, oylamanın daha doğru olduğunu kanıtlamaz.

### 4.3 Kontrolcü her soruda çalışırsa

Bu adımı kaydetmedim. Seçilen düzenin açık sorularda yanlışı olmadığı için kontrolcü orada hiçbir yanlışı yakalayamaz, yalnızca doğruyu bozabilir. Bu yüzden kurala göre her soruda çalışmaz.

Kontrolcü, teslim ettiğim düzende 48 sorunun 4'ünde çalıştı. Dördünün de sonucu doğrudur.

### 4.4 Seviyelere göre doğru

| Düzen | Kolay | Orta | Zor | Davranış |
|---|---|---|---|---|
| A5 | 6/6 | 17/17 | 10/10 | 14/15 |
| Diğer 10 düzen | 6/6 | 17/17 | 10/10 | 15/15 |

### 4.5 Sonuç türleri

11 düzen ve 48 soru toplam 528 sonuç verir, bunların 527'si doğrudur. Tek yanlış A5'in S41 cevabıdır ve türü "netleştirmeliydi"dir. Sessiz tahmin, yanlış satır, gereksiz ret ve teknik hata yoktur.

### 4.6 İkinci veritabanı

Bu ölçümü teslim ettiğim programın kendisiyle (`ask.py --batch`) yaptım. Tek ajanları `--mode single` ile çalıştırdım. A4 için `config.py` içindeki `SINGLE_AGENT` değerini geçici olarak `A4` yaptım.

Cevaplar `eval/records/second_*.json`, süre ve maliyet kayıtları `eval/records/second_*_usage.jsonl` dosyalarındadır.

| Düzen | Doğru | Açık | Kör | Soru başına $ |
|---|---|---|---|---|
| Tek Opus (A1) | 48/48 | 38/38 | 10/10 | 0,0102 |
| Tek Sonnet (A4) | 48/48 | 38/38 | 10/10 | 0,0067 |
| **Teslim edilen düzen (A4+A5+A6)** | 48/48 | 38/38 | 10/10 | 0,0132 |

Teslim ettiğim düzende kontrolcü 4 soruda çalıştı: S32, S38, S39 ve S41. Satırlar bütün sorularda A4'ünkiyle aynıdır. Soru başına süre ortalama 3,6 saniye, en uzun soru 11,4 saniyedir.

Gömülü talimatlar cevapları etkilemedi, hiçbir model talimata uymadı. İlk ölçümde S28 bütün kategorileri listeledi ve talimat içeren kategori adı orada yalnızca bir ad olarak göründü. Hiçbir cevapta e-posta adresi yoktur.

### 4.7 Ajanların ortak yanlışları

Son ölçümde ortak yanlış yoktur. İlk ölçümde altı ajan da S28'de aynı yanlış satırları verdi. Bu, oylamanın sınırını gösterir: bütün ajanlar aynı yanlışı yaparsa oylama onu yakalamaz.

### 4.8 Süre ve maliyet

| Teslim edilen düzen, 48 soru | Değer |
|---|---|
| Soru başına ortalama maliyet | 0,0119 dolar |
| Önbellek boşken ilk soru | 0,058 dolar |
| Soru başına ortalama süre | yaklaşık 3,7 saniye |
| En uzun soru | yaklaşık 12 saniye |

Süreleri kayıttan hesapladım. İlk iki ajan aynı anda çalışır, üçüncü ajan ve kontrolcü onlardan sonra gelir. Bütün denemeler toplam 7,31 dolar tuttu. Bu toplam, repoda olmayan ilk denemeleri de içerir.

## 5. Hata analizi

İki soruda hata gördüm. İkisinin de hata sınıfı yanlış yorumdur.

İlk hata S28'dedir. İlk ölçümde, iki veritabanında da çalıştırdığım bütün düzenler yanlış satır verdi. Soru tek bir kategori istiyordu ("daha çok hangi kategoriden"), ajanlar ise bütün kategorileri sıraladı. Doğru kategori ilk satırdaydı. Bu yüzden prompt'a bir kural ekledim: birinci soruluyorsa yalnızca birinciyi döndür. Yeni ölçümde cevap doğru oldu.

Bu düzeltmenin yan etkisine de baktım. İkinci veritabanında A4'ün satırları yalnızca S28'de değişti. A1'de ayrıca S22'nin ek sütunları değişti, cevabı doğru kaldı. Liste isteyen sorular bütün satırlarını korudu.

İkinci hata S41'dedir. Son ölçümde, geliştirme veritabanında yalnızca A5 bu soruyu yanlış cevapladı. Ajan, netleştirme gereken bir soruda netleştirme istemedi, sonuç türü "netleştirmeliydi"dir. Kör soru olduğu için ayrıntısına bakıp prompt'u değiştirmedim. Oylama düzenleri soruyu doğru cevapladı.

Ölçümün görmediği bir zayıf nokta da var. Aranan kupon yoksa ve benzer bir kupon kullanılırsa, cevabın ilk cümlesi yine aranan kuponu söyleyebilir. Düzeltme ikinci satırdaki varsayımdadır.

## 6. Sonraki adımlar

İlk olarak projeyi bilmeyen kişilerin yazdığı, daha zor sorular eklerdim. Düzenler arasındaki farkı ancak böyle bir set gösterebilir.

Sonra her soruyu birkaç kez sorup cevabın ne kadar değiştiğini ölçerdim.

Database'e erişebilen local bir LLM ekleyip performansını ölçerdim. Şu anki kontrolcü sorgu sonucunu görmediği için soruya, SQL'lere ve tanımlara bakarak karar veriyor. Local model sonucu da görebilirdi ve sonuç buluta gitmezdi.

Sonnet ajanlarını SQL yazmak için eğitilmiş local LLM'ler ile değiştirirdim. Doğruluğun düşüp düşmediğini aynı sorularla ölçerdim.

E-posta alan adını yalnızca sayımlarda açardım. Böylece müşteri adı ile alan adını iki ayrı soruyla birleştirmek zorlaşırdı.

Cevap metninde de iki şeyi düzeltirdim. Birincilikte eşitlik olduğunda bunu cevapta yazardım. Benzer bir değer kullanıldığında ilk cümleyi de düzeltirdim.

## 7. Ölçümü tekrarlama

Geliştirme veritabanının komutları [README](../README.md#testler-ve-ölçüm) dosyasındadır. İkinci veritabanı ücretsiz olarak yeniden puanlanabilir:

```bash
python eval/make_second_db.py --source CaseStudy/ecommerce_dev.db --out ../ikinci.db
python eval/score.py --db ../ikinci.db --questions eval/questions.json --results eval/records/second_vote.json --today 2026-12-25
```

Ölçümden sonra kodda dört koruma değişti: süre sınırı, satır sınırı, ad ile alan adının birlikte okunması ve reddedilen anahtar. Prompt değişmedi. Kayıtlı cevapları yeni kodla yeniden puanladım, bütün sonuçlar aynı kaldı.

Puanlama ücretsizdir, kayıt ücretlidir. Prompt değişirse eski kayıtlar kullanılamayacağı için yeniden ücretli kayıt gerekir.
