# Bahan Laporan: Metodologi, Hasil, dan Peta Sitasi

Dokumen ini berisi poin fakta teknis, tabel angka terverifikasi langsung dari basis data dan eksekusi notebook, serta peta sitasi yang sudah dicek melalui API Crossref dan sumber resmi. Seluruh bagian sengaja disusun dalam bentuk poin fakta dan tabel (bukan paragraf siap salin) sebagai bahan penulisan Bab Metodologi dan Bab Hasil oleh penulis.

---

## 1. Bahan Bab Metodologi (Poin Fakta)

### 1.1 Sumber Data dan Pipeline Ingest (`pipeline/ingest.py`)
- Sumber utama: API Siskaperbapo Disperindag Jawa Timur melalui gerbang SPLP (`api-splp.layanan.go.id`), endpoint daftar harga komoditas provinsi (`/price`) dan harga per kabupaten/kota (`/{bp_id}/price/city`).
- Cakupan data mentah di Postgres lokal (`siskaperbapo.harga_kabkota`): 2.902.440 baris, 1.140 hari kalender berurutan (`2023-10-28` s.d. `2026-12-10`, 0 hari bolong), 67 komoditas, 38 kabupaten/kota di Jawa Timur.
- Lima komoditas fokus dipilih untuk pemodelan dan pemantauan publik (`190` deret waktu = `5` komoditas × `38` kab/kota): **Beras Premium (/ kg)**, **Telur Ayam Ras (/ kg)**, **Bawang Merah (/ kg)**, **Cabe Rawit Merah (/ kg)**, dan **Minyak Goreng Kemasan Premium (/ liter)**.
- Pembatasan laju permintaan API SPLP ditetapkan 60 permintaan per menit (`jeda = 1,05` detik per panggilan) dengan percobaan ulang hingga 6 kali serta backoff `15 × (i + 1)` detik.
- Perbaikan celah data historis: skrip penarikan awal sempat mengosongkan kolom `kode_kabupaten_kota` pada `99.294` baris sejak `2026-11-02`; `pipeline/ingest.py` mengisi kode tersebut otomatis dari riwayat `kabkota_id` di DB dengan fallback normalisasi nama wilayah ke `assets/jatim_kabkota.json` (batas wilayah 38 kab/kota BIG 2026).

### 1.2 Pembersihan Data dan Transformasi (`sql/02_build_clean.sql`)
- Tabel `analytics.harga_clean_harian` dibangun ulang secara idempoten (`TRUNCATE + INSERT` agar OID tabel terjaga bagi metadata Metabase).
- Definisi nilai nol: `avg_price = 0` (`436.662` baris di `harga_kabkota`, atau ~15,04% seluruh data) berarti komoditas tidak disurvei pada hari dan wilayah tersebut, bukan harga nol rupiah; di tabel bersih nilainya diubah menjadi `NULL` (`case when h.avg_price > 0 then h.avg_price::double precision end`).
- Perbaikan kode wilayah di lapis analitik: `coalesce(h.kode_kabupaten_kota, max(h.kode_kabupaten_kota) over (partition by h.kabkota_id))` menghasilkan `0` baris kode kosong pada `analytics.harga_clean_harian`.
- Fitur deret waktu kausal yang dibangun via window SQL per `(kabkota_id, bp_id)` berurut tanggal: `lag_1`, `lag_7`, `lag_30`, rata-rata bergerak `ma_7`, selisih `delta_1` dan `delta_7`, selisih terhadap rata-rata provinsi (`selisih_prov`), serta volatilitas `std_ret_30` (simpangan baku populasi 30 hari dari return harian `harga / lag_1 - 1`).

### 1.3 Indikator Anomali Harga (`sql/04_build_anomali.sql`)
- Adaptasi dari **Indicator of Food Price Anomalies (IFPA / SDG Indicator 2.c.1)** oleh FAO (Food and Agriculture Organization).
- Perhitungan per `(kabkota_id, bp_id)`:
  - Basis harga dihaluskan dengan rata-rata bergerak 30 hari (`ma30`).
  - Laju pertumbuhan majemuk kuartalan (`CGR_91 = (ma30_t / ma30_{t-91})^(365/91) - 1`) dan tahunan (`CGR_365 = ma30_t / ma30_{t-365} - 1`).
  - Standardisasi z-score memakai **jendela membesar (expanding window)** sampai tanggal `t` (`rows between unbounded preceding and current row`), minimal 180 titik riwayat agar nilai historis tidak pernah membaca data masa depan (`look-ahead free`).
  - Skor gabungan: `IPA = 0,4 × z_CGR91 + 0,6 × z_CGR365`.
  - Ambang kategori status: `normal` (`IPA < 0,5`), `waspada` (`0,5 <= IPA < 1,0`), `siaga` (`IPA >= 1,0`).
- Perbedaan metodologis terhadap FAO resmi (wajib dicatat di pembahasan):
  - FAO memakai data bulanan minimal 5 tahun dan menstandarkan tiap bulan kalender secara berbobot antar-bulan yang sama (`year-on-year monthly weight`).
  - Sistem ini memakai data harian ~3 tahun dan menstandarkan terhadap seluruh riwayat tanpa bobot bulan kalender, sehingga kenaikan musiman (misal menjelang hari raya) tetap ikut terbaca sebagai anomali, dan harga yang sedang turun dari puncak tinggi masih dapat berstatus siaga selama level rata-rata 30 harinya tinggi terhadap riwayat.

### 1.4 Pemodelan Forecast Multi-Horizon (`pipeline/forecast.py`)
- Strategi **direct multi-horizon**: satu estimator `LGBMRegressor` (`n_estimators=300`, `learning_rate=0.05`, `num_leaves=31`, `min_child_samples=20`, `subsample=0.9`, `random_state=0`) dilatih untuk masing-masing horizon `h = 1..30` pada seluruh 190 deret sekaligus dengan `komoditas` dan `kabkota_id` sebagai fitur kategorikal.
- Himpunan 17 fitur di hari origin `t`: `harga`, `lag_1`, `lag_7`, `lag_30`, `delta_1`, `delta_7`, `ma_7`, `std_ret_30`, `dow`, `month`, `komoditas`, `kabkota_id`, serta 5 fitur **kalender hari besar ex-ante** pada tanggal target `t + h` berdasarkan jadwal SKB 3 Menteri (2023–2027): `hari_ke_lebaran` (dipotong 60 hari), `hari_sejak_lebaran` (30), `hari_ke_iduladha` (30), `hari_ke_natal` (30), dan `hari_sejak_natal` (14).
- Enam model produksi yang dievaluasi pada himpunan baris uji yang sama:
  1. `naive`: harga terakhir yang diketahui di origin `t` (`harga.fillna(lag_1)`).
  2. `seasonal_naive`: harga aktual pada hari pekan yang sama tepat sebelum target (`t + h - 7 * ceil(h / 7)`).
  3. `ma7`: rata-rata bergerak 7 hari sampai `t`.
  4. `lightgbm`: prediksi langsung pada level harga.
  5. `lightgbm_delta`: `naive + LGBM(target - naive)` (dirancang untuk menghindari jebakan regresi level `lag-1`).
  6. `kombinasi`: rata-rata bobot sama `(naive + lightgbm_delta) / 2` (merujuk temuan M4 Competition bahwa kombinasi sederhana mengurangi risiko ramalan ekstrem tanpa estimasi bobot tambahan).
- Protokol **evaluasi rolling-origin**: 12 jendela uji masing-masing sepanjang 30 hari yang tidak tumpang tindih, mundur dari `2026-12-10` (cutoff `2026-01-14` s.d. `2026-12-10`, `5.700` baris uji per model × horizon × jendela). Data latih untuk setiap horizon `h` dibatasi agar `target_tanggal < uji_mulai`.
- Metrik akurasi utama: **MASE** (Hyndman & Koehler 2006), yaitu `|e| / skala` dengan `skala = mean(|harga_t - harga_{t-1}|)` tiap deret pada periode latih (identik di semua horizon sehingga perbandingan adil dilakukan antarmodel pada horizon yang sama), disertai MAE (rupiah), MAPE (%), dan bias (rupiah).
- Pemilihan model ramalan produksi: per `(komoditas × horizon)` dipilih model dengan MASE rata-rata 12 jendela terkecil (`naive` ikut sebagai kandidat; seri dimenangkan `naive`).
- Interval prediksi empiris 80% dan 95%: dihitung dari kuantil galat relatif `rel = y / yhat - 1` (`q10`/`q90` dan `q025`/`q975`) model terpilih per komoditas × horizon; diuji secara jujur out-of-sample dengan mengkalibrasi kuantil pada 6 jendela lebih lama lalu mengukur cakupan empirisnya pada 6 jendela lebih baru (`205.200` observasi per komoditas per tingkat nominal).

### 1.5 Pembanding Statistik Klasik dan Uji Signifikansi (`pipeline/stat_benchmark.py`)
- Penambahan pembanding statistik parametrik:
  1. **Holt-Winters** (`ExponentialSmoothing` tren aditif teredam + musiman aditif periode 7 hari, fallback ke Holt non-musiman teredam lalu `naive` bila deret konstan/pendek).
  2. **SARIMA(1,1,1)(0,1,1,7)** (`SARIMAX`, `maxiter=50`, fallback ke Holt-Winters bila tidak konvergen).
- Skema **12 asal tetap (fixed origin)** berjarak 30 hari (`2025-12-15` s.d. `2026-11-10`) meramal `h = 1..30` ke depan, menjaga seluruh model diuji pada periode target identik (`2025-12-16` s.d. `2026-12-10`, 360 hari berurutan).
- Pencegahan kebocoran data: prapemrosesan deret statistik hanya memakai `.asfreq("D").ffill().dropna()` sampai tanggal origin (`<= origin`), dilarang memakai `.bfill()`.
- Uji signifikansi statistik: uji **Diebold-Mariano dengan koreksi Harvey-Leybourne-Newbold (DM-HLN, 1997)** pada selisih galat absolut (MAE) dan galat kuadrat (MSE) terhadap `naive`:
  - Uji gabungan lintasan harian 360 hari (`n = 360`, penyesuaian autokorelasi Bartlett sampai lag `h = 30`).
  - Uji per horizon tunggal di origin terpisah (`h = 1, 7, 14, 30`; `n = 12` titik origin independen, `h_dm = 1`).
- Ruang lingkup eksperimen (`notebooks/02_pembanding_statistik.ipynb`):
  - **Level Provinsi** (rata-rata harian 5 komoditas × 12 origin × 30 horizon): menguji ke-6 model termasuk SARIMA penuh dan Holt-Winters.
  - **Panel 190 Deret Kab/Kota** (190 deret × 12 origin): menguji `naive`, `seasonal_naive`, dan `holt_winters` penuh di `h = 1..30` (`2.280` pemodelan Holt-Winters paralel), serta `lightgbm_delta` dan `kombinasi` pada horizon kunci `h = 1, 7, 14, 30` pada origin tetap yang sama.

### 1.6 Ringkasan AI dengan Verifikasi Angka & Arsitektur Sistem (`pipeline/narrate.py`, `api/`, `web/`, `dags/`)
- **Pemeriksa angka deterministik (`pipeline/narrate.py`):** setiap narasi hasil LLM diekstrak seluruh angkanya dan dicocokkan ke JSON payload sumber (toleransi relatif 0,5% atau selisih absolut 0,5 satuan, menolak keluaran kosong/terpotong); gagal verifikasi memicu 1× percobaan ulang, dan kegagalan kedua otomatis memakai templat deterministik (`status = llm` vs `template`).
- Mode batch tabel `analytics.ai_ringkasan` dijalankan per jadwal pipeline; antarmuka web menyediakan briefing on-demand lewat `POST /api/briefing` berbasis SSE (*Server-Sent Events*) memakai Gemma 4 (`gemma-4-26b-a4b-it`, `LLM_REASONING_EFFORT=minimal`), cache 6 jam untuk hasil `llm`, dan pembatas laju 6 permintaan/menit per IP.
- **Orkestrasi dan penyajian:** Postgres 18 (`siskaperbapo.*` dan `analytics.*`), DAG Airflow 3 (`dags/siskaperbapo_price_intelligence.py`, jadwal `0 1 * * *` WIB, 6 task: `tarik_data_splp >> cek_data_mentah >> bangun_clean_dan_anomali >> evaluasi_rolling >> jalankan_forecast >> buat_ringkasan_ai`), Metabase v0.65.9.3 (guest embed JWT HS256 ber-allowlist dengan `custom-context` mengunci filter komoditas), FastAPI read-only (`api/main.py`), frontend React 19 + Vite 8 + TypeScript 7 (`web/`) dengan *lazy mounting* kartu Metabase di bawah lipatan layar via `IntersectionObserver`, serta Caddy reverse proxy HTTPS dan konfigurasi produksi `deploy/`.

---

## 2. Bahan Bab Hasil & Pembahasan (Tabel & Poin Fakta Terverifikasi)

### Tabel 1. Audit Kualitas Data Mentah vs Tabel Bersih (Postgres Live)
| Ukuran Audit | `siskaperbapo.harga_kabkota` (Mentah) | `analytics.harga_clean_harian` (Bersih) | Keterangan |
|---|---|---|---|
| Jumlah baris total | 2.902.440 | 2.902.440 | Paritas baris 100% |
| Jumlah baris fokus (5 komoditas) | 216.600 | 216.600 | 5 komoditas × 38 kab/kota × 1.140 hari |
| Rentang tanggal | 2023-10-28 s.d. 2026-12-10 | 2023-10-28 s.d. 2026-12-10 | 1.140 hari berurutan, 0 hari bolong |
| Nilai `avg_price = 0` / `harga IS NULL` | 436.662 (`avg_price = 0`) | 436.663 (`harga IS NULL`, 15,04%; 33 di fokus) | Tidak disurvei, dikecualikan dari agregasi |
| Baris `kode_kabupaten_kota IS NULL` | 99.294 (`>= 2026-11-02`) | 0 | Diperbaiki lewat window kab/kota & `ingest.py` |

### Tabel 2. Distribusi Status Anomali IPA (5 Komoditas Fokus)
| Cakupan | Normal | Waspada | Siaga | Total Baris Valid |
|---|---|---|---|---|
| Seluruh riwayat valid (`>= 180` titik) | 77.565 (70,18%) | 17.947 (16,24%) | 15.008 (13,58%) | 110.520 |
| Snapshot hari terakhir (`2026-12-10`) | 165 (86,8%) | 17 (8,9%) | 8 (4,2%) | 190 |
| Rincian `2026-12-10`: Minyak Goreng Kemasan | 21 | 10 | 7 | 38 |
| Rincian `2026-12-10`: Beras Premium | 33 | 4 | 1 | 38 |
| Rincian `2026-12-10`: Cabe Rawit Merah | 35 | 3 | 0 | 38 |
| Rincian `2026-12-10`: Bawang Merah | 38 | 0 | 0 | 38 |
| Rincian `2026-12-10`: Telur Ayam Ras | 38 | 0 | 0 | 38 |

### Tabel 3. Evaluasi Rolling-Origin Produksi (`analytics.evaluasi_model`, 12 Jendela × 30 Hari, 5.700 Baris/Model/Horizon/Jendela)
| Horizon | `naive` MASE (MAE Rp) | `kombinasi` MASE (MAE Rp) | `lightgbm_delta` MASE (MAE Rp) | `lightgbm` MASE (MAE Rp) | `ma7` MASE (MAE Rp) | `seasonal_naive` MASE (MAE Rp) |
|---|---|---|---|---|---|---|
| 1 hari | **0,901** (441,6) | 1,096 (479,0) | 1,308 (545,8) | 2,083 (578,2) | 2,772 (1.126,2) | 4,629 (1.862,9) |
| 7 hari | **4,629** (1.862,9) | 5,429 (1.864,0) | 6,503 (2.153,1) | 8,732 (2.260,9) | 5,845 (2.235,0) | **4,629** (1.862,9) |
| 14 hari | **7,674** (2.896,1) | 8,489 (2.969,6) | 9,880 (3.598,7) | 13,129 (3.708,5) | 8,615 (3.192,7) | **7,674** (2.896,1) |
| 30 hari | **12,838** (4.621,4) | 13,300 (**3.815,3**) | 14,910 (3.964,9) | 17,664 (4.305,3) | 13,481 (4.820,7) | 14,099 (5.033,8) |

Poin temuan uji DM-HLN 360 hari (`analytics.galat_harian` vs `naive`):
- `lightgbm_delta` signifikan kalah dari `naive` pada `h = 1` (MAE `+Rp104,17`, `p < 0,0001`), `h = 7` (`+Rp290,27`, `p = 0,0082`), dan `h = 14` (`+Rp702,54`, `p = 0,0046`), serta tidak berbeda nyata di `h = 30` (`-Rp656,24`, `p = 0,3138`).
- `kombinasi` setara dengan `naive` pada MAE `h = 7` (`+Rp1,03`, `p = 0,9866`) dan `h = 14` (`+Rp73,27`, `p = 0,6243`), namun **unggul signifikan di `h = 30`** baik pada MAE (`-Rp806,09`, `dm = -2,125`, `p = 0,0343`) maupun MSE (`dm = -2,161`, `p = 0,0314`).
- Di `h = 1`, `kombinasi` sedikit lebih buruk dalam MAE (`+Rp37,40`, `p < 0,0001`) tetapi memiliki MSE lebih kecil (`p = 0,0090`).

### Tabel 4. Pemilihan Model per Komoditas (`analytics.hasil_forecast`, 30 Horizon) dan Efek Kalender
| Komoditas | Horizon Memakai `naive` | Horizon Memakai `kombinasi` | Efek Fitur Kalender pada MASE `kombinasi` |
|---|---|---|---|
| Beras Premium / kg | 30 | 0 | +1,6% (tetap jatuh ke `naive`) |
| Minyak Goreng Kemasan Premium / liter | 30 | 0 | +1,4% (tetap jatuh ke `naive`) |
| Bawang Merah / kg | 15 | 15 | +2,8% |
| Cabe Rawit Merah / kg | 12 | 18 | **-3,0%** |
| Telur Ayam Ras / kg | 7 | 23 | **-2,0%** |

Catatan ablasi fitur kalender (12 jendela, baris uji identik vs tanpa fitur kalender):
- MAE rupiah `kombinasi` turun 2–4% pada `h = 7` (`p = 0,006` DM-HLN) dan `h = 14`, sedangkan pada `h = 1` galat `lightgbm_delta` memburuk `+Rp12` (`p = 0,002`).
- Fitur dipertahankan karena perbaikan muncul pada komoditas bermusim (cabe, telur), sementara komoditas stabil (beras, minyak) tetap diamankan oleh seleksi ke `naive`.

### Tabel 5. Cakupan Empiris Interval Prediksi (`analytics.cakupan_interval`, 205.200 Obs/Komoditas, Uji Out-of-Sample 6 Jendela Baru)
| Komoditas | Cakupan 80% | Lebar Rata 80% (% Harga) | Cakupan 95% | Lebar Rata 95% (% Harga) |
|---|---|---|---|---|
| Bawang Merah / kg | 85,0% | 27,0% | 97,4% | 44,4% |
| Beras Premium / kg | 82,4% | 0,6% | 94,8% | 3,4% |
| Cabe Rawit Merah / kg | 94,7% | 74,5% | 99,1% | 109,4% |
| Minyak Goreng Kemasan Premium / liter | 93,5% | 2,4% | 98,3% | 8,0% |
| Telur Ayam Ras / kg | **72,4%** | 9,1% | **90,0%** | 15,1% |
| **Rata-rata 5 komoditas** | **85,6%** | — | **95,9%** | — |

Poin temuan interval prediksi:
- Rata-rata cakupan empiris 85,6% (target 80%) dan 95,9% (target 95%) tepat sedikit konservatif.
- Telur Ayam Ras mengalami *undercoverage* (72,4% dan 90,0%) karena 6 jendela uji baru lebih bergejolak daripada 6 jendela kalibrasi lama; Cabe Rawit Merah mengalami kondisi sebaliknya dan intervalnya miring ke atas (sesuai karakter lonjakan harga cabe).

### Tabel 6. Pembanding Statistik Level Provinsi (12 Asal Tetap × 30 Horizon, `notebooks/02_pembanding_statistik.ipynb`)
| Horizon | `holt_winters` MASE (MAE Rp) | `sarima` MASE (MAE Rp) | `kombinasi` MASE (MAE Rp) | `naive` MASE (MAE Rp) | `lightgbm_delta` MASE (MAE Rp) | `seasonal_naive` MASE (MAE Rp) |
|---|---|---|---|---|---|---|
| 1 hari | **0,555** (226,6) | 0,598 (257,7) | 0,599 (276,5) | 0,655 (277,7) | 0,710 (336,4) | 3,727 (1.243,4) |
| 7 hari | **3,651** (1.258,4) | 3,666 (**1.208,3**) | 4,173 (1.400,2) | 4,690 (1.560,6) | 4,886 (1.682,4) | 4,690 (1.560,6) |
| 14 hari | **5,647** (1.891,7) | 5,978 (2.288,4) | 6,016 (2.102,6) | 7,273 (2.385,5) | 6,975 (2.523,8) | 7,273 (2.385,5) |
| 30 hari | **12,008** (**3.772,8**) | 13,958 (5.943,9) | 12,913 (3.881,0) | 12,625 (4.106,1) | 17,988 (4.930,5) | 13,842 (4.468,2) |

MASE Level Provinsi pada `h = 30` per komoditas & hasil DM-HLN:
- `holt_winters` unggul signifikan dibanding `naive` pada uji DM-HLN gabungan 360 hari MAE (`mean_diff = -Rp359,77`, `dm = -2,1624`, **`p = 0,0312`**); pada uji terpisah per horizon (`n = 12` titik origin), selisih pada `h = 14` mendekati ambang signifikansi (`-Rp493,76`, `p = 0,0541`).
- `sarima` mencatat MAE terkecil di `h = 7` (`Rp1.208,3`), namun meleset besar di `h = 30` (`Rp5.943,9`, MASE `13,958`) akibat lonjakan ekstrapolasi pada Cabe Rawit Merah (`MASE 21,390`, DM-HLN 360 hari `+Rp2.890,78`, `dm = +2,1754`, **`p = 0,0303`** lebih buruk dari `naive`).
- Pada Beras Premium (agregat provinsi relatif stabil), `holt_winters` lebih buruk signifikan daripada `naive` (`+Rp7,19`, `dm = +2,1397`, `p = 0,0331`).

### Tabel 7. Pembanding Statistik Panel 190 Deret Kab/Kota (12 Asal Tetap Identik, `notebooks/02_pembanding_statistik.ipynb`)
| Horizon | `naive` MASE (MAE Rp) | `holt_winters` MASE (MAE Rp) | `kombinasi` MASE (MAE Rp) | `lightgbm_delta` MASE (MAE Rp) | `seasonal_naive` MASE (MAE Rp) |
|---|---|---|---|---|---|
| 1 hari | **0,764** (**425,9**) | 1,096 (480,2) | 0,983 (454,7) | 1,209 (493,9) | 4,233 (1.632,7) |
| 7 hari | **4,045** (1.813,1) | 4,304 (**1.803,6**) | 4,947 (1.922,1) | 6,121 (2.333,4) | **4,045** (1.813,1) |
| 14 hari | **7,077** (2.714,0) | 7,386 (**2.705,3**) | 7,950 (2.828,0) | 9,389 (3.523,2) | **7,077** (2.714,0) |
| 30 hari | **13,050** (4.442,6) | 13,774 (4.488,1) | 13,964 (**4.038,4**) | 16,444 (5.043,7) | 14,779 (4.918,6) |

Poin temuan kunci kontras Agregasi Provinsi vs Panel 190 Deret:
- Keunggulan Holt-Winters di rata-rata provinsi menghilang pada 190 deret individual kab/kota: `naive` mencatat **MASE terendah di seluruh 4 horizon kunci (`0,764 / 4,045 / 7,077 / 13,050`)**.
- Uji DM-HLN panel 190 deret (360 hari target vs `naive`): `holt_winters` tidak berbeda nyata secara agregat (`mean_diff = +Rp3,92`, `dm = 0,1550`, `p = 0,8769`), namun kalah signifikan di `h = 1` (`+Rp54,21`, `dm = 6,5306`, `p < 0,0001`).
- Uji DM-HLN panel per komoditas (360 hari MAE): `holt_winters` kalah signifikan dari `naive` pada **Beras Premium** (`+Rp6,85`, `dm = 12,6881`, `p < 0,0001`), **Minyak Goreng Kemasan Premium** (`+Rp12,29`, `dm = 4,4053`, `p < 0,0001`), dan **Telur Ayam Ras** (`+Rp20,07`, `dm = 2,7473`, `p = 0,0063`), serta setara secara statistik pada **Bawang Merah** (`+Rp23,81`, `p = 0,5168`) dan **Cabe Rawit Merah** (`-Rp43,16`, `p = 0,7248`).
- Pada horizon 30 hari di panel 190 deret, `kombinasi` tetap menghasilkan MAE rupiah rata-rata terendah (`Rp4.038,4` vs `naive` `Rp4.442,6`), selaras dengan hasil tabel produksi utama (MASE tetap dimenangkan `naive` karena komoditas bergejolak berbobot rupiah tinggi mendominasi MAE).

### Tabel 8. Evaluasi Ringkasan AI dan Kinerja Antarmuka Web
| Komponen | Hasil Terukur | Detail |
|---|---|---|
| Batch `analytics.ai_ringkasan` (`2026-12-10`) | 5/5 status `llm` | Percobaan: `1` (Bawang, Cabe, Minyak), `2` (Beras, Telur); 0 jatuh ke `template` |
| Endpoint SSE `/api/briefing` (Gemma 4) | 4/4 teruji status `llm` | `gemma-4-26b-a4b-it`, `LLM_REASONING_EFFORT=minimal` (~1 detik respons) |
| Build produksi frontend (`web/`) | JS `243,63 kB` (`76,68 kB` gzip); CSS `10,41 kB` (`3,13 kB` gzip) | 0 error `oxlint` |
| Render awal iframe Metabase (`IntersectionObserver`) | Desktop 3/4 mount; Mobile 1/4 mount | Kartu di bawah lipatan layar ditunda sampai mendekati viewport, 0 overflow (`1440px` & `390px`) |

### 2.1 Keterbatasan dan Ancaman Validitas (Poin Fakta)
- Tidak ada fitur eksogen di luar harga historis dan kalender hari besar (belum memuat data curah hujan, masa panen, stok distributor, atau intervensi operasi pasar).
- Pemilihan model per komoditas memakai MASE dari 12 jendela uji yang sama dengan pelaporan akurasi, sehingga angka akurasi gabungan model terpilih sedikit optimistis dibandingkan evaluasi bersarang (*nested evaluation*).
- Jumlah contoh hari raya di periode latih baru mencakup 3 kali Idulfitri (`2023–2025/2026`), sehingga pengaruh fitur kalender terhadap besaran lonjakan masih moderat.
- Prediksi bersifat *direct* per horizon tanpa konstrain kontinuitas lintasan antar-horizon.
- Pada uji DM-HLN asal tetap per horizon tunggal (`h = 1, 7, 14, 30`), ukuran sampel efektif `n = 12` membatasi daya statistik uji.
- Adaptasi IPA memakai jendela harian ~3 tahun tanpa pembobotan bulan kalender seperti standar FAO bulanan >= 5 tahun.

---

## 3. Peta Sitasi Terverifikasi

Seluruh DOI jurnal diverifikasi langsung lewat `api.crossref.org/works/<doi>`, publikasi LightGBM lewat indeks OpenAlex (`W2768348081`), dan metadata SDG 2.c.1 lewat HTTP `200` pada dokumen UNSD.

| Bagian / Klaim | Penulis & Judul | Penerbit / Jurnal (Tahun) | DOI / URL Resmi | Status |
|---|---|---|---|---|
| Skala akurasi MASE & batas perbandingan antar-horizon | Hyndman, R. J., & Koehler, A. B. — *Another look at measures of forecast accuracy* | *International Journal of Forecasting* (2006) | `10.1016/j.ijforecast.2006.03.001` | Crossref OK |
| Evaluasi rolling-origin out-of-sample | Tashman, L. J. — *Out-of-sample tests of forecasting accuracy: an analysis and review* | *International Journal of Forecasting* (2000) | `10.1016/S0169-2070(00)00065-0` | Crossref OK |
| Holdout berulang untuk deret tidak stasioner | Cerqueira, V., Torgo, L., & Mozetič, I. — *Evaluating time series forecasting models: an empirical study on performance estimation methods* | *Machine Learning* (2020) | `10.1007/s10994-020-05910-7` | Crossref OK |
| Praktik baik & jebakan evaluasi forecast (termasuk kebocoran) | Hewamalage, H., Ackermann, K., & Bergmeir, C. — *Forecast evaluation for data scientists: common pitfalls and best practices* | *Data Mining and Knowledge Discovery* (2023) | `10.1007/s10618-022-00894-5` | Crossref OK |
| Uji perbandingan akurasi dua model | Diebold, F. X., & Mariano, R. S. — *Comparing Predictive Accuracy* | *Journal of Business & Economic Statistics* (1995) | `10.1080/07350015.1995.10524599` | Crossref OK |
| Koreksi sampel kecil pada uji Diebold-Mariano (HLN) | Harvey, D., Leybourne, S., & Newbold, P. — *Testing the equality of prediction mean squared errors* | *International Journal of Forecasting* (1997) | `10.1016/S0169-2070(96)00719-4` | Crossref OK |
| Rasional model `kombinasi` bobot sama (temuan M4) | Makridakis, S., Spiliotis, E., & Assimakopoulos, V. — *The M4 Competition: 100,000 time series and 61 forecasting methods* | *International Journal of Forecasting* (2020) | `10.1016/j.ijforecast.2019.04.014` | Crossref OK |
| Sulitnya ML mengalahkan `naive` pada harga komoditas pangan tanpa variabel eksogen | Mahajan, P., Muley, A., & Fegade, S. — *Forecasting agricultural commodity prices using machine learning models* | *Discover Informatics* (2026) | `10.1007/s44564-026-00015-0` | Crossref OK |
| Kompleksitas model vs benchmark sederhana pada harga pangan | Cirilo, S. O., Vargas-Canales, J. M., & Jarquín, J. L. — *Do Complex Forecasting Models Beat Simple Benchmarks? A Small-Sample Case Study of Wheat, Corn, and Soybean Prices* | *Forecasting* (2026) | `10.3390/forecast8050092` | Crossref OK |
| Algoritma LightGBM (`LGBMRegressor`) | Ke, G., Meng, Q., Finley, T., dkk. — *LightGBM: A Highly Efficient Gradient Boosting Decision Tree* | *Advances in Neural Information Processing Systems (NeurIPS)* (2017) | `https://proceedings.neurips.cc/paper_files/paper/2017/hash/6449f44a102fde848669bdd9eb6b76fa-Abstract.html` | OpenAlex `W2768348081` |
| Pemulusan eksponensial tren linear & musiman (Holt-Winters) | Holt, C. C. — *Forecasting seasonals and trends by exponentially weighted moving averages* | *International Journal of Forecasting* (2004) | `10.1016/j.ijforecast.2003.09.015` | Crossref OK |
| Komponen musiman aditif/multiplikatif Holt-Winters | Winters, P. R. — *Forecasting Sales by Exponentially Weighted Moving Averages* | *Management Science* (1960) | `10.1287/mnsc.6.3.324` | Crossref OK |
| Pemulusan eksponensial dengan tren teredam (`damped_trend`) | Gardner, E. S., & McKenzie, E. — *Forecasting Trends in Time Series* | *Management Science* (1985) | `10.1287/mnsc.31.10.1237` | Crossref OK |
| Kerangka pemodelan ARIMA musiman & eksponensial | Hyndman, R. J., & Khandakar, Y. — *Automatic Time Series Forecasting: The forecast Package for R* | *Journal of Statistical Software* (2008) | `10.18637/jss.v027.i03` | Crossref OK |
| Definisi Indicator of Food Price Anomalies (SDG 2.c.1) | Food and Agriculture Organization (FAO) / UNSD — *SDG Indicator 2.c.1 Metadata* | UN Statistics Division | `https://unstats.un.org/sdgs/metadata/files/Metadata-02-0c-01.pdf` | HTTP 200 OK |
| Batas wilayah administratif 38 kab/kota Jawa Timur | Badan Informasi Geospasial (BIG, 2026), dikemas dalam `dmxsan/indonesia-admin-boundaries` | BIG RI / `assets/jatim_kabkota.json` | — (atribusi resmi BIG 2026) | Diverifikasi lokal (`38/38` cocok) |
