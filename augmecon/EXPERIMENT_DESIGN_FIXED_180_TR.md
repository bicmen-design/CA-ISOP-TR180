# Sabit Türkiye Gurobi Kümesi — 180 Örnek

## Faktöriyel tasarım

- Ürün sayısı: 5, 10, 20, 30, 40, 50
- Platform sayısı: 3, 5, 10
- Platform başına depo: 1, 2
- Seed: 11, 23, 37, 53, 71
- Toplam: 6 × 3 × 2 × 5 = 180 örnek

Her örnekte maliyet ana amaçtır. Karbon ve teslimat süresi üçer epsilon
seviyesinde sınırlandırılır. Üç tek-amaçlı payoff çözümü ve 3 × 3 = 9 AUGMECON
ızgara çözümü planlanır.

## Zaman bütçeleri

| Ürün | Örnek bütçesi | Alt problem sınırı |
|---:|---:|---:|
| 5 | 120 sn | 10 sn |
| 10 | 300 sn | 25 sn |
| 20 | 900 sn | 75 sn |
| 30 | 1.800 sn | 150 sn |
| 40 | 3.600 sn | 300 sn |
| 50 | 7.200 sn | 600 sn |

Runner hem alt problem sınırını hem bütün örneğin duvar saati bütçesini uygular.
Optimal olmayan sonuçlarda incumbent, best bound ve MIP gap saklanır.

## Veri iddiaları

- `source/data/final_product_pool_50.csv` dondurulmuş 50 ürün havuzudur.
- Fiyatlar gözlenen Türkiye referans fiyatlarına ankrajlı sentetik senaryolardır:
  platform çarpanları 0,97/1,00/1,03/1,06; lognormal sapma sigma=0,06;
  sonuçlar referansın [0,80, 1,25] aralığına kırpılır.
- Bulunabilirlik stokla gösterilir; bulunmayan çiftlere yapay yüksek fiyat verilmez.
- Hat taşıması 0,115 kg CO2e/ton-km, son kilometre 0,800 kg CO2e/ton-km
  WTW vekil katsayılarıyla ayrı hesaplanır. Bunlar Türkiye'de ölçülmüş katsayılar değildir.
- KGM değerleri önceki konuşmadaki çalışma kitabından aktarılmıştır; özgün çalışma
  kitabı mevcut pakette olmadığı için kaynak statüsü korunur.
- Depolar gerçek operasyonel depo konumları değil, şehir merkezi senaryolarıdır.
- Stoklar, teslimat süreleri ve platformlar arası fiyatlar açıkça sentetiktir.
- Tüketici kargo ücreti kullanılır; satıcının taşıyıcı tarifesi aynı maliyete eklenmez.

## Dosyalar

- `problem_sets_fixed_180/catalog.csv`: deney kataloğu ve zaman bütçeleri
- `FINAL_INSTANCE_MANIFEST_180.csv`: içerik karmalarıyla dondurulmuş manifest
- Her örnekte `checksums.sha256`: dosya bazlı SHA-256 değerleri

## Çalıştırma

Önce küçük seviyeler:

```bash
python3 batch_runner.py --sizes 5,10 --platforms 3,5,10 --depots 1,2 --output-root results_fixed_180
```

Tek örnek:

```bash
python3 augmecon_runner.py problem_sets_fixed_180/tr_n05_m03_r1_k4_l2_s11 --output-root results_fixed_180
```

Süre parametreleri verilmezse örneğin `instance.json` dosyasındaki bütçeler kullanılır.
