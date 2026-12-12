-- 02_build_clean.sql
-- Membangun analytics.harga_clean_harian dari siskaperbapo.harga_kabkota.
--
-- Idempoten: tabel dibuat sekali, isinya diganti tiap run (TRUNCATE + INSERT)
-- sehingga OID tabel tetap dan metadata Metabase tidak patah.
--
-- Densitas: setiap deret (kabkota_id, bp_id) punya baris di semua tanggal
-- (lihat 01_check_raw.sql kueri 4), jadi LAG(harga, n) = n hari kalender.
--
-- Kolom fokus: 5 komoditas yang dipakai untuk forecast.
--   2  Beras Premium / kg
--   16 Telur Ayam Ras / kg
--   39 Bawang Merah / kg
--   50 Cabe Rawit Merah / kg
--   92 Minyak Goreng Kemasan Premium / liter

create schema if not exists analytics;

create table if not exists analytics.harga_clean_harian (
    tanggal             date             not null,
    bp_id               integer          not null,
    komoditas           text             not null,
    kabkota_id          integer          not null,
    kode_kabupaten_kota text,
    kabkota             text,
    satuan              text,
    harga               double precision,   -- null = tidak disurvei, bukan harga nol
    harga_prov          double precision,
    selisih_prov        double precision,   -- harga - harga_prov
    lag_1               double precision,
    lag_7               double precision,
    lag_30              double precision,
    delta_1             double precision,   -- harga - lag_1
    delta_7             double precision,   -- harga - lag_7
    ma_7                double precision,   -- rata-rata 7 hari terakhir
    std_ret_30          double precision,   -- simpangan baku return harian, 30 hari
    fokus               boolean          not null default false,
    primary key (tanggal, bp_id, kabkota_id)
);

truncate analytics.harga_clean_harian;

insert into analytics.harga_clean_harian
with src as (
    select h.tanggal,
           h.bp_id,
           h.komoditas,
           h.kabkota_id,
           -- loader harian tidak selalu mengisi kode (baris sejak 2026-11-02 kosong); tiap kabkota_id
           -- hanya punya satu kode, jadi diisi dari baris lain kab/kota yang sama
           coalesce(h.kode_kabupaten_kota,
                    max(h.kode_kabupaten_kota) over (partition by h.kabkota_id)) as kode_kabupaten_kota,
           h.kabkota,
           h.satuan,
           case when h.avg_price > 0 then h.avg_price::double precision end as harga,
           p.harga::double precision as harga_prov
    from siskaperbapo.harga_kabkota h
    left join siskaperbapo.harga_provinsi p
           on p.tanggal = h.tanggal
          and p.bp_id = h.bp_id
),
lags as (
    select src.*,
           lag(harga, 1)  over w as lag_1,
           lag(harga, 7)  over w as lag_7,
           lag(harga, 30) over w as lag_30,
           avg(harga)     over (w rows between 6 preceding and current row) as ma_7
    from src
    window w as (partition by kabkota_id, bp_id order by tanggal)
),
rets as (
    select lags.*,
           case when lag_1 > 0 then harga / lag_1 - 1 end as ret
    from lags
),
stats as (
    select rets.*,
           stddev_pop(ret) over (partition by kabkota_id, bp_id
                                 order by tanggal rows between 29 preceding and current row) as std_ret_30
    from rets
)
select tanggal,
       bp_id,
       komoditas,
       kabkota_id,
       kode_kabupaten_kota,
       kabkota,
       satuan,
       harga,
       harga_prov,
       harga - harga_prov as selisih_prov,
       lag_1,
       lag_7,
       lag_30,
       harga - lag_1 as delta_1,
       harga - lag_7 as delta_7,
       ma_7,
       std_ret_30,
       bp_id in (2, 16, 39, 50, 92) as fokus
from stats;
