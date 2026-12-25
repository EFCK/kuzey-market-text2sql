# Kuzey Market: Türkçe soru → SQL → cevap

Program Türkçe bir soruyu SQL'e çevirir ve sorguyu SQLite veritabanında salt okuma çalıştırır. Sonra sonucu bir cümleyle ve yaptığı varsayımlarla birlikte yazar.

> **Sonuç:** Teslim edilen düzen (3 Sonnet ajanı, gerektiğinde Opus kontrolcü) hem verilen veritabanında hem de farklı veri içeren ikinci bir veritabanında 48 sorunun 48'ini doğru cevapladı. 7 örnek soru da buna dahildir. Kalan 41 soru bu proje için yazıldı, bu yüzden gerçek kullanımda sonuç daha düşük olabilir. Ayrıntı ve sınırlar [değerlendirme raporundadır](docs/evaluation_report.md).

Aşağıdaki cevap, ölçümde kaydedilen gerçek model cevabıdır (S01). `…` ile kısaltılan yer view tanımıdır.

```
$ python ask.py --db CaseStudy/ecommerce_dev.db --question "Haziranda kaç sipariş iptal edilmiş?"
Haziran 2025'te 22 sipariş iptal edildi.
Varsayım: Yıl söylenmediği için 2025 alındı.
Varsayım: Veride iptal tarihi olmadığı için dönem sipariş tarihine göre seçildi.
Varsayım: Hesabı silinmiş müşterilerin siparişleri de sayıldı.

SQL:
WITH v_orders AS (SELECT … FROM main.orders)
SELECT COUNT(*) AS iptal_sayisi FROM v_orders WHERE status = 'cancelled' AND order_month = '2025-06'
```

## Kurulum

Kurulum için yalnızca [`uv`](https://docs.astral.sh/uv/getting-started/installation/) gerekir. Python 3.12'yi `uv` kendisi bulur, bilgisayarda yoksa indirir.

**1. `uv` kurun** (varsa bu adımı atlayın, sonra yeni bir terminal açın):

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Windows PowerShell'de: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`

**2. Projeyi indirin ve ortamı kurun:**

```bash
git clone https://github.com/EFCK/kuzey-market-text2sql.git
cd kuzey-market-text2sql
uv venv --python 3.12
source .venv/bin/activate
uv pip install -r requirements.txt
```

Windows PowerShell'de `source` satırı yerine `.venv\Scripts\activate` yazın. Bundan sonraki bütün komutlar bu klasörde ve bu ortam açıkken çalışır.

**3. API anahtarını ortam değişkenine yazın.** Anahtarı repoya eklemeyin.

```bash
export ANTHROPIC_API_KEY="anahtarınız"
```

Windows PowerShell'de: `$env:ANTHROPIC_API_KEY="anahtarınız"`

Anahtar yerine tarayıcıyla giriş de yapabilirsiniz. İkisi birden varsa anahtar kullanılır:

```bash
ant auth login   # `ant` komutunun kurulumu: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

**4. Deneyin.** Bu komut ücretli bir API çağrısı yapar (yaklaşık 0,06 dolar):

```bash
python ask.py --db CaseStudy/ecommerce_dev.db --question "Mart ayında kaç sipariş verildi?"
```

Program Python 3.12, 3.13 ve 3.14 ile denendi. Eski sürümde bunu yazıp durur. Tek dış kütüphane `anthropic` paketidir.

## Çalıştırma

```bash
# Tek soru
python ask.py --db CaseStudy/ecommerce_dev.db --question "Mart ayında kaç sipariş verildi?"

# Toplu çalıştırma
python ask.py --db CaseStudy/ecommerce_dev.db --batch CaseStudy/sample_questions.json --out results.json
```

Bu komutlar ücretli API çağrısı yapar.

- `--db`: SQLite dosyası. Zorunludur.
- `--batch`: `id` ve `question` alanları olan JSON listesi. `--out` ile birlikte kullanılır.
- `--mode`: `single`, `review` ya da `vote`. Yazılmazsa `vote` çalışır.

| `--mode` | Ne çalışır |
|---|---|
| `single` | Bir ajan (Opus) SQL yazar. Kontrolcü yalnızca ajan netleştirme isterse çalışır |
| `review` | Bir ajan (Opus) SQL yazar. Kontrolcü her soruda çalışır |
| `vote` (varsayılan) | Önce 2 Sonnet ajanı, anlaşamazlarsa üçüncüsü de SQL yazar. Çoğunluk çıkmazsa, netleştirme istenirse ya da karışık istek görülürse kontrolcü çalışır |

**Sonuç dosyası:** Her soru için `id`, `question`, `sql`, `rows` ve `answer` yazılır. Sorgu çalışmadıysa `sql` ve `rows` `null` olur. Dosya her sorudan sonra yenilenir. Bu yüzden yarıda kalan çalıştırmada biten cevaplar kaybolmaz.

**Reddedilen anahtar:** API anahtarı ya da hesabı reddederse (HTTP 401, 402, 403) toplu çalıştırma o soruda durur ve nedeni yazar. Kalan sorular sonuç dosyasında yer almaz.

**Kullanıcıya soru:** Program yalnızca tek soruda ve terminalde soru sorar. Toplu çalıştırma hiç cevap beklemez.

**Çıkış kodları:**

| Kod | Anlamı |
|---|---|
| 0 | Cevap yazıldı. Ret ve netleştirme de cevaptır. Toplu çalıştırma, bazı sorular cevaplanamasa da 0 verir |
| 1 | Tek soru cevaplanamadı |
| 2 | Program başlayamadı, sonuç dosyası yazılamadı ya da toplu çalıştırmada API anahtarı reddedildi |
| 130 | Kullanıcı programı durdurdu |

**Günlük:** Her soru `logs/usage.jsonl` dosyasına bir satır ekler. Satırda zaman, soru kimliği, düzen, süre, çağrı ve token sayısı, tahmini maliyet, cevap veren modeller ve teknik hata bulunur. Soru metni, SQL ve sonuç günlüğe yazılmaz.

### Sohbet sayfası (isteğe bağlı)

Aynı sistem tarayıcıda da kullanılabilir. Sayfa, Hugging Face'in Gradio kütüphanesiyle yapıldı. `ask.py` için Gradio gerekmez, bu yüzden ayrı bir dosyadan kurulur:

```bash
uv pip install -r requirements-web.txt
python web.py --db CaseStudy/ecommerce_dev.db
```

Komut, sayfanın adresini yazar (genellikle `http://127.0.0.1:7860`). `--port` ile başka bir port seçilebilir. Sayfa yalnızca bu bilgisayardan açılır.

- Birden çok sohbet açılabilir ve aralarında geçiş yapılabilir.
- Boş sohbette 5 temel ve 3 zor örnek soru görünür. Tıklanan soru kutuya yazılır, ama gönderilmez. Çünkü her soru ücretlidir.
- Önce cevap ve varsayımlar görünür. SQL kapalı bir bölümdedir, süre ve tahmini maliyet onun başlığında yazar.
- Sistem netleştirme sorusu sorarsa sonraki mesaj onun cevabı sayılır.

Aynı sunucu bir API de sunar. Her çağrı ücretlidir:

```python
from gradio_client import Client
Client("http://127.0.0.1:7860").predict("Şu anda satışta kaç ürün var?", api_name="/ask")
```

### Gizli test

Gizli test için `--mode` yazmayın. Varsayılan düzen `vote` çalışır: SQL'i 3 ajan `claude-sonnet-5-6` ile yazar, kontrolcü `claude-opus-5-6` kullanır. API bir isteği güvenlik nedeniyle geri çevirirse başka bir Claude modeline geçebilir. Cevap veren model günlükte yazar.

Toplu çalıştırmada bir soru ortalama 0,012-0,013 dolar tutar. Tek başına sorulan bir soru yaklaşık 0,06 dolardır, çünkü prompt önbelleğe yeniden yazılır. Bu sayılar ölçümden gelir.

### Testler ve ölçüm

Testler API anahtarı ve internet istemez:

```bash
uv pip install -r requirements-dev.txt
python -m pytest -q
```

İkinci veritabanı aynı şemada farklı veriler içerir. Betik var olan dosyanın üzerine yazmaz:

```bash
python eval/make_second_db.py --source CaseStudy/ecommerce_dev.db --out ../ikinci.db
```

Ölçümde önce model cevapları bir dosyaya kaydedilir. Kayıt ücretlidir. Puanlama bu dosyayı kullanır ve ücretsizdir.

Kayıt komutu, `--yes` yoksa çağrı yapmaz. Yalnızca eksik çağrı sayısını ve tahmini tutarı yazar:

```bash
python eval/record.py --db CaseStudy/ecommerce_dev.db --questions eval/questions.json --out eval/records/dev.jsonl
```

1. Kaydı başlatmak için aynı komuta `--max-cost TUTAR --yes` ekleyin. `TUTAR`, o çalıştırmanın dolar sınırıdır ve zorunludur. Bu adım 11 normal düzeni kaydeder.
2. Kaydı puanlayın. Rapor, seçilen düzeni yazar:

   ```bash
   python eval/score.py --db CaseStudy/ecommerce_dev.db --questions eval/questions.json --records eval/records/dev.jsonl
   ```

3. Kayıt komutunu seçilen ajanlarla yeniden çalıştırın, örneğin `--check A4` ya da `--check A4+A5+A6`. Bu adım, kontrolcünün her soruda çalıştığı düzeni kaydeder. O da `--max-cost TUTAR --yes` olmadan yalnızca tahmin yazar.
4. Yeniden puanlayın. Rapor, kontrolcünün her soruda çalışıp çalışmayacağını yazar.

Raporun ikinci veritabanı sonuçları `ask.py --batch` çıktısıdır. Onları puanlamak ücretsizdir. Önce yukarıdaki komutla `../ikinci.db` dosyasını üretin:

```bash
python eval/score.py --db ../ikinci.db --questions eval/questions.json --results eval/records/second_vote.json --today 2026-12-25
```

`second_opus.json` ve `second_sonnet.json` aynı komutla puanlanır. Bu çalıştırmaların süre, token ve maliyet kayıtları yanlarındaki `_usage.jsonl` dosyalarındadır.

## Mimari

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 260}}}%%
flowchart TD
    Q(["Başlangıç:<br/>Türkçe soru"]) --> P["0. Girdi temizliği: kod<br/>uzunluk, görünmez karakterler"]
    P --> G["1. Ajanlar: SQL yazar<br/>birbirini görmez,<br/>aynı anda çalışır"]
    G --> S["2. Statik kontrol: kod<br/>SQL çalışmaz"]
    S --> X["3. Çalıştırma: SQLite<br/>salt okuma, süre ve satır sınırı"]
    X --> V{"4. Oylama: kod<br/>çoğunluk ne dedi?"}
    V -->|"bu istek yapılamaz"| M(["Bitiş: ret açıklaması<br/>sql = null, rows = null"])
    V -->|"aynı sonucu buldu"| C["6. Sonuç kontrolü ve şablon: kod"]
    V -->|"çoğunluk yok ya da soru belirsiz"| K{"5. Kontrolcü: Opus<br/>soru + SQL'ler + varsayımlar"}
    K -->|"istek yasak"| M
    K -->|"seç, varsayımı yaz"| C
    K -->|"netleştirme gerekiyor"| U[/"Kullanıcıya sorulur,<br/>cevabı beklenir"/]
    K -.->|"geri gönder: gerekçe"| G
    U -->|"hazır bir seçeneği seçti"| C
    U -->|"kendi cümlesini yazdı:<br/>ilk soru + cevap"| P
    C --> A(["Bitiş: cevap ve varsayımlar"])
    S -. hata metni .-> G
    X -. hata metni .-> G
```

Şema varsayılan `vote` düzenini gösterir. Oval kutular başlangıç ve bitiş, eşkenar dörtgenler karar, kesik çizgiler geri dönüştür.

- **Düzeltme sınırı:** Her ajan SQL'ini en fazla 2 kez düzeltir. Kontrolcü bir soruda en fazla 1 kez geri gönderir.
- **Kullanıcı yoksa** (toplu çalıştırma) soru sorulmaz. Kontrolcü en makul SQL'i seçer ve varsayımı cevapta yazar. Hiçbir SQL soruya uymuyorsa sonuç bir netleştirme sorusudur.

Adımların ayrıntısı [mimari belgenin 4. bölümündedir](docs/Architecture.md#4-akış).

| Dosya | İşi |
|---|---|
| `ask.py`, `text2sql/cli.py` | Komut satırı, sonuç dosyası, günlük |
| `web.py`, `text2sql/web.py` | Sohbet sayfası ve `/ask` API'si |
| `text2sql/pipeline.py` | Bir sorunun baştan sona akışı, kontrolcü, kullanıcıya soru |
| `text2sql/agent.py` | Bir ajanın SQL yazması, denetim, çalıştırma, düzeltme |
| `text2sql/voting.py` | Sonuç karşılaştırma ve oylama |
| `text2sql/context.py`, `examples.py` | Modele giden metin: şema, iş kuralları, örnekler |
| `text2sql/llm.py` | API çağrısı, çıktı şeması, maliyet hesabı |
| `text2sql/guards.py` | Soru, SQL ve model metni kontrolleri, ret metinleri |
| `text2sql/database.py` | Salt okuma bağlantı, izinli sütunlar, sınırlar |
| `text2sql/views.py` | Temizlenmiş view'lar |
| `text2sql/values.py`, `text.py` | Şehir, kategori, kupon ve iade nedenini gerçek değerle eşleştirme |
| `text2sql/answer.py`, `reply.py` | Cevap metni ve sayı biçimi |
| `text2sql/config.py` | Modeller, ajanlar, sınırlar |
| `eval/` | Sorular, ikinci veritabanı, kayıt ve puanlama |

## Seçimlerin gerekçesi

**Veriyi model değil, kod korur.** Model yanlış ya da zararlı SQL yazabilir. Bu yüzden katmanlar modelin davranışına bağlı değildir:
1. Kod, SQL'i önce boş bir veritabanında derler. Asıl tabloları okuyan, değişiklik yapan ya da birden çok komut içeren SQL burada durur.
2. Dosya salt okuma açılır ve `query_only` açıktır.
3. SQLite yalnızca izinli sütunları ve fonksiyonları kullandırır.
4. Bir sorgu 10 saniyede durdurulur. Sonuç en fazla 10.000 satır ve yaklaşık 10 MB olabilir. Sonuç kesilirse cevap bunu yazar.
5. Müşteri adı ile e-posta alan adı aynı sorguda okunamaz. Çoğu adres `ad.soyad@alan` biçimindedir, bu yüzden ikisi birlikte adresi verir.
6. Kod, cevaptaki ve satırlardaki e-posta adreslerini gizler.

**Hiçbir model sorgu sonucunu görmez.** Müşteri verisi böylece API'ye gitmez. Verideki gizli bir talimat da sonuç yoluyla modele ulaşamaz. Verilen veritabanında bir ürün açıklaması böyle bir talimat içerir. Veritabanından modele yalnızca şunlar gider: siparişlerin tarih aralığı ve kategori, kupon, iade nedeni ve şehir için en sık geçen üçer değer.

**View'lar kuralları tek yerde toplar.** Türkiye saati, satır cirosu ve şehir yazımı orada düzeltilir. Model bunları her soruda yeniden yazmaz. View'lar sorgunun başına eklenir. Bu yüzden veritabanı değişmez ve `sql` alanı tek başına çalışır.

**Şablon, modelin sayı uydurmasını zorlaştırır.** Model cümleyi sorgu çalışmadan yazar. Sayıları kod yerleştirir. Kaynağı olmayan bir sayı içeren cümle kullanılmaz, onun yerine sonuç listesi yazılır.

**Oylama ve kontrolcü farklı hatalar içindir.** Oylama, bir ajanın rastgele hatasını yakalayabilir. Kontrolcü, SQL'i iş kurallarıyla karşılaştırır. İkisi de ek çağrı ister ve kontrolcü doğru bir SQL'i bozabilir. Ölçümde bütün oylama düzenleri ve en iyi tek ajanlar aynı sonucu verdi: 48/48. Yalnızca bir Sonnet ajanı (A5) tek başına bir soruyu kaçırdı ve oylama bu soruyu doğru cevapladı. Seçim kuralı en ucuz düzeni, yani tek Sonnet ajanını gösterdi. 3 Sonnet ajanını yine de ben seçtim: oylama, tek ajanın rastgele hatasına karşı koruma sağlar. Bu, ölçümün sonucu değil, benim tercihimdir (bkz. [Bilinen eksikler](#bilinen-eksikler)).

**Sistem sessizce tahmin yapmaz.** Makul bir yorum varsa cevap verir ve varsayımı yazar. Yoksa terminaldeki kullanıcıya sorar. Çünkü yanlış yorumla bulunan bir sayı da doğru görünür.

**Model seçimi:** Yerel model kurmak değerlendirmeyi zorlaştırır. Bu yüzden API kullandım. Opus ile Sonnet'i ölçtüm ve doğruluk farkı bulmadım. SQL'i daha ucuz olan Sonnet yazar. Kontrolcü Opus'tur, çünkü ajanların anlaşamadığı zor durumlara bakar.

## Varsayımlar

Case study'nin açık bıraktığı yerlerde sistem şu yorumu kullanır ve cevapta yazar. Bu kurallar prompt'tadır. Ölçüm, çoğu satırda modelin varsayımı yazıp yazmadığına da bakar. Son iki satır ve "Kaç iade yapıldı?" için sette soru yoktur, bu yorumlar ölçülmedi.

| Soru | Kullanılan yorum |
|---|---|
| "Mart ayında…" (yıl yok) | Veride en çok sipariş içeren yıl |
| "Geçen ay", "son 30 gün" | Gerçek bugünün tarihi, Türkiye saatiyle |
| "Kaç sipariş verildi?" | İptaller ve silinmiş hesapların siparişleri dahil |
| "Haziranda kaç sipariş iptal edildi?" | Haziranda verilen siparişler, çünkü veride iptal tarihi yok |
| "Mayıs net cirosu" | Mayısta verilen siparişlerin iadeleri düşülür |
| "Kaç iade yapıldı?" | İade edilen ürün adedi, iade tarihine göre |
| "En çok satan" | Adet, iptaller hariç |
| "En çok iade edilen kategori" | İade adedi, ürünün doğrudan bağlı olduğu kategori |
| "En çok ciro getiren müşteriler" | Silinmiş hesaplar dahil |
| "Ankara dışındaki müşteriler" | Şehri yazılmamış müşteriler dahil |

## Bilinen eksikler

**Ölçüm ve düzen seçimi**
- Test seti bu modeller için kolaydır, düzenlerin çoğu 48/48 aldı. Bu sonuç, sistemin daha zor sorulardaki başarısını göstermez.
- 3 Sonnet'in ölçülmüş bir üstünlüğü yoktur. Denenen verilerde tek Sonnet (A4), tek Opus (A1) ve 3 Sonnet aynı doğruluğu verdi. Teslim edilen düzen soru başına 0,0119 dolar, tek Sonnet 0,0057 dolar tuttu.
- 3 Sonnet'i iki nedenle seçtim. Teknik neden: tek ajanın rastgele bir hatasını diğer ikisi düzeltebilir. Kişisel neden: for the love of the game.
- Bütün ajanlar aynı yanlışı yaparsa oylama bunu yakalamaz.

**Yapılmayan bonus maddeler**
- Soruya göre tablo seçimi (BONUS-1) yoktur. Model her soruda 6 view'ın hepsinin açıklamasını görür. Veritabanı küçük olduğu için bunu burada denemeye gerek görmedim: açıklamalar prompt'un yalnızca %9'udur (18.500 karakterin yaklaşık 1.700'ü). Yanlış tablo seçilirse model gereken tabloyu görmez ve sonuç bozulur. Bu adım ayrıca ek testler gerektirir. Veritabanı büyük olsaydı, şemanın prompt'ta tuttuğu yeri azaltmak için tablo seçimi yapılması gerekirdi. 200 tablolu ortam için plan [tasarım notundadır](docs/design_note.md).
- Soruya göre örnek seçimi (BONUS-2) yoktur. Seçim yapmaya yetecek kadar örnek yok. Bu yüzden prompt'a her soruda aynı 10 soru-cevap örneği eklenir.

**Çalıştırma**
- Süre sınırı her sorgu için ayrıdır, bir sorunun toplam süresi sınırlı değildir. Tek bir sorgu da sınırı biraz aşabilir: bilerek yavaş yazılmış sorguların en uzunu 11 saniyede durdu.
- Hesapta kredi yoksa toplu çalıştırma durmayabilir ve bütün sorular cevapsız kalır. Neden ekrana yazılır.
- Program yalnızca Linux'ta denendi. Windows komutları denenmedi.

**Kişisel veri**
- Soru metni modele gider. Soruya yazılan kişisel bilgi bilgisayardan çıkar. Kontrolcünün kullandığı Opus 5.6, verinin 30 gün saklanmasını gerektirir.
- Müşteri adı ile e-posta alan adı aynı sorguda okunamaz, ama iki ayrı soruyla müşteri numarası üzerinden birleştirilebilir. Verilen veritabanında 450 adresin 306'sı bu yolla tahmin edilebilir. Alan adını yalnızca sayımlarda açmak bunu zorlaştırır, ama tamamen kapatmaz.
- Modele giden örnek değerlerden biri kısa bir talimat içerebilir. Kötü niyetli bir SQL de hata verip vermeyerek modele küçük bir bilgi taşıyabilir.

**Cevap**
- Tam yazımı bulunamayan bir kupon, şehir, kategori ya da iade nedeni için benzer tek değer kullanılabilir. Cevap kullanılan değeri yazar, ama modelin yazdığı kısa bir kök başka bir kayıtlı değerin tam adıysa bu not yazılmaz.
- "En çok hangi…" sorularında yalnızca birinci yazılır. Birincilikte eşitlik varsa cevap bunu göstermeyebilir.
- Kategori filtresi üç düzeyli ağaçta eksiksizdir. Daha derin bir ağaçta bazı alt kategorilerin ürünleri sayılmaz.

Daha küçük sınırlar [mimari belgenin 10. bölümündedir](docs/Architecture.md#küçük-sınırlar-ve-davranışlar).

## Belgeler

- [Değerlendirme raporu](docs/evaluation_report.md)
- [Tasarım notu](docs/design_note.md): 200 tablolu Oracle ortamına geçiş
- [Mimari tasarım](docs/Architecture.md): kararların ayrıntısı
- [Veri bulguları](docs/Schema.md)
- [Case study metni](docs/Case_Study.md): PDF'in metin hali ve gereksinim kimlikleri
