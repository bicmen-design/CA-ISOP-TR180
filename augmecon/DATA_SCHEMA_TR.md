# AUG-TR-v1 veri şeması

Her problem klasörü aynı dosyaları içerir. Kimlik alanları tamsayıdır ve sıfırdan
başlar. Parasal değerler TL, kütle gram, hacim cm³, mesafe km, karbon kg CO₂e ve
süre gündür.

| Dosya | Anahtar | Temel alanlar |
|---|---|---|
| `products.csv` | `item` | talep, birim kütle/hacim, referans fiyat ve her alanın statüsü |
| `offers.csv` | `item, platform` | platform birim fiyatı ve sentetiklik statüsü |
| `stocks.csv` | `item, platform, depot` | kullanılabilir adet ve statü |
| `platforms.csv` | `platform` | taban ücret, ücretsiz kargo, indirim ve kupon eşikleri |
| `depots.csv` | `platform, depot` | şehir, mesafe, koordinat, mesafe statüsü |
| `delivery.csv` | `platform, depot, service` | teslim süresi |
| `boxes.csv` | `box` | ağırlık/hacim kapasitesi, desi karşılığı, ücret, ambalaj karbonu |
| `tariffs.csv` | `service, weight_tier` | ağırlık aralığı, koli ve ek sevkiyat ücreti |
| `carbon.csv` | `service` | kg-km ve sevkiyat-km emisyon katsayıları |
| `instance.json` | — | boyutlar, tohum, slot sayıları, senaryo ve veri sınırlamaları |

`catalog.csv` tüm örneklerin boyutlarını listeler. Örnek adı
`tr_n05_m4_r2_k4_l2_s11` sırasıyla 5 ürün, 4 platform, platform başına 2 depo,
depo başına 4 koli slotu, 2 sevkiyat slotu ve 11 rassal tohumunu ifade eder.

Eksikliği gizlemek amacıyla boş değerler doldurulmamıştır. Benchmark üretiminde
modelin sayısal olarak çalışması için gereken türetilmiş değerler kullanılmışsa,
bunların niteliği ilgili statü alanında açıkça yazılıdır.

