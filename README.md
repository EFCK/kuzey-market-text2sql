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

Python 3.12 ya da daha yeni bir sürüm gerekir (3.12, 3.13 ve 3.14 ile denendi). Eski sürümde program bunu yazıp durur. Program için tek dış kütüphane `anthropic` paketidir. Komutları proje klasöründe çalıştırın.

**`uv` ile:**

```bash
uv venv --python 3.12
source .venv/bin/activate
uv pip install -r requirements.txt
```

**`venv` ile** (önce `python3 --version` ile sürümü kontrol edin):

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Debian ve Ubuntu'da `python3 -m venv` "ensurepip is not available" hatası verirse önce `sudo apt install python3-venv` çalıştırın. Windows PowerShell'de ortamı `.venv\Scripts\activate` açar.

**Kimlik bilgisi:** API anahtarını ortam değişkenine yazın. Anahtarı repoya eklemeyin.

```bash
export ANTHROPIC_API_KEY="anahtarınız"
```

Anahtar yerine tarayıcıyla giriş de yapabilirsiniz:

```bash
ant auth login   # `ant` komutunun kurulumu: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

İkisi birden varsa anahtar kullanılır.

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
uv pip install -r requirements-web.txt     # venv ile: python -m pip install -r requirements-web.txt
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
uv pip install -r requirements-dev.txt     # venv ile: python -m pip install -r requirements-dev.txt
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
flowchart TD
    Q(["Türkçe soru"]) --> P["Kod: soruyu temizler"]
    P --> A["Model: SQL ve cevap şablonu yazar"]
    A --> S["Kod: SQL'i boş bir veritabanında denetler"]
    S --> X["SQLite: salt okuma çalıştırır"]
    X --> C["Kod: şablonu gerçek değerlerle doldurur"]
    C --> R(["Cevap, varsayımlar, SQL"])
    S -. "hata metni, en fazla 2 düzeltme" .-> A
    X -. "sabit hata metni" .-> A
    A -. "netleştirme isteği" .-> K["Kontrolcü model: seçer, geri gönderir,<br/>reddeder ya da soru sorulmasını ister"]
    K -.-> C
```

Varsayılan `vote` düzeninde kod, ajanların sonuçlarını karşılaştırır ve oylar. Kontrolcü çoğunluk çıkmadığında da çalışır.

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

**Düzen seçimi**
- Denenen verilerde tek Sonnet (A4), tek Opus (A1) ve 3 Sonnet iki veritabanında da aynı doğruluğu verdi (48/48). Yani 3 Sonnet'in ölçülmüş bir üstünlüğü yoktur.
- Teslim edilen düzen en ucuzu değildir:

  | Düzen | Soru başına $, verilen veritabanı | Soru başına $, ikinci veritabanı |
  |---|---|---|
  | Tek Sonnet (A4), seçim kuralının sonucu | 0,0057 | 0,0067 |
  | Tek Opus (A1) | 0,0110 | 0,0102 |
  | 3 Sonnet, gerektiğinde Opus kontrolcü (teslim edilen) | 0,0119 | 0,0132 |

- 3 Sonnet'i iki nedenle seçtim. Teknik neden: tek ajanın rastgele bir hatasını diğer ikisi düzeltebilir. Ölçümde bunun tek örneği var: A5 tek başına S41'i kaçırdı, oylama kaçırmadı. Tek örnek bir kanıt değildir. Kişisel neden: for the love of the game.
- Tek Sonnet'i çalıştırmak için `text2sql/config.py` içinde `SINGLE_AGENT = "A4"` yazın ve `--mode single` kullanın.

**Yapılmayan bonus maddeler**
- Soruya göre tablo seçimi (BONUS-1) yoktur. Model her soruda 6 view'ın hepsinin açıklamasını görür. Veritabanı küçük olduğu için bunu burada denemeye gerek görmedim: açıklamalar prompt'un yalnızca %9'udur (18.500 karakterin yaklaşık 1.700'ü). Yanlış tablo seçilirse model gereken tabloyu görmez ve sonuç bozulur. Bu adım ayrıca ek testler gerektirir. Veritabanı büyük olsaydı, şemanın prompt'ta tuttuğu yeri azaltmak için tablo seçimi yapılması gerekirdi. 200 tablolu ortam için plan [tasarım notundadır](docs/design_note.md).
- Soruya göre örnek seçimi (BONUS-2) yoktur. Seçim yapmaya yetecek kadar örnek yok. Bu yüzden prompt'a her soruda aynı 10 soru-cevap örneği eklenir.

**Çalıştırma**
- Bir Anthropic API anahtarı ya da girişi gerekir. Yerel model desteği yoktur.
- Süre sınırı her sorgu için ayrıdır. Bir sorunun toplam süresi sınırlı değildir.
- Süre sınırı, tek bir SQLite adımını ortasında durduramaz. Bu yüzden bir adımın işleyebileceği metin 100 bin baytla sınırlıdır. Bilerek yavaş yazılmış altı sorgu denendi, en uzunu 11 saniyede durdu.
- Hesapta kredi yoksa API bunu HTTP 400 ile bildirebilir. O durumda toplu çalıştırma durmaz, bütün sorular cevapsız kalır. Neden ekrana yazılır.
- `vote` düzeninde Ctrl-C, çalışan çağrıların bitmesini bekler.

**Sohbet sayfası**
- Sorular bağımsızdır. "Peki nisanda?" gibi bir soru öncekini hatırlamaz. Tek istisna netleştirme cevabıdır.
- Sohbetler yalnızca sunucunun belleğindedir. Sayfa yenilenince ya da sunucu kapanınca silinir.
- Modele "kullanıcı yok" denir, çünkü sayfa cevap beklerken durmaz. Bu yüzden sistem terminaldekinden daha seyrek soru sorabilir ve onun yerine varsayım yazar.
- Sayfa sahte modelle denendi, gerçek modelle denenmedi.
- Sayfada oturum açma yoktur. Bu yüzden başka bilgisayarlara açılmamalıdır.

**Kişisel veri**
- Soru metni modele gider. Soruya yazılan kişisel bilgi bilgisayardan çıkar.
- Kontrolcünün kullandığı Opus 5.6, verinin 30 gün saklanmasını gerektirir. İstisna, Anthropic'in sıfır saklama için uygun bulduğu kurumlardır.
- E-posta adresi kapalıdır, alan adı açıktır. Kişiye özel, nadir bir alan adı tek bir kişiyi gösterebilir.
- Ad ile alan adı aynı sorguda okunamaz. Ama iki ayrı soruyla müşteri numarası üzerinden birleştirilebilir. Verilen veritabanında 450 adresin 306'sı bu yolla tahmin edilebilir. Bunu tam kapatmak için alan adı yalnızca sayımlarda açılmalıdır.
- Kötü niyetli bir SQL, bilerek hata verip vermeyerek modele küçük bir bilgi taşıyabilir. Modele sonuç satırı gitmez, ama sorgunun hata verdiği ve hatanın türü gider.
- Modele giden örnek değerlerden biri kısa bir talimat içerebilir. Prompt bunu veri sayar, ama bu kesin bir koruma değildir. Asıl koruma yukarıdaki katmanlardır.

**Cevap**
- "Geçen ay" gerçek tarihe bağlıdır. Verilen veri yalnızca 2025'i kapsar. Bu yüzden böyle bir soru boş sonuç ya da 0 verebilir. Cevap, bugünün tarihini ve verinin aralığını yazar.
- Kategori filtresi üç düzeyli ağaçta eksiksizdir. Daha derin bir ağaçta, ara kategorinin iki ya da daha çok düzey altındaki ürünler sayılmaz.
- Tam yazımı bulunamayan bir kupon, şehir, kategori ya da iade nedeni için benzer tek değer kullanılabilir. Cevap kullanılan değeri yazar. Tek istisna: modelin yazdığı kısa bir kök başka bir kayıtlı değerin tam adıysa bu not yazılmaz.
- "En çok hangi…" sorularında yalnızca birinci yazılır. Birincilikte eşitlik varsa cevap bunu göstermeyebilir.
- 0,005'ten küçük değerler cevap metninde 0 görünür. `rows` alanında tam değer kalır.
- 10.000 satırdan uzun iki sonucu oylama yalnızca ilk 10.000 satırla karşılaştırır.
- "Fark etmez" gibi serbest bir metin, netleştirme sorusuna verilmiş cevap sayılır. Ajanlar bu metinle yeniden çalışır.
- Bütün ajanlar aynı yanlışı yaparsa oylama bunu yakalamaz.

## Belgeler

- [Değerlendirme raporu](docs/evaluation_report.md)
- [Tasarım notu](docs/design_note.md): 200 tablolu Oracle ortamına geçiş
- [Mimari tasarım](CaseStudy/Architecture.md): kararların ayrıntısı
- [Veri bulguları](CaseStudy/Schema.md)
