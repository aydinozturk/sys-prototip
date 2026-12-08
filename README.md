# SYS Prototip — Dikey Kesit (Araştırma/Demo)

**Canlı demo (kayıttan oynatma):** https://sys.aydinozturk.com

Sonuç raporunun §5 ve §8/1 maddesindeki dikey kesit: **senaryo → radar (ASTERIX) + AIS (NMEA) → ağ geçidi → DDS → Stone Soup izleyici + AIS korelasyonu + kural tabanlı TEWA → CesiumJS/milsymbol HMI**, uçtan uca gecikme ve GOSPA ölçümüyle.

> ⚠️ Eğitim/araştırma prototipidir. Emniyet-kritik değildir, sertifikasyona uygun değildir, angajman yürütmez. Silah önerileri yalnızca gösterimdir ve operatör onayı ister.

## Mimari

```
scenario_sim ──UDP 4800: ASTERIX CAT048──▶ sensor_gateway ──DDS RadarPlot──▶ tracker_service ──DDS TrackPicture──▶ hmi_bridge ──WebSocket──▶ Tarayıcı
     │       ──UDP 10110: NMEA !AIVDM────▶       │          ──DDS AisReport──▶  (Stone Soup +     ──DDS ServiceStatus─▶  (aiohttp)        (CesiumJS +
     └──DDS GroundTruth (yalnız metrik)───────────────────────────────────────▶   AIS kor. + TEWA)                                          milsymbol)
```

| Bileşen | Dosya | Görev |
|---|---|---|
| Senaryo/sensör sim | `services/scenario_sim.py` | 10 hedef (5 AIS'li ticari, balıkçı, helikopter, yolcu uçağı, hücumbot, gemisavar füze), radar Pd/gürültü/kargaşa, AIS yayınları. 600 s'lik döngü. |
| Sensör ağ geçidi | `services/sensor_gateway.py` | Tel protokolü → ortak veri modeli (`cms/asterix.py`, `cms/ais.py`) |
| İzleyici + TEWA | `services/tracker_service.py`, `cms/tracking.py`, `cms/picture.py`, `cms/tewa.py` | **IMM-EKF** (4 model) veya CV + Mahalanobis + GNN, 3 ölçümle başlatma, 3 kayıpta silme; AIS kimlik korelasyonu; CPA/TCPA tehdit skoru; silah kanalı önerisi; GOSPA ve gecikme metrikleri → `metrics/run_*.csv` |
| Değerlendirme | `tools/evaluate.py`, `tools/tune.py` | Çevrim dışı, aynı veride CV–IMM kıyası ve parametre ızgarası |
| Statik kayıt | `tools/record_replay.py` → `hmi/replay.json` | Web yayını için tam senaryo kaydı (aynı kod yolu) |
| HMI köprüsü | `services/hmi_bridge.py`, `hmi/index.html` | DDS → WebSocket; 2B taktik resim, iz tablosu, uyarılar, onay/ret, servis sağlığı, performans |
| Veri modeli | `cms/model.py`, `idl/cms.idl` | DDS tipleri (IDL eşdeğeri) |
| DDS yapılandırma | `config/cyclonedds.xml` | Yalnız loopback, multicast kapalı |

## Çalıştırma

Gereksinim: Python **3.12** (Cyclone DDS'in Python 3.14 için hazır paketi yok).

```powershell
py install 3.12
```
```powershell
py -V:3.12 -m venv .venv; .venv\Scripts\python -m pip install -r requirements.txt
```
```powershell
.venv\Scripts\python run_all.py --port 8091
```
Tarayıcı: http://127.0.0.1:8091. Harita altlığı ve kütüphaneler CDN'den gelir; bu yüzden internet gerekir.

İzleyici seçimi: varsayılan `imm`; taban çizgisi için ortam değişkeni `CMS_TRACKER=cv`.

Arayüzsüz ölçüm koşusu (tam senaryo için 600 s):
```powershell
.venv\Scripts\python run_all.py --no-hmi --duration 620
```
Testler:
```powershell
.venv\Scripts\python tests\test_codecs.py
```

## İlk ölçüm (2026-12-08, CV izleyici, tek makine, 136 tarama ≈ 272 s)

| Metrik | Değer |
|---|---|
| Ölçüm → iz gecikmesi | p50 31,9 ms · p95 45,9 ms · maks 107 ms |
| Ölçüm → ekran | ~40–50 ms |
| İzleyici işlem süresi (Python/Stone Soup) | p50 31,6 ms · p95 44,6 ms (≤10 iz) |
| Kaçırılan hedef-tarama | 24 / 1206 (%2). Çoğu iz başlatma gecikmesinden (3 ölçüm) |
| Sahte iz-tarama | 0 (kargaşa: tarama başına ortalama 4 plot) |
| İz başına konum hatası (GOSPA lokalizasyon) | medyan ~36 m |
| Füze senaryosu | 15 km'de "DÜŞMAN HAVA", TCPA 51 s, skor 0,80, öneri: SAM (operatör onayı bekliyor) |

Not: Gecikmeler tek makinede ve aynı saatle ölçüldü. Dağıtık kurulumda PTP senkronu şart.

## IMM izleyici

Stone Soup 1.9.1'de hazır bir IMM sınıfı yok. IMM tahminci ve güncelleyici `cms/tracking.py` içinde, Stone Soup'un `Predictor`/`Updater` arayüzüne uyacak şekilde yazıldı. Böylece Mahalanobis kapılama, GNN, iz başlatıcı ve silici aynen kullanılıyor.

| Model | Amaç |
|---|---|
| CV, q = 0,02 m²/s³ | Düz seyir: yavaş hedeflerde kararlı hız ve rota |
| Bilinen dönüş hızı +3°/s | Sola koordineli dönüş |
| Bilinen dönüş hızı −3°/s | Sağa koordineli dönüş |
| CV, q = 3 m²/s³ | Ani hız değişimi / manevra |

Markov geçiş olasılığında model değiştirmeme olasılığı p = 0,97 (2 s tarama). Parametreler `tools/tune.py` ızgarasıyla 11 ve 12 numaralı tohumlarda seçildi. Aşağıdaki sonuçlar ayarda kullanılmayan 1, 2 ve 3 numaralı tohumlardan (her biri 600 s) gelir. "Kararlı" metrikler, izin başlatılmasından sonraki ilk 20 s'yi dışarıda bırakır.

| Metrik | CV (q=4.0) | IMM (4 model) |
|---|---|---|
| kaçırılan % | 1.36 | 1.36 |
| sahte iz/tarama | 0.01 | 0.01 |
| ID değişimi | 3.00 | 3.00 |
| konum RMS m | 41.28 | 31.42 |
| hız RMS kn (kararlı) | 4.31 | 1.86 |
| rota RMS ° (kararlı) | 30.08 | 11.09 |
| balıkçı hız RMS kn (kararlı) | 4.49 | 1.95 |
| ticari hız RMS kn (kararlı) | 4.08 | 1.17 |
| ticari rota RMS ° (kararlı) | 26.78 | 9.59 |
| FAC manevra konum RMS m | 57.27 | 54.30 |
| FAC manevra rota RMS ° | 22.98 | 25.22 |
| füze konum RMS m | 32.72 | 31.97 |
| işlem ms p50 | 55.99 | 40.42 |
| işlem ms p95 | 153.32 | 58.64 |

Yorum: IMM, düz seyirdeki hedeflerde hız ve rota hatasını belirgin biçimde azaltır. Hücumbot manevrasında konum hatası biraz daha iyi, rota hatası ise biraz daha kötü (25° ve 23°). Dönüş anındaki kısa geçişte düz seyir modunun ağırlığı yüksek kalıyor. Bu, model değiştirmeme olasılığıyla yapılan bilinçli bir ödünleşim: p = 0,99 düz seyri iyileştirir ama manevrayı daha da kötüleştirir. İşlem süresindeki fark tek makinede ölçülmüş olup arka plan yüküne duyarlıdır.

Hareket modu (μ'si en yüksek model) her izle birlikte yayınlanır ve arayüzde "Hareket" sütununda görünür.

## Web yayını

`hmi/index.html`, aynı klasörde `replay.json` bulursa statik tekrar oynatma kipinde açılır (oynat/duraklat, hız, zaman kaydırıcı). Bulamazsa canlı WebSocket'e bağlanır. `tools/publish_pages.py` bu iki dosyayı `CNAME` ile birlikte `gh-pages` dalına koyar; GitHub Pages bu daldan sunar (Settings → Pages → Branch: `gh-pages`). Kaydı yenilemek için:
```powershell
.venv\Scripts\python tools\record_replay.py --seed 7
```

## Bilinçli basitleştirmeler → sonraki adımlar

| Prototipte | Gerçek sistemde / sonraki adım |
|---|---|
| IMM sabit dönüş hızlarıyla (±3°/s), 2 s tarama | Dönüş hızını durum olarak kestiren CT modeli, uyarlamalı geçiş olasılıkları; C++'a taşıma |
| 2B, kendi gemi sabit | 3B + irtifa, INS'ten kendi gemi hareketinin kompanzasyonu |
| AIS yalnız kimlik korelasyonu | AIS'in ölçüm olarak füzyona girmesi (asenkron sensör güncellemesi) |
| Her taramada tam anlık görüntü (`TrackPicture`) | İz başına anahtarlı topic + dispose; DDS Security |
| Asgari ASTERIX CAT048 (4 öğe), tip-1 AIS | Olgun çözücüler (CroatiaControlLtd/asterix, pyais); CAT034 kuzey işaretleri |
| Kural tabanlı TEWA, keyfi ağırlıklar | Doktrin/ROE, silah zarfları, Pk modelleri; MIL-STD-882E emniyet analizi |
| Link 16 / JREAP yok | Ticari simülatör (açık kaynak yok); demo için "J-serisi benzeri" DDS mesajları |
| CDN'den Cesium/OSM | Yerel harita sunucusu (hava boşluklu ortam) |
| Docker yok | Dockerfile + K3s (DDS için hostNetwork veya unicast eş listesi) |
