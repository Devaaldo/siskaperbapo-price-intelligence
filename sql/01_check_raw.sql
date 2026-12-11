-- 01_check_raw.sql
-- Pemeriksaan kondisi tabel mentah sebelum transformasi. Read-only.

-- 1. Rentang dan volume data.
select count(*)                            as baris,
       min(tanggal)                        as tanggal_awal,
       max(tanggal)                        as tanggal_akhir,
       count(distinct tanggal)             as hari,
       count(distinct kabkota_id)          as kabkota,
       count(distinct bp_id)               as komoditas
from siskaperbapo.harga_kabkota;

-- 2. Harga nol atau negatif. avg_price = 0 berarti komoditas tidak disurvei di
--    kab/kota itu pada hari itu, bukan harga gratis.
select count(*) filter (where avg_price = 0)  as harga_nol,
       count(*) filter (where avg_price < 0)  as harga_negatif,
       count(*) filter (where avg_price is null) as harga_null
from siskaperbapo.harga_kabkota;

-- 3. Kelengkapan: komoditas yang punya data di semua 38 kab/kota.
select komoditas, count(distinct kabkota_id) as kabkota_terisi
from siskaperbapo.harga_kabkota
where avg_price > 0
group by komoditas
having count(distinct kabkota_id) = 38
order by komoditas;

-- 4. Densitas deret. Kalau setiap deret (kabkota_id, bp_id) punya baris di semua
--    tanggal, maka LAG(harga, n) di 02_build_clean.sql sama dengan n hari kalender.
select jumlah_hari, count(*) as jumlah_deret
from (select kabkota_id, bp_id, count(*) as jumlah_hari
      from siskaperbapo.harga_kabkota
      group by kabkota_id, bp_id) t
group by jumlah_hari
order by jumlah_hari desc;
