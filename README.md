# Siskaperbapo Price Intelligence

Analitik harga bahan pokok Jawa Timur dari API Siskaperbapo (Disperindag Jatim):
data harian 38 kabupaten/kota dibersihkan, diforecast 30 hari ke depan untuk 5 komoditas,
lalu diringkas dalam bahasa Indonesia yang angkanya diperiksa ulang terhadap data sumber.

## Data

Sumber mentah ada di Postgres lokal PC Elysia, tabel `siskaperbapo.harga_kabkota`
(hasil tarik API Siskaperbapo oleh pipeline ingest terpisah).

| Item | Nilai |
|---|---|
| Baris | 2.902.440 |
| Rentang | 2023-10-28 s.d. 2026-12-10 (1.140 hari, 0 hari bolong) |
| Komoditas | 67 |
| Kabupaten/kota | 38 |

`avg_price = 0` berarti komoditas tersebut tidak disurvei di kab/kota itu pada hari itu
(436.663 baris, 15,04%). Bukan harga nol. Di tabel bersih nilainya jadi `NULL`, dan setiap
agregasi memakai `WHERE harga IS NOT NULL`.

Komoditas fokus (190 deret waktu): Beras Premium, Telur Ayam Ras, Bawang Merah,
Cabe Rawit Merah, Minyak Goreng Kemasan Premium.

## Struktur

```
sql/01_check_raw.sql          pemeriksaan data mentah (read-only)
sql/02_build_clean.sql        analytics.harga_clean_harian, idempoten
sql/03_metabase_queries.sql   16 query kartu dashboard Metabase (blok -- @kunci)
sql/04_build_anomali.sql      analytics.anomali_harga (indikator anomali IPA), idempoten
pipeline/db.py                koneksi + query
pipeline/ingest.py            tarik harian SPLP + pengisian kode_kabupaten_kota
pipeline/forecast.py          model, evaluasi rolling-origin, pemilihan model, prediksi
pipeline/stat_benchmark.py    pembanding statistik klasik (Holt-Winters dan SARIMA) + uji DM HLN
pipeline/narrate.py           ringkasan LLM + pemeriksa angka
pipeline/run.py               CLI
scripts/build_dashboard.py                     bangun/perbarui dashboard Metabase lewat API
notebooks/01_eda_dan_evaluasi_forecast.ipynb   audit DWH, EDA, IPA, uji DM HLN, prediksi & narasi
notebooks/02_pembanding_statistik.ipynb        pembanding Holt-Winters & SARIMA di 12 asal tetap
dags/siskaperbapo_price_intelligence.py        DAG Airflow 3 (6 task harian: ingest SPLP s.d. narasi)
api/                                           backend FastAPI read-only + guest token Metabase + briefing SSE
web/                                           frontend publik React + Vite + TypeScript
deploy/                                        compose produksi (Postgres 18, Metabase, API, Caddy, Airflow)
docs/bahan_laporan_metodologi_hasil.md         poin fakta & tabel terverifikasi untuk bahan laporan
Dockerfile.airflow                             image Airflow 3.3.2 dengan libgomp1 & dependensi pipeline
assets/jatim_kabkota.json                      batas 38 kab/kota Jawa Timur (BIG 2026), kunci = kode BPS
tests/                                         uji unit tanpa database (pipeline, ingest, statistik, DAG)
```

## Menjalankan

Dijalankan di PC Elysia (tempat Postgres-nya). Butuh Python 3.11+.

```bash
pip install -e ".[dev]"   # pandas, lightgbm, scikit-learn, psycopg2, pytest
cp .env.example .env      # isi PGPASSWORD, LLM_BASE_URL, LLM_API_KEY (opsional: SISKAPERBAPO_APIKEY)
python -m pipeline.run ingest --dari 2026-12-11 --sampai 2026-12-11   # tarik data harian SPLP
python -m pipeline.run clean      # harga_clean_harian + anomali_harga
python -m pipeline.run evaluate   # rolling-origin 12 jendela, +-35 menit
python -m pipeline.run forecast   # ramalan 30 hari, model per horizon dari hasil evaluate
python -m pipeline.run narrate
# atau jalankan clean -> evaluate -> forecast -> narrate sekaligus: python -m pipeline.run all
```

Metabase:

```bash
docker compose up -d          # metabase + geo (penyaji GeoJSON untuk peta)
```

Sekali saja di `http://localhost:3000`: buat akun admin, tambahkan database PostgreSQL
bernama `Siskaperbapo (Postgres Elysia)` (host `host.docker.internal`, port 5432), daftarkan
peta kustom `jatim_kabkota` (URL `http://geo/jatim_kabkota.json`, kunci `kode`, nama `nama`),
lalu buat API key di Admin > Authentication > API keys. Setelah itu:

```bash
python scripts/build_dashboard.py --key-file <file-berisi-api-key>
```

Script ini idempoten: kartu dicocokkan per nama, dashboard (4 tab, filter komoditas)
ditulis ulang utuh.

Notebook riset dan orkestrasi Airflow 3 opsional:

```bash
python -m jupyter nbconvert --to notebook --execute --inplace notebooks/01_eda_dan_evaluasi_forecast.ipynb
python -m jupyter nbconvert --to notebook --execute --inplace notebooks/02_pembanding_statistik.ipynb
docker compose --profile airflow up -d --build   # Airflow UI di http://localhost:8080
```

## Uji

Seluruh `tests/` berjalan tanpa database (deret sintetis dan stub Airflow):

```bash
python -m pytest -q      # 28 uji: pipeline, ingest, narasi, statistik, DAG, API
```

GitHub Actions (`.github/workflows/ci.yml`) menjalankan pytest di Python 3.11, memvalidasi
`deploy/docker-compose.yaml` dengan `docker compose config`, lalu lint + build `web/` di setiap
push ke `main` dan setiap pull request.

## Metode forecast

Satu model LightGBM per horizon h (1-30 hari), dilatih pada 190 deret sekaligus dengan
`komoditas` dan `kabkota_id` sebagai fitur kategorikal. Fitur: harga di hari origin, lag
1/7/30 hari, selisih harian dan mingguan, rata-rata 7 hari, volatilitas 30 hari, hari dalam
minggu, bulan, dan **kalender hari besar di tanggal target**: jarak ke Idulfitri (dipotong 60
hari) dan sejak Idulfitri (30), ke Iduladha (30), ke Natal (30) dan sejak Natal (14). Tanggal
hari besar dari SKB 3 Menteri, jadi fitur ini ex-ante: sudah diketahui saat meramal. Data latih
hanya memakai origin yang targetnya jatuh sebelum jendela uji.

Enam model dibandingkan di baris uji yang sama:

| Model | Ramalan untuk t+h |
|---|---|
| `lightgbm` | LightGBM pada level harga |
| `lightgbm_delta` | harga terakhir + LightGBM pada selisihnya (penawar jebakan lag-1) |
| `naive` | harga terakhir yang diketahui di hari origin t |
| `seasonal_naive` | harga di hari yang sama pada pekan terakhir yang sudah lewat, t+h-7*ceil(h/7) |
| `ma7` | rata-rata 7 hari sampai t |
| `kombinasi` | rata-rata `naive` dan `lightgbm_delta`, bobot sama |

**Evaluasi rolling-origin** (Tashman 2000): 12 jendela uji 30 hari yang tidak tumpang tindih,
mundur dari tanggal data terakhir, sehingga mencakup +-360 hari dan semua musim. Untuk deret
yang tidak stasioner, holdout berulang di banyak periode memberi taksiran akurasi yang paling
bisa dipercaya (Cerqueira dkk. 2020); satu jendela uji bisa memberi kesimpulan yang berbalik
hanya karena periodenya berbeda.

**Pemilihan model**: untuk tiap horizon, ramalan memakai model dengan MASE rata-rata 12
jendela terkecil, dan `naive` ikut menjadi kandidat. Pada harga komoditas pertanian, harga
terakhir sering tidak terkalahkan oleh model ML yang hanya memakai riwayat harga (Mahajan dkk.
2026; Orozco Cirilo dkk. 2026). `kombinasi` diuji karena di M4 kombinasi sederhana termasuk
metode paling akurat, terutama karena menghindari ramalan yang buruk (Makridakis dkk. 2020).
Bobotnya sengaja sama, tidak diestimasi.

**Metrik**: MAE, MAPE, bias, dan MASE (Hyndman & Koehler 2006): MAE dibagi rata-rata
|harga_t - harga_t-1| tiap deret di periode latih. Skalanya sama untuk semua horizon, jadi
MASE wajar naik seiring horizon; bandingkan antar model di horizon yang sama. Signifikansi:
Diebold-Mariano dengan koreksi Harvey-Leybourne-Newbold (1997) pada galat harian gabungan 12
jendela (notebook bagian 5).

**Interval prediksi 80%**: kuantil 10% dan 90% galat relatif (aktual / ramalan - 1) model
terpilih di 12 jendela uji, per komoditas x horizon; batasnya `yhat * (1 + kuantil)`. Galat
relatif membuat satu kuantil berlaku untuk kab/kota dengan tingkat harga berbeda. Cakupan diuji
tanpa melihat data uji saat kalibrasi: kuantil dari 6 jendela lama, diukur di 6 jendela baru.

Tabel hasil: `analytics.evaluasi_model` (agregat per jendela), `analytics.evaluasi_komoditas`
(per komoditas), `analytics.galat_harian` (bahan uji DM), `analytics.interval_galat` (kuantil),
`analytics.cakupan_interval` (cakupan empiris).

## Indikator anomali harga (IPA)

Adaptasi Indicator of Food Price Anomalies FAO GIEWS / SDG 2.c.1. Laju tumbuh majemuk
kuartalan (91 hari) dan tahunan (365 hari) dari rata-rata bergerak 30 hari, distandarkan
terhadap riwayat deretnya sendiri sampai tanggal itu (jendela membesar, minimal 180 nilai,
jadi status historis tidak membaca data sesudahnya), lalu IPA = 0,4 x kuartalan + 0,6 x tahunan.
Status: normal < 0,5 <= waspada < 1 <= siaga.

Bedanya dengan FAO (wajib disebut di laporan): FAO memakai data bulanan minimal 5 tahun dan
menstandarkan per bulan kalender dengan bobot; di sini data harian +-3 tahun, jadi
standardisasi memakai riwayat deret tanpa bobot. Akibatnya kenaikan musiman ikut
terbaca sebagai anomali, dan harga yang sedang turun dari puncak bisa tetap berstatus siaga.

## Ringkasan berbantuan LLM

Angka agregat per komoditas dikirim sebagai JSON ke endpoint bergaya OpenAI
(9Router atau Ollama `/v1`). Semua angka pada narasi yang dihasilkan diekstrak dan
dibandingkan dengan payload; kalau ada yang tidak cocok, diminta ulang sekali, dan kalau
masih tidak cocok narasi diganti template deterministik yang dibangun langsung dari payload.
Kolom `status` mencatat mana yang lolos (`llm`) dan mana yang jatuh ke `template`.

## Batasan

- Data mentah mencakup 2023-10-28 s.d. 2026-12-10. Task `tarik_data_splp` pada DAG Airflow
  hanya menarik pembaruan harian jika `SISKAPERBAPO_APIKEY` diisi; jika kosong, task dilewati dan
  `cek_data_mentah` memverifikasi kesegaran data yang ada.
- Forecast bersifat direct per horizon, bukan rekursif, sehingga lintasan antar horizon bisa
  tidak mulus secara monoton.
- Model hanya memakai riwayat harga. Variabel luar (cuaca, panen, pasokan, kebijakan) belum
  masuk; literatur menunjukkan tanpa itu ML jarang mengalahkan harga terakhir.
- Hyperparameter LightGBM tetap, tidak di-tuning.

## Hasil terakhir

Dijalankan 11 Desember 2026, data s.d. 10 Desember 2026. Evaluasi rolling-origin: 12 jendela
uji 30 hari (cutoff 14 Januari s.d. 10 Desember 2026), 5.700 baris uji per model per horizon
per jendela.

MASE rata-rata 12 jendela (kecil = lebih baik):

| Horizon | naive | kombinasi | lightgbm_delta | lightgbm | ma7 | seasonal_naive |
|---|---|---|---|---|---|---|
| 1 hari | **0,901** | 1,096 | 1,308 | 2,083 | 2,772 | 4,629 |
| 7 hari | **4,629** | 5,429 | 6,503 | 8,732 | 5,845 | 4,629 |
| 14 hari | **7,674** | 8,489 | 9,880 | 13,129 | 8,615 | 7,674 |
| 30 hari | **12,838** | 13,300 | 14,910 | 17,664 | 13,481 | 14,099 |

MAE rata-rata (rupiah), h = 1 / 7 / 14 / 30: naive 442 / 1.863 / 2.896 / 4.621; kombinasi
479 / 1.864 / 2.970 / 3.815.

Uji Diebold-Mariano HLN pada galat harian gabungan (360 hari):

- `lightgbm_delta` signifikan lebih buruk dari `naive` di h = 1, 7, 14 (MAE p < 0,01).
- `kombinasi` setara dengan `naive` di h = 7 dan 14 (p > 0,6), dan **signifikan lebih baik di
  h = 30** (MAE p = 0,034; MSE p = 0,031). Keunggulan ini datang dari komoditas yang mahal dan
  bergejolak; dalam MASE yang menimbang tiap deret sama, `naive` tetap sedikit lebih kecil.

Model terpilih per komoditas (jumlah horizon dari 30):

| Komoditas | naive | kombinasi |
|---|---|---|
| Beras Premium | 30 | 0 |
| Minyak Goreng Kemasan Premium | 30 | 0 |
| Bawang Merah | 15 | 15 |
| Cabe Rawit Merah | 12 | 18 |
| Telur Ayam Ras | 7 | 23 |

Bacaan: untuk ramalan sampai sekitar dua minggu, harga terakhir adalah tebakan terbaik untuk
semua komoditas. Pada komoditas yang harganya dibentuk pasar dan bermusim (cabe, bawang,
telur), menggabungkan harga terakhir dengan LightGBM membantu di horizon panjang; pada
komoditas yang harganya relatif diatur (beras, minyak goreng), tidak. Pemilihan dan
pelaporan akurasi memakai jendela yang sama, jadi akurasi model terpilih sedikit optimistis.

### Efek fitur kalender hari besar

Dibandingkan dengan evaluasi yang sama tanpa fitur kalender (12 jendela, baris uji identik):

| | Efek |
|---|---|
| MAE rupiah h = 7 dan 14 | turun 2-4%; untuk `kombinasi` h = 7 signifikan (DM p = 0,006) |
| MASE agregat | naik 0,1-3,8% di sebagian besar horizon |
| MASE `kombinasi` per komoditas | cabe -3,0%, telur -2,0%; bawang +2,8%, beras +1,6%, minyak +1,4% |
| h = 1 | sedikit memburuk (+12 rupiah, `lightgbm_delta` p = 0,002) |

Fitur dipertahankan karena perbaikannya muncul tepat pada komoditas yang bermusim, signifikan
pada h = 7 dalam rupiah, dan komoditas yang tidak terbantu tetap jatuh ke `naive` lewat
pemilihan per komoditas. Efeknya kecil: dengan hanya tiga kali Lebaran di data latih, model
belum punya banyak contoh lonjakan hari besar.

### Interval prediksi

Cakupan empiris di 6 jendela uji yang tidak ikut kalibrasi (target 80% dan 95%):

| Komoditas | Cakupan 80% | Lebar 80% | Cakupan 95% | Lebar 95% |
|---|---|---|---|---|
| Bawang Merah | 85,0% | 27,0% harga | 97,4% | 44,4% |
| Beras Premium | 82,4% | 0,6% | 94,8% | 3,4% |
| Cabe Rawit Merah | 94,7% | 74,5% | 99,1% | 109,4% |
| Minyak Goreng Kemasan Premium | 93,5% | 2,4% | 98,3% | 8,0% |
| Telur Ayam Ras | **72,4%** | 9,1% | **90,0%** | 15,1% |
| Rata-rata | 85,6% | | 95,9% | |

Secara rata-rata interval tepat sasaran. Per komoditas: interval telur terlalu sempit (paruh
uji lebih bergejolak daripada paruh kalibrasi), interval cabe terlalu lebar (kebalikannya).
Interval cabe juga miring ke atas (h = 30: -25% sampai +59%), sesuai lonjakan harga cabe yang
lebih sering naik tajam daripada turun tajam. Pada beras dan minyak goreng, harga tidak
berubah di sebagian besar hari, sehingga interval horizon pendek nyaris nol lebarnya.

### Pembanding statistik (Holt-Winters dan SARIMA)

Diuji pada 12 asal tetap (fixed origin) berjarak 30 hari (`2025-12-15` s.d. `2026-11-10`, meramal
`h = 1..30`) di `notebooks/02_pembanding_statistik.ipynb` tanpa kebocoran masa depan:

- **Level provinsi (agregat rata-rata harian 5 komoditas):** Holt-Winters tren teredam musiman 7
  hari mencatat MASE terendah (`0,555 / 3,651 / 5,647 / 12,008` pada `h = 1 / 7 / 14 / 30`)
  mengungguli `naive` (`0,655 / 4,690 / 7,273 / 12,625`), signifikan pada MAE gabungan 360 hari
  (`-Rp359,77`, DM-HLN `p = 0,0312`). SARIMA(1,1,1)(0,1,1,7) sempat mencatat MAE terendah di `h = 7`
  (`Rp1.208,3`), tetapi ekstrapolasinya meleset jauh di `h = 30` (`Rp5.943,9`, kalah signifikan
  pada Cabe Rawit Merah dengan `p = 0,0303`).
- **Panel 190 deret kab/kota (asal tetap yang sama):** di tingkat kab/kota yang lebih berisik dan
  memiliki hari datar, keunggulan Holt-Winters menghilang. `naive` kembali mencatat MASE terendah
  di semua horizon kunci (`0,764 / 4,045 / 7,077 / 13,050`) dibandingkan Holt-Winters
  (`1,096 / 4,304 / 7,386 / 13,774`), dengan `holt_winters` kalah signifikan pada Beras Premium
  (`p < 0,0001`), Minyak Goreng (`p < 0,0001`), dan Telur Ayam Ras (`p = 0,0063`), sementara
  `kombinasi` tetap menghasilkan MAE rupiah terendah di `h = 30` (`Rp4.038,4` vs `Rp4.442,6`).

## Rujukan

- Cerqueira, V., Torgo, L., & Mozetič, I. (2020). Evaluating time series forecasting models: an
  empirical study on performance estimation methods. *Machine Learning*, 109, 1997-2028.
  https://doi.org/10.1007/s10994-020-05910-7
- Diebold, F. X., & Mariano, R. S. (1995). Comparing predictive accuracy. *Journal of Business &
  Economic Statistics*, 13(3), 253-263. https://doi.org/10.1080/07350015.1995.10524599
- Gardner, E. S., & McKenzie, E. (1985). Forecasting trends in time series. *Management Science*,
  31(10), 1237-1246. https://doi.org/10.1287/mnsc.31.10.1237
- Harvey, D., Leybourne, S., & Newbold, P. (1997). Testing the equality of prediction mean
  squared errors. *International Journal of Forecasting*, 13(2), 281-291.
  https://doi.org/10.1016/S0169-2070(96)00719-4
- Hewamalage, H., Ackermann, K., & Bergmeir, C. (2023). Forecast evaluation for data
  scientists: common pitfalls and best practices. *Data Mining and Knowledge Discovery*, 37,
  788-832. https://doi.org/10.1007/s10618-022-00894-5
- Holt, C. C. (2004). Forecasting seasonals and trends by exponentially weighted moving averages.
  *International Journal of Forecasting*, 20(1), 5-10.
  https://doi.org/10.1016/j.ijforecast.2003.09.015
- Hyndman, R. J., & Khandakar, Y. (2008). Automatic time series forecasting: the forecast package
  for R. *Journal of Statistical Software*, 27(3), 1-22. https://doi.org/10.18637/jss.v027.i03
- Hyndman, R. J., & Koehler, A. B. (2006). Another look at measures of forecast accuracy.
  *International Journal of Forecasting*, 22(4), 679-688.
  https://doi.org/10.1016/j.ijforecast.2006.03.001
- Ke, G., Meng, Q., Finley, T., dkk. (2017). LightGBM: a highly efficient gradient boosting
  decision tree. *Advances in Neural Information Processing Systems*, 30.
  https://proceedings.neurips.cc/paper_files/paper/2017/hash/6449f44a102fde848669bdd9eb6b76fa-Abstract.html
- Mahajan, P., dkk. (2026). Forecasting agricultural commodity prices using machine learning
  models. *Discover Informatics*, 1, 15. https://doi.org/10.1007/s44564-026-00015-0
- Makridakis, S., Spiliotis, E., & Assimakopoulos, V. (2020). The M4 Competition: 100,000 time
  series and 61 forecasting methods. *International Journal of Forecasting*, 36(1), 54-74.
  https://doi.org/10.1016/j.ijforecast.2019.04.014
- Orozco Cirilo, S., dkk. (2026). Do complex forecasting models beat simple benchmarks? A
  small-sample case study of wheat, corn, and soybean prices. *Forecasting*, 8(5), 92.
  https://doi.org/10.3390/forecast8050092
- Tashman, L. J. (2000). Out-of-sample tests of forecasting accuracy: an analysis and review.
  *International Journal of Forecasting*, 16(4), 437-450.
  https://doi.org/10.1016/S0169-2070(00)00065-0
- Winters, P. R. (1960). Forecasting sales by exponentially weighted moving averages. *Management
  Science*, 6(3), 324-342. https://doi.org/10.1287/mnsc.6.3.324

## Lisensi

Kode berlisensi MIT, lihat `LICENSE`. Data mentah tetap milik sumbernya: harga dari Siskaperbapo
Disperindag Jawa Timur, batas wilayah dari Badan Informasi Geospasial 2026 (dipakai dengan atribusi).
