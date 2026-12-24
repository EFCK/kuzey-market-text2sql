# Tasarım notu: 200 tablo, kişisel veri ve Oracle

**Aynı kalan:** Model sorgu sonucunu görmez. Model SQL yazar, kod onu denetler ve çalıştırır. Güvenlik prompt'ta değil, kodda ve veritabanındadır.

**Değişen:** Bugün okuma yetkisini program sınırlar. Oracle'da bu sınırı önce veritabanı koyar, kod ikinci kilit olur.

## 1. Güvenlik

- **Karar:** Program, yalnızca onaylı view'larda `READ` hakkı olan ayrı bir Oracle hesabı kullanır. `SELECT` hakkı verilmez, çünkü `SELECT … FOR UPDATE` ile satır kilitlemeye de izin verir. İzinli fonksiyon listesi kodda kalır, çünkü `SELECT` içinden çağrılan otonom bir PL/SQL fonksiyonu veri yazabilir. Resource Manager uzun sorguyu iptal eder.
- **Bedel:** Her yeni view ve hak veritabanı ekibini bekler. Resource Manager ve VPD, Standard Edition 2'de yoktur.
- **Kanıt:** Zararsız görünen `json_each` izinli listeden geçti. İnceleme, bunun hata metninin modele müşteri adı taşıyabildiğini buldu. Artık çalışma hatalarında modele yalnızca sabit metinler gider. Oracle 26ai de varsayılan ayarda hatalı değeri hata ayrıntısına yazar.

## 2. Yetkilendirme

- **Karar:** Sorgu, soruyu soran kişinin yetkisiyle çalışır. Kod kişinin kimliğini oturuma yazar, Oracle VPD her sorguya satır koşulu ekler. Kişisel sütunlar view'lara girmez. Data Redaction tek başına yetmez: sonucu maskeler, ama `WHERE` koşulunu sınırlamaz.
- **Bedel:** Aynı soru iki kişide farklı sayı verebilir. Cevap bu yüzden kapsamını yazar.
- **Kanıt:** Denemede yalnızca sayım sorguları, bir müşterinin tam e-posta adresini 400 sorguda buldu. Bu yüzden adres bugün filtrede de kapalıdır.

## 3. Şema boyutu

- **Karar:** 200 tablo prompt'a girmez. Veri sahipleri onaylı view'ları ve veri sözlüğünü hazırlar. Kod her soruda, kişinin yetkili olduğu view'lardan ilgili olanları seçer. Onaylanmamış her sütun kapalıdır.
- **Bedel:** Yanlış view seçimi yeni bir hata türüdür ve ayrıca ölçülür.
- **Kanıt:** Bugün 6 view'ın açıklaması yaklaşık 1.700 karakterdir. Aynı ayrıntıyla 200 tablo yaklaşık 56.000 karakter eder. Ayrıca verilen veritabanında bir ürün açıklaması gizli bir talimat içerir.

## 4. SQL lehçesi

- **Karar:** View'lar, kurallar ve örnekler Oracle için yeniden yazılır: `LIMIT` yerine `FETCH FIRST`, `strftime` yerine `TRUNC` ve `TO_CHAR`. Oracle boş metni `NULL` sayar. Statik kontrol, view'ların boş kopyasını taşıyan ayrı bir Oracle şemasında `DBMS_SQL.PARSE` ile yapılır. Kod önce tek `SELECT` kuralını uygular, çünkü `PARSE` bir DDL komutunu hemen çalıştırır.
- **Bedel:** Kontrol bir ağ çağrısı olur. Boş şema gerçek şemayla aynı tutulmalıdır.
- **Kanıt:** SQLite yetki denetimi, modelin yazdığı `v_customers` bölümünü bizimkinden ayıramaz. Bu açığı boş veritabanındaki kontrol kapatır. Bu yüzden boş şema Oracle'da da kalır.

## 5. Maliyet

- **Karar:** Sık sorulan sorular onaylı SQL ile cevaplanır. Diğer sorularda tek ajan çalışır, oylama yalnızca yanlış cevabın pahalı olduğu sorularda açılır. Sabit kurallar prompt'un başında, seçilen view'lar sonunda durur. Böylece prompt önbelleği korunur.
- **Bedel:** Soru yanlış onaylı SQL ile eşleşebilir. Cevap bu yüzden kullanılan tanımı yazar.
- **Kanıt:** 48 soruda tek Sonnet ajanı ve 3 ajanlı oylama aynı sonucu verdi (48/48). Oylama iki kat pahalıydı: soru başına 0,012 dolar, tek ajanda 0,006 dolar. Önbellek boşken aynı oylama 0,058 dolar tuttu.

## Taşımadan önce

- **Kişisel veri:** Soruya yazılan bir ad bugün bulut modeline gider. Hukuk ekibi bunu onaylamazsa model şirket içinde çalışır.
- **Denetim kaydı:** Kişi, soru ve çalışan SQL kaydedilir. Sonuç satırları kaydedilmez.
- **Ölçüm:** Referans SQL'ler Oracle için yeniden yazılır. Soru seti her rolle yeniden çalışır.
