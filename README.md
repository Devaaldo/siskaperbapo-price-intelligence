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
sql/03_metabase_queries.sql   15 query kartu dashboard Metabase (blok -- @kunci)
sql/04_build_anomali.sql      analytics.anomali_harga (indikator anomali IPA), idempoten
pipeline/db.py                koneksi + query
pipeline/forecast.py          model, evaluasi, prediksi
pipeline/narrate.py           ringkasan LLM + pemeriksa angka
pipeline/run.py               CLI
scripts/build_dashboard.py                     bangun/perbarui dashboard Metabase lewat API
notebooks/01_eda_dan_evaluasi_forecast.ipynb   audit DWH, EDA, IPA, uji DM HLN, prediksi & narasi
dags/siskaperbapo_price_intelligence.py        DAG Airflow 3 (4 task harian: cek mentah s.d. narasi)
Dockerfile.airflow                             image Airflow 3.3.2 dengan libgomp1 & dependensi pipeline
assets/jatim_kabkota.json                      batas 38 kab/kota Jawa Timur (BIG 2026), kunci = kode BPS
tests/                                         uji unit tanpa database (pipeline + struktur DAG)
```

## Menjalankan

Dijalankan di PC Elysia (tempat Postgres-nya). Butuh Python 3.11+ dengan
`pandas`, `lightgbm`, `psycopg2-binary`.

```bash
cp .env.example .env      # isi PGPASSWORD, LLM_BASE_URL, LLM_API_KEY
python -m pipeline.run clean
python -m pipeline.run forecast
python -m pipeline.run narrate
# atau sekaligus: python -m pipeline.run all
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
docker compose --profile airflow up -d --build   # Airflow UI di http://localhost:8080
```

## Metode forecast

Satu model LightGBM per horizon h (1-30 hari), dilatih pada 190 deret sekaligus dengan
`komoditas` dan `kabkota_id` sebagai fitur kategorikal. Fitur: harga di hari origin, lag
1/7/30 hari, selisih harian dan mingguan, rata-rata 7 hari, volatilitas 30 hari, hari dalam
minggu, bulan.

- Uji: 30 hari terakhir dipakai sebagai jendela uji, data latih hanya origin yang targetnya
  jatuh sebelum jendela uji (tidak ada kebocoran).
- Lima model dibandingkan di baris uji yang sama: `lightgbm` (level harga), `lightgbm_delta`
  (selisih terhadap harga terakhir), `naive` (harga terakhir yang diketahui di hari origin),
  `seasonal_naive` (harga di hari yang sama pada pekan terakhir yang sudah lewat,
  t+h-7*ceil(h/7)), dan `ma7` (rata-rata 7 hari sampai origin).
- Metrik: MAE, MAPE, bias, dan MASE (Hyndman & Koehler 2006): MAE dibagi rata-rata
  |harga_t - harga_t-1| tiap deret di periode latih. Skalanya sama untuk semua horizon, jadi
  MASE wajar naik seiring horizon; bandingkan antar model di horizon yang sama.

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

- Data mentah mencakup 2023-10-28 s.d. 2026-12-10 (setelah backfill 39 hari selesai tanpa hari
  bolong). Pembaruan harian tetap bergantung pada DAG ingest sumber sebelum DAG analitik di
  `dags/` dijalankan.
- Fitur hari besar (Ramadhan, Lebaran, Nataru) belum dibuat eksplisit; model hanya melihat
  bulan dan hari dalam minggu.
- Forecast bersifat direct per horizon, bukan rekursif, sehingga lintasan antar horizon bisa
  tidak mulus secara monoton. Horizon 1 hari praktis meniru naive.
- Interval kepercayaan belum dibuat.

## Hasil terakhir

Diukur ulang 11 Desember 2026 setelah perbaikan baseline dan MASE, origin 10 Desember 2026.
Angka ini dari `forecast_from_frame` di memori; `analytics.*` perlu ditulis ulang dengan
`python -m pipeline.run all` supaya dashboard dan notebook memakai angka yang sama.

MAE (rupiah), 5.700 baris uji per horizon:

| Horizon | lightgbm | lightgbm_delta | naive | seasonal_naive | ma7 |
|---|---|---|---|---|---|
| 1 hari | 394 | 360 | **305** | 1.403 | 858 |
| 7 hari | 1.465 | 1.581 | **1.403** | 1.403 | 1.581 |
| 14 hari | 2.214 | 2.374 | 1.759 | 1.759 | **1.627** |
| 30 hari | 2.600 | 2.483 | **1.817** | 2.205 | 1.971 |

Kesimpulan apa adanya: **`naive` (harga terakhir) belum terkalahkan oleh LightGBM di horizon
mana pun pada jendela uji ini.** Versi sebelumnya melaporkan `lightgbm_delta` unggul di h=1-6;
itu artefak, karena baseline `naive` waktu itu memakai harga sehari sebelum origin. Satu
jendela uji 30 hari juga terlalu pendek untuk kesimpulan kuat, jadi langkah berikutnya adalah
evaluasi rolling-origin di banyak titik uji.

Pipeline masih memilih ramalan dari keluarga LightGBM (`lightgbm_delta`), bukan dari `naive`.
Itu keputusan desain yang harus disebut di laporan.
