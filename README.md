# Pantau Harga Jatim

[![CI](https://github.com/Devaaldo/pantau-harga-jatim/actions/workflows/ci.yml/badge.svg)](https://github.com/Devaaldo/pantau-harga-jatim/actions/workflows/ci.yml)
[![Lisensi: MIT](https://img.shields.io/badge/lisensi-MIT-blue)](LICENSE)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![Node](https://img.shields.io/badge/node-22-blue)

Dashboard harga bahan pokok Jawa Timur dari data **Siskaperbapo** (Dinas Perindustrian dan
Perdagangan Provinsi Jawa Timur). Harga harian 38 kabupaten/kota dibersihkan, diramal sampai 30
hari ke depan untuk lima komoditas, dan diringkas dalam bahasa Indonesia oleh model bahasa yang
setiap angkanya dicocokkan ulang dengan data sebelum ditampilkan.

Proyek akhir magang Data Engineering & Data Science di SEAL (Social Economic Accelerator Lab).

> **Status.** Pipeline, API, dashboard, dan frontend selesai dan teruji: 28 uji berjalan tanpa
> database, CI hijau di setiap push. Yang belum: deploy ke VM cloud dan naskah laporan akhir.

## Kenapa proyek ini ada

Data harga pangan pemerintah sudah terbuka dan diperbarui harian, tetapi berhenti di tabel: tidak
ada ramalan, tidak ada penanda wilayah yang harganya bergerak tidak wajar, dan tidak ada ringkasan
yang bisa dibaca orang awam. Ringkasan berbantuan AI yang umum dipakai juga sering memuat angka
yang tidak cocok dengan grafiknya. Tiga hal itu dijawab di sini, dan ringkasan AI tidak boleh
tampil sebelum angkanya lolos pemeriksaan.

## Yang ada di dalamnya

- **Ingest harian** (`pipeline/ingest.py`): menarik harga dari gerbang SPLP, mengisi kode
  kabupaten/kota yang tidak dikirim sumber secara otomatis, dibatasi 60 permintaan/menit.
- **Tabel bersih** (`sql/02_build_clean.sql`): 2.902.440 baris, 1.140 hari berurutan tanpa tanggal
  bolong. `avg_price = 0` dibaca sebagai "tidak disurvei" lalu menjadi `NULL`, bukan harga nol.
- **Peringatan dini** (`sql/04_build_anomali.sql`): indikator anomali harga IPA, adaptasi FAO
  GIEWS/SDG 2.c.1, dihitung per tanggal tanpa pernah membaca data sesudahnya.
- **Ramalan** (`pipeline/forecast.py`): enam model, evaluasi rolling-origin 12 jendela, pemilihan
  model per komoditas dan horizon, interval prediksi 80% dan 95% yang cakupannya diuji.
- **Ringkasan AI** (`pipeline/narrate.py`): LLM menulis dari JSON angka, lalu setiap angka di
  teksnya diekstrak dan dicocokkan ke sumber. Gagal dua kali, narasi diganti templat
  deterministik, dan kolom `status` mencatat mana yang lolos.
- **Penyajian**: dashboard Metabase (satu untuk analis, satu untuk publik yang di-embed), API
  FastAPI read-only, frontend React, dan DAG Airflow 3 berisi enam task harian.

## Arsitektur

```mermaid
flowchart LR
  A[API SPLP<br/>Disperindag Jatim] --> B[ingest.py<br/>60 req/menit]
  B --> C[(siskaperbapo<br/>harga_kabkota)]
  C --> D[02_build_clean.sql<br/>04_build_anomali.sql]
  D --> E[(analytics<br/>harga_clean_harian<br/>anomali_harga)]
  E --> F[forecast.py<br/>6 model, rolling-origin]
  F --> G[(analytics<br/>hasil_forecast<br/>evaluasi, interval)]
  G --> H[Metabase<br/>guest embed JWT]
  G --> I[FastAPI<br/>read-only]
  I --> J[React<br/>Cloudflare Pages]
  I --> K[LLM<br/>dan pemeriksa angka]
  L[Airflow 3<br/>0 1 * * *] -.-> B
```

## Hasil

Dievaluasi pada 12 jendela uji 30 hari yang tidak tumpang tindih (cutoff 14 Januari s.d. 10
Desember 2026), data sampai 10 Desember 2026. MASE rata-rata, kecil lebih baik; bandingkan antar
model pada horizon yang sama.

| Horizon | naive | kombinasi | lightgbm_delta | lightgbm | ma7 | seasonal_naive |
|---|---|---|---|---|---|---|
| 1 hari | **0,901** | 1,096 | 1,308 | 2,083 | 2,772 | 4,629 |
| 7 hari | **4,629** | 5,429 | 6,503 | 8,732 | 5,845 | 4,629 |
| 14 hari | **7,674** | 8,489 | 9,880 | 13,129 | 8,615 | 7,674 |
| 30 hari | **12,838** | 13,300 | 14,910 | 17,664 | 13,481 | 14,099 |

MAE rata-rata dalam rupiah, h = 1/7/14/30: `naive` 442 / 1.863 / 2.896 / 4.621, `kombinasi`
479 / 1.864 / 2.970 / 3.815.

**Temuan dilaporkan apa adanya:** `naive`, yaitu harga terakhir, masih yang terbaik pada MASE
agregat di semua horizon. Yang menang bukan model paling rumit, dan itu memang sifat datanya:
harga pangan harian bergerak lambat. Uji Diebold-Mariano dengan koreksi Harvey-Leybourne-Newbold
pada galat harian 360 hari menunjukkan `lightgbm_delta` signifikan lebih buruk dari `naive` di
h = 1, 7, 14 (p < 0,01), sementara `kombinasi` (rata-rata `naive` dan `lightgbm_delta`) setara di
h = 7 dan 14 lalu **signifikan lebih baik di h = 30** (MAE p = 0,034, MSE p = 0,031).

Model produksi dipilih per komoditas dan horizon dari MASE terkecil:

| Komoditas | Horizon memakai `naive` | Horizon memakai `kombinasi` |
|---|---|---|
| Beras Premium | 30 | 0 |
| Minyak Goreng Kemasan Premium | 30 | 0 |
| Bawang Merah | 15 | 15 |
| Cabe Rawit Merah | 12 | 18 |
| Telur Ayam Ras | 7 | 23 |

Komoditas yang harganya relatif diatur (beras, minyak) tetap memakai harga terakhir; komoditas
yang dibentuk pasar dan bermusim (cabe, bawang, telur) mendapat manfaat model di horizon panjang.

**Interval prediksi** diuji jujur: kuantil galat dari 6 jendela lama, cakupannya diukur di 6
jendela baru yang tidak ikut kalibrasi.

| Komoditas | Cakupan 80% | Lebar 80% | Cakupan 95% | Lebar 95% |
|---|---|---|---|---|
| Bawang Merah | 85,0% | 27,0% harga | 97,4% | 44,4% |
| Beras Premium | 82,4% | 0,6% | 94,8% | 3,4% |
| Cabe Rawit Merah | 94,7% | 74,5% | 99,1% | 109,4% |
| Minyak Goreng Kemasan Premium | 93,5% | 2,4% | 98,3% | 8,0% |
| Telur Ayam Ras | **72,4%** | 9,1% | **90,0%** | 15,1% |
| **Rata-rata** | **85,6%** | | **95,9%** | |

Rata-rata tepat sasaran. Per komoditas ada catatan: interval telur terlalu sempit karena paruh uji
lebih bergejolak daripada paruh kalibrasi, interval cabe terlalu lebar dan miring ke atas.

Ablasi fitur kalender hari besar, pembanding Holt-Winters dan SARIMA, serta peta sitasi 13 DOI ada
di [`docs/bahan_laporan_metodologi_hasil.md`](docs/bahan_laporan_metodologi_hasil.md).

## Menjalankan

### Prasyarat

- Python 3.11+
- PostgreSQL 18 berisi tabel `siskaperbapo.harga_kabkota` dan `siskaperbapo.harga_provinsi`
  (tidak disertakan di repo, lihat [Data, atribusi, dan lisensi](#data-atribusi-dan-lisensi))
- Docker untuk Metabase, Node 22 untuk frontend

### Pipeline

```bash
pip install -e ".[dev]"
cp .env.example .env      # koneksi Postgres dan endpoint LLM, lihat komentar di dalamnya

python -m pipeline.run clean      # analytics.harga_clean_harian dan anomali_harga
python -m pipeline.run evaluate   # rolling-origin 12 jendela, sekitar 35 menit
python -m pipeline.run forecast   # ramalan 30 hari, model per komoditas x horizon
python -m pipeline.run narrate    # ringkasan AI dan pemeriksa angka
# atau seluruhnya: python -m pipeline.run all
```

Menarik data baru butuh API key SPLP yang didaftarkan ke pengelola gerbang:

```bash
python -m pipeline.run ingest --dari 2026-12-11 --sampai 2026-12-11
```

### Metabase dan frontend

```bash
docker compose up -d              # Metabase di http://localhost:3000 dan penyaji GeoJSON
# sekali saja di Metabase: buat akun admin, tambah database PostgreSQL (beri nama, misalnya,
# "Siskaperbapo"), daftarkan peta jatim_kabkota (URL http://geo/jatim_kabkota.json, kunci kolom
# `kode`, nama `nama`), lalu buat API key di Admin > Authentication
python scripts/build_dashboard.py --key-file <file-berisi-api-key> --db-name Siskaperbapo

uvicorn api.main:app --port 8000  # backend
cd web && npm ci && npm run dev   # frontend di http://localhost:5173
```

`scripts/build_dashboard.py` idempoten: kartu dicocokkan per nama, dashboard ditulis ulang utuh,
dan ID kartu publik yang boleh ditandatangani untuk embed ditulis ke `api/metabase_ids.json`.

### Uji

Seluruh `tests/` berjalan tanpa database, memakai deret sintetis dan stub Airflow:

```bash
python -m pytest -q    # 28 uji: pipeline, ingest, narasi, statistik, DAG, API
```

CI (`.github/workflows/ci.yml`) menjalankan pytest di Python 3.11, memvalidasi
`deploy/docker-compose.yaml` dengan `docker compose config`, lalu lint dan build `web/`.

## Struktur

```
pipeline/   db, ingest (SPLP), forecast (6 model), stat_benchmark, narrate (LLM + pemeriksa angka), run (CLI)
sql/        01 cek data mentah, 02 bangun tabel bersih, 03 query kartu Metabase, 04 indikator anomali
api/        FastAPI read-only: ringkasan, tren, wilayah, musiman, evaluasi, guest token Metabase, briefing SSE
web/        React 19 + Vite 8: dashboard, kartu Metabase embed, Ringkasan AI
dags/       DAG Airflow 3, enam task harian
scripts/    build_dashboard.py: bangun kartu dan dashboard Metabase lewat API
notebooks/  01 EDA dan evaluasi forecast, 02 pembanding Holt-Winters dan SARIMA
deploy/     compose produksi (Postgres, Metabase, API, Caddy, Airflow) dan runbook VM
docs/       bahan laporan: poin fakta, delapan tabel terverifikasi, peta sitasi
assets/     batas 38 kabupaten/kota Jawa Timur (BIG 2026), kunci = kode BPS
tests/      28 uji tanpa database
```

## Metode

**Ramalan.** Direct multi-horizon: satu LightGBM per horizon h (1 sampai 30 hari), dilatih pada
190 deret sekaligus dengan `komoditas` dan `kabkota_id` sebagai fitur kategorikal. Fiturnya harga di
hari origin, lag 1/7/30 hari, selisih harian dan mingguan, rata-rata 7 hari, volatilitas 30 hari,
hari dalam minggu, bulan, dan kalender hari besar di tanggal target (tanggal dari SKB 3 Menteri,
jadi ex-ante). Enam model dinilai di baris uji yang sama: `lightgbm`, `lightgbm_delta` (selisih
terhadap harga terakhir, penawar jebakan lag-1), `naive`, `seasonal_naive`, `ma7`, dan `kombinasi`.

**Evaluasi.** Rolling-origin 12 jendela 30 hari, bukan satu holdout. Untuk deret tidak stasioner,
holdout berulang memberi taksiran yang paling bisa dipercaya; satu jendela bisa membalik kesimpulan
hanya karena periodenya berbeda. Metrik utama MASE (Hyndman dan Koehler): MAE dibagi rata-rata
perubahan harian di periode latih, skalanya sama untuk semua horizon. Signifikansi memakai
Diebold-Mariano dengan koreksi Harvey-Leybourne-Newbold.

**Anomali.** Adaptasi Indicator of Food Price Anomalies FAO: laju tumbuh majemuk kuartalan (91
hari) dan tahunan (365 hari) dari rata-rata bergerak 30 hari, distandarkan terhadap riwayat deret
itu sendiri dengan jendela membesar dan minimal 180 nilai, lalu IPA = 0,4 kuartalan + 0,6 tahunan.
Status: normal < 0,5 <= waspada < 1 <= siaga. Bedanya dengan FAO, yang memakai data bulanan minimal
lima tahun dan standarisasi per bulan kalender: di sini data harian sekitar tiga tahun, jadi
kenaikan musiman ikut terbaca sebagai anomali.

**Ringkasan AI.** Angka agregat dikirim sebagai JSON ke endpoint bergaya OpenAI. Semua angka di
narasi diekstrak lalu dicocokkan ke payload dengan toleransi 0,5% atau 0,5 satuan. Tidak cocok
berarti satu kali tulis ulang, lalu jatuh ke templat deterministik.

## Batasan

- Data mentah 2023-10-28 s.d. 2026-12-10. Task ingest hanya menarik pembaruan harian kalau
  `SISKAPERBAPO_APIKEY` diisi; kalau kosong, task dilewati dan task berikutnya memverifikasi
  kesegaran data yang ada.
- Ramalan bersifat direct per horizon, bukan rekursif, jadi lintasan antar horizon bisa tidak mulus
  secara monoton.
- Model hanya memakai riwayat harga dan kalender. Cuaca, panen, pasokan, dan kebijakan belum
  masuk; literatur menunjukkan tanpa variabel itu model ML jarang mengalahkan harga terakhir.
- Hyperparameter LightGBM tetap, belum di-tuning.
- Pemilihan model dan pelaporan akurasi memakai jendela uji yang sama, jadi akurasi model terpilih
  sedikit optimistis.
- Ringkasan AI adalah alat bantu baca, bukan pernyataan resmi pemerintah.

## Data, atribusi, dan lisensi

- **Sumber data:** Siskaperbapo, Dinas Perindustrian dan Perdagangan Provinsi Jawa Timur, diakses
  lewat gerbang SPLP (`api-splp.layanan.go.id`). Butuh API key yang didaftarkan ke pengelola.
- **Data mentah tidak disertakan di repo** karena ukurannya (2,9 juta baris) dan hak datanya tetap
  milik sumber. Yang ada di repo adalah kode penarik, pembersih, dan seluruh query analitik.
- **Batas wilayah** 38 kabupaten/kota: Badan Informasi Geospasial 2026, dikemas oleh
  [dmxsan/indonesia-admin-boundaries](https://github.com/dmxsan/indonesia-admin-boundaries) dan
  disimpan sebagai `assets/jatim_kabkota.json`.
- **Lisensi kode:** MIT, lihat [LICENSE](LICENSE). Lisensi itu tidak berlaku untuk data.

## Rujukan

- Cerqueira, V., Torgo, L., & Mozetič, I. (2020). Evaluating time series forecasting models.
  *Machine Learning*, 109, 1997-2028. https://doi.org/10.1007/s10994-020-05910-7
- Diebold, F. X., & Mariano, R. S. (1995). Comparing predictive accuracy. *Journal of Business &
  Economic Statistics*, 13(3), 253-263. https://doi.org/10.1080/07350015.1995.10524599
- Harvey, D., Leybourne, S., & Newbold, P. (1997). Testing the equality of prediction mean squared
  errors. *International Journal of Forecasting*, 13(2), 281-291.
  https://doi.org/10.1016/S0169-2070(96)00719-4
- Hewamalage, H., Ackermann, K., & Bergmeir, C. (2023). Forecast evaluation for data scientists.
  *Data Mining and Knowledge Discovery*, 37, 788-832. https://doi.org/10.1007/s10618-022-00894-5
- Hyndman, R. J., & Koehler, A. B. (2006). Another look at measures of forecast accuracy.
  *International Journal of Forecasting*, 22(4), 679-688.
  https://doi.org/10.1016/j.ijforecast.2006.03.001
- Ke, G., Meng, Q., Finley, T., dkk. (2017). LightGBM: a highly efficient gradient boosting decision
  tree. *NeurIPS*, 30. https://proceedings.neurips.cc/paper_files/paper/2017/hash/6449f44a102fde848669bdd9eb6b76fa-Abstract.html
- Makridakis, S., Spiliotis, E., & Assimakopoulos, V. (2020). The M4 Competition. *International
  Journal of Forecasting*, 36(1), 54-74. https://doi.org/10.1016/j.ijforecast.2019.04.014
- Tashman, L. J. (2000). Out-of-sample tests of forecasting accuracy. *International Journal of
  Forecasting*, 16(4), 437-450. https://doi.org/10.1016/S0169-2070(00)00065-0

Rujukan lain yang dipakai (Holt, Winters, Gardner dan McKenzie, Hyndman dan Khandakar, Mahajan dkk.,
Orozco Cirilo dkk., FAO/UNSD SDG 2.c.1) beserta DOI-nya tercatat di
[`docs/bahan_laporan_metodologi_hasil.md`](docs/bahan_laporan_metodologi_hasil.md).
