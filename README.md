# Siskaperbapo Price Intelligence

Analitik harga bahan pokok Jawa Timur dari API Siskaperbapo (Disperindag Jatim):
data harian 38 kabupaten/kota dibersihkan, diforecast 30 hari ke depan untuk 5 komoditas,
lalu diringkas dalam bahasa Indonesia yang angkanya diperiksa ulang terhadap data sumber.

## Data

Sumber mentah ada di Postgres lokal PC Elysia, tabel `siskaperbapo.harga_kabkota`
(hasil tarik API Siskaperbapo oleh pipeline ingest terpisah).

| Item | Nilai |
|---|---|
| Baris | 2.803.146 |
| Rentang | 2023-10-28 s.d. 2026-11-01 (1.101 hari) |
| Komoditas | 67 |
| Kabupaten/kota | 38 |

`avg_price = 0` berarti komoditas tersebut tidak disurvei di kab/kota itu pada hari itu
(420.778 baris, 15%). Bukan harga nol. Di tabel bersih nilainya jadi `NULL`, dan setiap
agregasi memakai `WHERE harga IS NOT NULL`.

Komoditas fokus (190 deret waktu): Beras Premium, Telur Ayam Ras, Bawang Merah,
Cabe Rawit Merah, Minyak Goreng Kemasan Premium.

## Struktur

```
sql/01_check_raw.sql          pemeriksaan data mentah (read-only)
sql/02_build_clean.sql        analytics.harga_clean_harian, idempoten
sql/03_metabase_queries.sql   6 query kartu Metabase
pipeline/db.py                koneksi + query
pipeline/forecast.py          model, evaluasi, prediksi
pipeline/narrate.py           ringkasan LLM + pemeriksa angka
pipeline/run.py               CLI
tests/                        uji unit tanpa database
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
docker compose up -d metabase
```

Buka `http://localhost:3000`, sambungkan ke Postgres lewat `host.docker.internal:5432`,
lalu tempel query dari `sql/03_metabase_queries.sql`.

## Metode forecast

Satu model LightGBM per horizon h (1-30 hari), dilatih pada 190 deret sekaligus dengan
`komoditas` dan `kabkota_id` sebagai fitur kategorikal. Fitur: lag 1/7/30 hari, selisih
harian dan mingguan, rata-rata 7 hari, volatilitas 30 hari, hari dalam minggu, bulan.

- Uji: 30 hari terakhir dipakai sebagai jendela uji, data latih hanya origin yang targetnya
  jatuh sebelum jendela uji (tidak ada kebocoran).
- Lima model dibandingkan: `lightgbm` (level harga), `lightgbm_delta` (selisih terhadap harga
  origin), `naive` (harga di hari origin), `seasonal_naive` (harga 7 hari sebelum origin),
  dan `ma7` (rata-rata 7 hari).
- Metrik: MAE, MAPE, MASE (dibagi rata-rata |y - y_t-7| di data latih; MASE < 1 berarti
  mengalahkan seasonal naive), dan bias.

## Ringkasan berbantuan LLM

Angka agregat per komoditas dikirim sebagai JSON ke endpoint bergaya OpenAI
(9Router atau Ollama `/v1`). Semua angka pada narasi yang dihasilkan diekstrak dan
dibandingkan dengan payload; kalau ada yang tidak cocok, diminta ulang sekali, dan kalau
masih tidak cocok narasi diganti template deterministik yang dibangun langsung dari payload.
Kolom `status` mencatat mana yang lolos (`llm`) dan mana yang jatuh ke `template`.

## Batasan

- Data berhenti 2026-11-01. DAG ingest bulanan di Airflow masih paused, jadi angka terbaru
  belum masuk. Jalankan ingest dulu sebelum memakai angka untuk keputusan.
- Fitur hari besar (Ramadhan, Lebaran, Nataru) belum dibuat eksplisit; model hanya melihat
  bulan dan hari dalam minggu.
- Forecast bersifat direct per horizon, bukan rekursif, sehingga lintasan antar horizon bisa
  tidak mulus secara monoton. Horizon 1 hari praktis meniru naive.
- Interval kepercayaan belum dibuat.

## Hasil terakhir

Dijalankan 11 Desember 2026 di PC Elysia, origin 1 November 2026 (data terakhir yang tersedia).

| Tabel | Baris |
|---|---|
| `analytics.harga_clean_harian` | 2.803.146 (209.190 baris fokus, 33 di antaranya tanpa harga) |
| `analytics.hasil_forecast` | 5.700 (2 Nov - 1 Des 2026, 190 deret x 30 hari) |
| `analytics.evaluasi_model` | 150 (30 horizon x 5 model) |
| `analytics.ai_ringkasan` | 5 komoditas, semuanya lolos pemeriksaan angka pada percobaan pertama |

MASE, makin kecil makin baik. Di bawah 1 berarti mengalahkan seasonal naive.

| Horizon | lightgbm | lightgbm_delta | naive | seasonal_naive | ma7 |
|---|---|---|---|---|---|
| 7 hari | 0,662 | 0,318 | 0,291 | 0,407 | 0,318 |
| 14 hari | 0,788 | 0,406 | 0,320 | 0,397 | 0,339 |
| 30 hari | 0,768 | 0,541 | 0,373 | 0,450 | 0,391 |

MAE `lightgbm_delta`: 1.218 rupiah (7 hari), 1.365 (14 hari), 2.770 (30 hari).

Kesimpulan yang dilaporkan apa adanya: **naive (harga terakhir) masih terbaik di semua horizon.**
Varian selisih mengalahkan varian level (0,662 -> 0,318 pada 7 hari), tetapi belum mengalahkan
naive. Harga pangan harian di 38 kab/kota bergerak lambat, sehingga menyalin harga terakhir
sulit dikalahkan pada horizon 30 hari. Pipeline tetap memakai `lightgbm_delta` (keluarga ML
terbaik) dan menyimpan naive sebagai pembanding di tabel evaluasi.

