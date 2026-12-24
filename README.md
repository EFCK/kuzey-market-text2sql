# Kuzey Market: Türkçe soru → SQL → cevap

Program Türkçe bir soruyu SQL'e çevirir ve sorguyu SQLite veritabanında salt okuma çalıştırır. Sonra sonucu bir cümleyle ve yaptığı varsayımlarla birlikte yazar.

> **Durum:** Doğruluk henüz gerçek modelle ölçülmedi. Sonuçlar ölçümden sonra [değerlendirme raporuna](docs/evaluation_report.md) yazılacak.

Aşağıdaki örnek yalnızca çıktının biçimini gösterir. SQL'i, cümleyi ve varsayımları model yazmadı, biz yazdık. Sorguyu ve biçimi programın kendi kodu üretti. `…` ile kısaltılan yer view tanımıdır.

```
$ python ask.py --db CaseStudy/ecommerce_dev.db --question "Mart ayında kaç sipariş verildi?"
Mart 2025'te 199 sipariş verildi.
Varsayım: Yıl söylenmediği için 2025 alındı.
Varsayım: İptal edilen siparişler ve hesabı silinmiş müşterilerin siparişleri de sayıldı.

SQL:
WITH v_orders AS (SELECT … FROM main.orders)
SELECT COUNT(*) AS siparis FROM v_orders WHERE order_month = '2025-03'
```

## Kurulum

Python 3.12 gerekir. Program için tek dış kütüphane `anthropic` paketidir. Komutları proje klasöründe çalıştırın.

**`uv` ile:**

```bash
uv venv --python 3.12
source .venv/bin/activate
uv pip install -r requirements.txt
```

**`venv` ile:**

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
- `--mode`: `single`, `review` ya da `vote`. Yazılmazsa `single` çalışır.

| `--mode` | Ne çalışır |
|---|---|
| `single` | Bir ajan SQL yazar. Kontrolcü yalnızca ajan netleştirme isterse çalışır |
| `review` | Bir ajan SQL yazar. Kontrolcü her soruda çalışır |
| `vote` | Önce 2 ajan, anlaşamazlarsa üçüncüsü de SQL yazar. Çoğunluk çıkmazsa, netleştirme istenirse ya da karışık istek görülürse kontrolcü çalışır |

**Sonuç dosyası:** Her soru için `id`, `question`, `sql`, `rows` ve `answer` yazılır. Sorgu çalışmadıysa `sql` ve `rows` `null` olur. Dosya her sorudan sonra yenilenir. Bu yüzden yarıda kalan çalıştırmada biten cevaplar kaybolmaz.

**Kullanıcıya soru:** Program yalnızca tek soruda ve terminalde soru sorar. Toplu çalıştırma hiç cevap beklemez.

**Çıkış kodları:**

| Kod | Anlamı |
|---|---|
| 0 | Cevap yazıldı. Ret ve netleştirme de cevaptır. Toplu çalıştırma, bazı sorular cevaplanamasa da 0 verir |
| 1 | Tek soru cevaplanamadı |
| 2 | Program başlayamadı ya da sonuç dosyası yazılamadı |
| 130 | Kullanıcı programı durdurdu |

**Günlük:** Her soru `logs/usage.jsonl` dosyasına bir satır ekler. Satırda zaman, soru kimliği, düzen, süre, çağrı ve token sayısı, tahmini maliyet, cevap veren modeller ve teknik hata bulunur. Soru metni, SQL ve sonuç günlüğe yazılmaz.

### Gizli test

Gizli test için `--mode` yazmayın. Varsayılan düzen tek ajandır ve `claude-opus-5-6` kullanır. Kontrolcü çalışırsa o da aynı modeli kullanır. Yalnızca `vote` düzeninde bir ajan `claude-sonnet-5-6` kullanır. API bir isteği güvenlik nedeniyle geri çevirirse başka bir Claude modeline geçebilir. Cevap veren model günlükte yazar.

Bir sorunun maliyeti: **ölçümden sonra yazılacak.** Ölçüm varsayılan düzeni değiştirirse bu bölüm de değişir.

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

3. Kayıt komutunu seçilen ajanlarla yeniden çalıştırın, örneğin `--check A1` ya da `--check A1+A2+A6`. Bu adım, kontrolcünün her soruda çalıştığı düzeni kaydeder. O da `--max-cost TUTAR --yes` olmadan yalnızca tahmin yazar.
4. Yeniden puanlayın. Rapor, kontrolcünün her soruda çalışıp çalışmayacağını yazar.

İkinci veritabanı için `--db ../ikinci.db` ve ayrı bir kayıt dosyası kullanın.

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

`vote` düzeninde kod, ajanların sonuçlarını karşılaştırır ve oylar. Kontrolcü çoğunluk çıkmadığında da çalışır.

| Dosya | İşi |
|---|---|
| `ask.py`, `text2sql/cli.py` | Komut satırı, sonuç dosyası, günlük |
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
4. Bir sorgu en fazla 5 saniye sürer. Sonuç en fazla 1000 satır ve yaklaşık 10 MB olabilir.
5. Kod, cevaptaki ve satırlardaki e-posta adreslerini gizler.

**Hiçbir model sorgu sonucunu görmez.** Müşteri verisi böylece API'ye gitmez. Verideki gizli bir talimat da sonuç yoluyla modele ulaşamaz. Verilen veritabanında bir ürün açıklaması böyle bir talimat içerir. Veritabanından modele yalnızca şunlar gider: siparişlerin tarih aralığı ve kategori, kupon, iade nedeni ve şehir için en sık geçen üçer değer.

**View'lar kuralları tek yerde toplar.** Türkiye saati, satır cirosu ve şehir yazımı orada düzeltilir. Model bunları her soruda yeniden yazmaz. View'lar sorgunun başına eklenir. Bu yüzden veritabanı değişmez ve `sql` alanı tek başına çalışır.

**Şablon, modelin sayı uydurmasını zorlaştırır.** Model cümleyi sorgu çalışmadan yazar. Sayıları kod yerleştirir. Kaynağı olmayan bir sayı içeren cümle kullanılmaz, onun yerine sonuç listesi yazılır.

**Oylama ve kontrolcü farklı hatalar içindir.** Oylama, bir ajanın rastgele hatasını yakalayabilir. Kontrolcü, SQL'i iş kurallarıyla karşılaştırır. İkisi de ek çağrı ister ve kontrolcü doğru bir SQL'i bozabilir. Yararlarını henüz ölçmedik. Bu yüzden varsayılan şimdilik en sade düzendir: `single`. Son kararı ölçüm verir.

**Sistem sessizce tahmin yapmaz.** Makul bir yorum varsa cevap verir ve varsayımı yazar. Yoksa terminaldeki kullanıcıya sorar. Çünkü yanlış yorumla bulunan bir sayı da doğru görünür.

**Model seçimi:** Yerel model kurmak değerlendirmeyi zorlaştırır. Bu yüzden API kullandık. Ana model olarak Opus'u seçtik, Sonnet'i de ölçüyoruz.

## Varsayımlar

Case study'nin açık bıraktığı yerlerde sistem şu yorumu kullanır ve cevapta yazar. Bu kurallar prompt'tadır. Modelin onlara ne kadar uyduğunu ölçüm gösterecek.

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

**Çalıştırma**
- Bir Anthropic API anahtarı ya da girişi gerekir. Yerel model desteği yoktur.
- Süre sınırı her sorgu için ayrıdır. Bir sorunun toplam süresi sınırlı değildir.
- Süre sınırı, tek bir yavaş SQLite fonksiyonunu ortasında durduramaz. Metin boyutu sınırı bu riski azaltır.
- `vote` düzeninde Ctrl-C, çalışan çağrıların bitmesini bekler.

**Kişisel veri**
- Soru metni modele gider. Soruya yazılan kişisel bilgi bilgisayardan çıkar.
- Opus 5.6, verinin 30 gün saklanmasını gerektirir. İstisna, Anthropic'in sıfır saklama için uygun bulduğu kurumlardır.
- E-posta adresi kapalıdır, alan adı açıktır. Kişiye özel, nadir bir alan adı tek bir kişiyi gösterebilir.
- Kötü niyetli bir SQL, bilerek hata verip vermeyerek modele küçük bir bilgi taşıyabilir. Modele sonuç satırı gitmez, ama sorgunun hata verdiği ve hatanın türü gider.
- Modele giden örnek değerlerden biri kısa bir talimat içerebilir. Prompt bunu veri sayar, ama bu kesin bir koruma değildir. Asıl koruma yukarıdaki katmanlardır.

**Cevap**
- "Geçen ay" gerçek tarihe bağlıdır. Verilen veri yalnızca 2025'i kapsar. Bu yüzden böyle bir soru boş sonuç ya da 0 verebilir. Cevap, bugünün tarihini ve verinin aralığını yazar.
- Kategori filtresi üç düzeyli ağaçta eksiksizdir. Daha derin bir ağaçta, ara kategorinin iki ya da daha çok düzey altındaki ürünler sayılmaz.
- Tam yazımı bulunamayan bir kupon, şehir, kategori ya da iade nedeni için benzer tek değer kullanılabilir. Cevap kullanılan değeri yazar. Tek istisna: modelin yazdığı kısa bir kök başka bir kayıtlı değerin tam adıysa bu not yazılmaz.
- 0,005'ten küçük değerler cevap metninde 0 görünür. `rows` alanında tam değer kalır.
- 1000 satırdan uzun iki sonucu oylama yalnızca ilk 1000 satırla karşılaştırır.
- "Fark etmez" gibi serbest bir metin, netleştirme sorusuna verilmiş cevap sayılır. Ajanlar bu metinle yeniden çalışır.
- Bütün ajanlar aynı yanlışı yaparsa oylama bunu yakalamaz.

## Belgeler

- [Değerlendirme raporu](docs/evaluation_report.md)
- [Tasarım notu](docs/design_note.md): 200 tablolu Oracle ortamına geçiş
- [Mimari tasarım](CaseStudy/Architecture.md): kararların ayrıntısı
- [Veri bulguları](CaseStudy/Schema.md)
