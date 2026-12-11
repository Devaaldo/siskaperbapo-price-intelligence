-- 03_metabase_queries.sql
-- Native query untuk kartu Metabase. Ganti nilai komoditas sesuai kebutuhan.

-- 1. KPI terbaru per komoditas fokus (kartu ringkasan).
with terbaru as (
    select distinct on (komoditas) komoditas, tanggal
    from analytics.harga_clean_harian
    where fokus
    order by komoditas, tanggal desc
),
snapshot as (
    select c.komoditas, c.tanggal,
           avg(c.harga)                                  as harga_rata_provinsi,
           avg(c.lag_7)                                  as harga_7_hari_lalu,
           count(*) filter (where c.harga is not null)    as kabkota_disurvei
    from analytics.harga_clean_harian c
    join terbaru t on t.komoditas = c.komoditas and t.tanggal = c.tanggal
    group by c.komoditas, c.tanggal
)
select komoditas, tanggal,
       round(harga_rata_provinsi)                                            as harga_rata,
       round((harga_rata_provinsi - harga_7_hari_lalu) / nullif(harga_7_hari_lalu, 0) * 100, 1)
                                                                             as perubahan_7_hari_persen,
       kabkota_disurvei
from snapshot
order by komoditas;

-- 2. Tren 180 hari terakhir digabung dengan forecast 30 hari ke depan.
--    hasil_forecast hanya berisi prediksi; harga aktual selalu diambil dari tabel bersih.
select tanggal, komoditas, harga as harga_aktual, null::double precision as harga_prediksi, 'aktual' as jenis
from analytics.harga_clean_harian
where fokus
  and komoditas = 'Cabe Rawit Merah / kg'
  and tanggal > (select max(tanggal) - interval '180 days' from analytics.harga_clean_harian)
  and harga is not null
union all
select tanggal_prediksi as tanggal, komoditas, null, yhat, 'prediksi'
from analytics.hasil_forecast
where komoditas = 'Cabe Rawit Merah / kg'
order by tanggal;

-- 3. Peta disparitas: harga terakhir tiap kab/kota dan selisihnya terhadap rata-rata provinsi.
select distinct on (c.kabkota)
       c.kabkota, c.kode_kabupaten_kota,
       round(c.harga)                                                    as harga,
       round(c.harga - c.harga_prov)                                     as selisih_vs_provinsi,
       round((c.harga - c.harga_prov) / nullif(c.harga_prov, 0) * 100, 1) as selisih_persen
from analytics.harga_clean_harian c
where c.fokus
  and c.komoditas = 'Cabe Rawit Merah / kg'
  and c.harga is not null
order by c.kabkota, c.tanggal desc;

-- 4. Ranking volatilitas 30 hari terakhir (simpangan baku return harian).
select distinct on (c.kabkota)
       c.kabkota, round(c.std_ret_30 * 100, 2) as volatilitas_persen_30_hari
from analytics.harga_clean_harian c
where c.fokus
  and c.komoditas = 'Cabe Rawit Merah / kg'
  and c.std_ret_30 is not null
order by c.kabkota, c.tanggal desc;

-- 5. Ringkasan AI terbaru beserta status pemeriksaan angka.
select komoditas, tanggal, narasi, status, percobaan, model
from analytics.ai_ringkasan
where tanggal = (select max(tanggal) from analytics.ai_ringkasan)
order by komoditas;

-- 6. Akurasi model pada jendela uji 30 hari terakhir.
select horizon, model, n_obs,
       round(mae)                as mae,
       round(mape::numeric, 2)   as mape_persen,
       round(mase::numeric, 3)   as mase,
       round(bias)               as bias
from analytics.evaluasi_model
where horizon in (7, 14, 30)
order by horizon, model;
