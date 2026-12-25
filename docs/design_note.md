# Tasarım notu: 200 tablo, kişisel veri ve Oracle

Güvenlik ve yetkilendirme için rol sistemi getirirdim, kimin hangi verilere erişebileceğini kontrol ederdim. Hassas verileri içeren tabloları herkese açmazdım.

Gerçek veri olduğu için injection saldırılarını kontrol edecek ayrı bir model çalıştırırdım. Bu model yanılabileceği için asıl kilit veritabanının kendi yetkisi olurdu. Program yalnızca onaylı view'larda READ hakkı olan ayrı bir Oracle hesabı kullanırdı. Bu yaklaşımda aynı soru iki kişide farklı cevap verebileceği için hangi kapsamın kullanıldığını yazdırırdım.

200 tablonun hepsinin SQL yazan modele verilmesi modelin context window'unda çok yer kaplayacağı ve maliyeti artıracağı için kullanılması gereken tabloları seçecek ayrı bir model kurardım ve bu modelin başarısı için ayrıyeten testler yapardım.

Onay mekanizmasında verileri görebilen ve kararında kullanabilecek local bir LLM kullanırdım. Şu anki Opus'un verilere erişimi yok, bu yüzden sadece schema ve tanımlar üzerinden yorum yapabiliyor. Local LLM verileri görüp gelen SQL sorgusunu daha iyi değerlendirebilirdi. Buradaki risk, verideki gömülü bir talimatın bu modeli kandırmasıdır. Bu yüzden model yalnızca onaylar ya da sabit bir nedenle geri gönderirdi. Böylece veri buluta da gitmezdi.

SQL lehçesi değişeceği için view'ları, kuralları ve örnekleri Oracle için yeniden yazardım. Oracle boş metni NULL saydığı için bazı sorgular hata vermeden yanlış sonuç verebilir. Bu yüzden referans sorularımı Oracle'da da çalıştırıp sonuçları karşılaştırırdım.

Maliyeti düşürmek için SQL yazmada uzmanlaşmış yerel ajanlar çalıştırılabilir. Bu durumda çağrı ücretinin yerini donanım ve bakım maliyeti alacağı için geçişten önce doğruluğu aynı sorularla ölçerdim.

Gerçek veride sorgu sayısı artacağı için semantic olarak benzer şeyleri isteyen sorgular bulup modele soru ve SQL çifti olarak verirdim. Yanlış bir örnek hatayı çoğaltacağı için yalnızca onaylanmış ve kişisel veri içermeyen çiftleri kullanırdım.
