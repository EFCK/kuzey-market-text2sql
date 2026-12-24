# Tasarım notu: 200 tablo, kişisel veri ve Oracle

Model SQL yazar, sonucu görmez. Bu aynı kalır. Bugün okuma yetkisini program sınırlar. Oracle'da bunu önce veritabanı yapar, kod ikinci kilit olur.

**1. Güvenlik**

- **Karar:** Program, yalnızca onaylı view'larda `READ` hakkı olan ayrı bir hesap kullanır. `SELECT` hakkı verilmez, çünkü `SELECT … FOR UPDATE` satır kilitler. Resource Manager uzun sorguyu iptal eder.
- **Bedel:** Her yeni view veritabanı ekibini bekler. Resource Manager ve VPD, Standard Edition 2'de yoktur.
- **Risk:** Hata metni veri taşıyabilir. Bu yüzden modele yalnızca sabit hata metinleri gider.

**2. Yetkilendirme**

- **Karar:** Sorgu, soruyu soran kişinin yetkisiyle çalışır. Oracle VPD her sorguya satır koşulu ekler. Kişisel sütunlar view'lara girmez.
- **Bedel:** Aynı soru iki kişide farklı sayı verebilir. Cevap kapsamını yazar.
- **Risk:** Zararsız sütunlar birleşince kişisel veri verebilir. Bugün ad ve alan adı 450 adresin 306'sını verir, bu yüzden aynı sorguda okunamaz.

**3. Şema boyutu**

- **Karar:** Kod her soruda, kişinin yetkili olduğu view'lardan ilgili olanları seçer. 6 view'ın açıklaması 1.700 karakterdir, 200 tablo yaklaşık 56.000 eder.
- **Risk:** Yanlış view seçimi yeni bir hata türüdür ve ayrıca ölçülür.

**4. SQL lehçesi**

- **Karar:** View'lar, kurallar ve örnekler Oracle için yeniden yazılır (`LIMIT` yerine `FETCH FIRST`). SQL önce boş bir şemada `DBMS_SQL.PARSE` ile denetlenir. Kod ondan önce tek `SELECT` kuralını uygular, çünkü `PARSE` bir DDL komutunu hemen çalıştırır.
- **Bedel:** Boş şema gerçek şemayla aynı tutulmalıdır.

**5. Maliyet**

- **Karar:** Sık sorulan sorular onaylı SQL ile cevaplanır. Diğerlerinde tek ajan çalışır. Oylama yalnızca yanlış cevabın pahalı olduğu sorularda açılır, çünkü 48 soruda ikisi de 48/48 aldı ve oylama iki kat pahalıydı (0,012 ve 0,006 dolar).
- **Risk:** Soru yanlış onaylı SQL ile eşleşebilir. Cevap kullanılan tanımı yazar.

**Taşımadan önce:** Hukuk ekibi, sorudaki kişisel bilginin buluta gitmesini onaylamazsa model şirket içinde çalışır.
