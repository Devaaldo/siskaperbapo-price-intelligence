-- 03_metabase_queries.sql
-- Native query untuk dashboard Metabase "Siskaperbapo Price Intelligence" (v2).
-- Tiap blok diawali "-- @kunci"; scripts/build_dashboard.py membaca blok ini.
-- {{komoditas}} = variabel teks yang diisi filter dashboard (default Cabe Rawit Merah / kg).

-- @harga_provinsi
-- Rata-rata harga provinsi per hari, 90 hari terakhir (smart scalar: angka terakhir + perubahan).
select tanggal, round(avg(harga)::numeric) as harga_rata_provinsi
from analytics.harga_clean_harian
where komoditas = {{komoditas}}
  and harga is not null
  and tanggal > (select max(tanggal) from analytics.harga_clean_harian) - 90
group by tanggal
order by tanggal;

-- @perubahan_30
-- Perubahan harga rata-rata provinsi terhadap 30 hari sebelumnya (%).
with d as (
    select tanggal, avg(harga) as h
    from analytics.harga_clean_harian
    where komoditas = {{komoditas}} and harga is not null
    group by tanggal
)
select round(((select h from d order by tanggal desc limit 1)
            / nullif((select h from d where tanggal = (select max(tanggal) from d) - 30), 0) - 1)::numeric * 100, 1)
       as perubahan_30_hari_persen;

-- @koefisien_variasi
-- Disparitas antar kab/kota pada tanggal terakhir: simpangan baku / rata-rata (%).
select round((stddev_samp(harga) / nullif(avg(harga), 0) * 100)::numeric, 1) as koefisien_variasi_persen
from analytics.harga_clean_harian
where komoditas = {{komoditas}}
  and harga is not null
  and tanggal = (select max(tanggal) from analytics.harga_clean_harian);

-- @jumlah_siaga
-- Jumlah kab/kota berstatus siaga (IPA >= 1) pada tanggal terakhir.
select count(*) filter (where status = 'siaga') as kabkota_siaga
from analytics.anomali_harga
where komoditas = {{komoditas}}
  and tanggal = (select max(tanggal) from analytics.anomali_harga);

-- @matriks_anomali
-- Status IPA tiap kab/kota x 5 komoditas fokus, tanggal terakhir. Teks status selalu tampil,
-- warna hanya penanda tambahan.
select kabkota,
       replace(replace(replace(komoditas, ' / kg', ''), ' / liter', ''), ' Kemasan Premium', '') as komoditas,
       coalesce(status || ' · ' || replace(to_char(ipa, 'FM990.00'), '.', ','), 'n/a') as status_ipa
from analytics.anomali_harga
where fokus
  and tanggal = (select max(tanggal) from analytics.anomali_harga)
order by kabkota, komoditas;

-- @kpi_fokus
-- Harga terbaru per komoditas fokus dan perubahan 7 hari.
with terbaru as (
    select max(tanggal) as tanggal from analytics.harga_clean_harian
),
snapshot as (
    select c.komoditas,
           avg(c.harga)                               as harga_rata_provinsi,
           avg(c.lag_7)                               as harga_7_hari_lalu,
           count(*) filter (where c.harga is not null) as kabkota_disurvei
    from analytics.harga_clean_harian c, terbaru t
    where c.fokus and c.tanggal = t.tanggal
    group by c.komoditas
)
select komoditas,
       round(harga_rata_provinsi::numeric) as harga_rata,
       round(((harga_rata_provinsi - harga_7_hari_lalu) / nullif(harga_7_hari_lalu, 0) * 100)::numeric, 1)
           as perubahan_7_hari_persen,
       kabkota_disurvei
from snapshot
order by komoditas;

-- @tren_forecast
-- 180 hari aktual + 30 hari prediksi dengan interval 80%, rata-rata provinsi per tanggal.
-- hasil_forecast hanya berisi prediksi; harga aktual selalu dari tabel bersih.
select tanggal, round(avg(harga)::numeric) as harga_aktual, null::numeric as harga_prediksi,
       null::numeric as batas_bawah_80, null::numeric as batas_atas_80
from analytics.harga_clean_harian
where komoditas = {{komoditas}}
  and harga is not null
  and tanggal > (select max(tanggal) - interval '180 days' from analytics.harga_clean_harian)
group by tanggal
union all
select tanggal_prediksi, null, round(avg(yhat)::numeric),
       round(avg(yhat_bawah)::numeric), round(avg(yhat_atas)::numeric)
from analytics.hasil_forecast
where komoditas = {{komoditas}}
group by tanggal_prediksi
order by tanggal;

-- @pola_musiman
-- Rata-rata provinsi per minggu ISO, satu garis per tahun. 2023 hanya berisi Okt-Des, jadi tidak dipakai.
select extract(week from tanggal)::int        as minggu_ke,
       extract(isoyear from tanggal)::int::text as tahun,
       round(avg(harga)::numeric)             as harga
from analytics.harga_clean_harian
where komoditas = {{komoditas}}
  and harga is not null
  and extract(isoyear from tanggal) >= 2024
group by 1, 2
order by 2, 1;

-- @peta_harga
-- Harga terakhir yang tersurvei per kab/kota (kode BPS = kunci peta).
select distinct on (kabkota)
       kode_kabupaten_kota as kode, kabkota, round(harga::numeric) as harga
from analytics.harga_clean_harian
where komoditas = {{komoditas}}
  and harga is not null
order by kabkota, tanggal desc;

-- @selisih_provinsi
-- Selisih harga terakhir tiap kab/kota terhadap rata-rata provinsi (%).
select kabkota, selisih_persen
from (
    select distinct on (kabkota)
           kabkota,
           round(((harga - harga_prov) / nullif(harga_prov, 0) * 100)::numeric, 1) as selisih_persen
    from analytics.harga_clean_harian
    where komoditas = {{komoditas}}
      and harga is not null
    order by kabkota, tanggal desc
) s
order by selisih_persen desc;

-- @sebaran_bulanan
-- Sebaran harga rata-rata bulanan 38 kab/kota, 18 bulan terakhir (satu titik = satu kab/kota).
select to_char(date_trunc('month', tanggal), 'YYYY-MM') as bulan,
       kabkota,
       round(avg(harga)::numeric) as harga
from analytics.harga_clean_harian
where komoditas = {{komoditas}}
  and harga is not null
  and tanggal >= date_trunc('month', (select max(tanggal) from analytics.harga_clean_harian)) - interval '17 months'
group by 1, 2
order by 1, 2;

-- @volatilitas_vs_harga
-- Per kab/kota, 90 hari terakhir: harga rata-rata vs volatilitas (simpangan baku return harian).
select kabkota,
       round(avg(harga)::numeric)                  as harga_rata_90_hari,
       round((avg(std_ret_30) * 100)::numeric, 2)  as volatilitas_persen
from analytics.harga_clean_harian
where komoditas = {{komoditas}}
  and tanggal > (select max(tanggal) from analytics.harga_clean_harian) - 90
group by kabkota
having count(harga) > 0;

-- @kurva_mase
-- MASE rata-rata semua jendela uji rolling-origin, per horizon 1-30 dan model.
select horizon, model, round(avg(mase)::numeric, 3) as mase
from analytics.evaluasi_model
group by horizon, model
order by horizon, model;

-- @akurasi_model
-- Rata-rata semua jendela uji pada horizon 7, 14, 30; kolom dipakai = model ramalan saat ini.
select e.horizon, e.model,
       count(*)                          as jendela_uji,
       round(avg(e.mae)::numeric)        as mae,
       round(avg(e.mape)::numeric, 2)    as mape_persen,
       round(avg(e.mase)::numeric, 3)    as mase,
       round(avg(e.bias)::numeric)       as bias,
       bool_or(f.model is not null)      as dipakai
from analytics.evaluasi_model e
left join (select distinct horizon, model from analytics.hasil_forecast) f
       on f.horizon = e.horizon and f.model = e.model
where e.horizon in (7, 14, 30)
group by e.horizon, e.model
order by e.horizon, mase;

-- @akurasi_komoditas
-- Rata-rata meleset (rupiah) per horizon untuk komoditas terpilih, rata-rata semua jendela uji.
select horizon, model, round(avg(mae)::numeric) as mae_rupiah
from analytics.evaluasi_komoditas
where komoditas = {{komoditas}}
group by horizon, model
order by horizon, model;

-- @ringkasan_ai
-- Ringkasan AI terbaru beserta status pemeriksaan angka.
select komoditas, tanggal, narasi, status, percobaan, model
from analytics.ai_ringkasan
where tanggal = (select max(tanggal) from analytics.ai_ringkasan)
order by komoditas;

-- @cakupan_interval
-- Cakupan empiris interval prediksi: kuantil dari 6 jendela lama, diuji di 6 jendela baru.
select komoditas, nominal as nominal_persen,
       round(cakupan::numeric, 1) as cakupan_persen,
       round(lebar_rata_pers::numeric, 1) as lebar_rata_persen,
       n_obs
from analytics.cakupan_interval
order by nominal, komoditas;

-- ================================================================
-- Dashboard publik "Pantau Harga Jatim" (diembed di web). Satu layar, bahasa awam.
-- Tren dan peta memakai ulang @tren_forecast dan @peta_harga.

-- @publik_harga
-- Harga rata-rata provinsi pada tanggal terakhir komoditas ini tersurvei.
select round(avg(harga)::numeric) as harga
from analytics.harga_clean_harian
where komoditas = {{komoditas}}
  and harga is not null
  and tanggal = (select max(tanggal) from analytics.harga_clean_harian
                 where komoditas = {{komoditas}} and harga is not null);

-- @publik_ubah7
-- Perubahan harga rata-rata provinsi dibanding 7 hari sebelumnya (%). Positif = naik.
with d as (
    select tanggal, avg(harga) as h
    from analytics.harga_clean_harian
    where komoditas = {{komoditas}} and harga is not null
    group by tanggal
)
, p as (
    select round(((select h from d order by tanggal desc limit 1)
                / nullif((select h from d where tanggal = (select max(tanggal) from d) - 7), 0) - 1)::numeric * 100, 1) as v
)
-- teks, bukan angka: arah perubahan ditulis dengan kata supaya tidak bergantung pada tanda +/-
select case when v > 0 then 'Naik ' when v < 0 then 'Turun ' else 'Tetap ' end
       || replace(abs(v)::text, '.', ',') || '%' as perubahan
from p;

-- @publik_tidak_biasa
-- Kab/kota berstatus waspada atau siaga (indikator anomali harga) pada tanggal terakhir.
select count(*) filter (where status in ('waspada', 'siaga')) as kabkota
from analytics.anomali_harga
where komoditas = {{komoditas}}
  and tanggal = (select max(tanggal) from analytics.anomali_harga);

-- @publik_ujung
-- 5 kab/kota termahal dan 5 termurah dibanding rata-rata provinsi (%), dua kolom supaya
-- arah selisih punya warna sendiri.
with s as (
    select distinct on (kabkota)
           replace(kabkota, 'Kabupaten ', 'Kab. ') as wilayah,
           round(((harga - harga_prov) / nullif(harga_prov, 0) * 100)::numeric, 1) as selisih
    from analytics.harga_clean_harian
    where komoditas = {{komoditas}} and harga is not null
    order by kabkota, tanggal desc
), u as (
    (select * from s order by selisih desc limit 5)
    union all
    (select * from s order by selisih asc limit 5)
)
select wilayah,
       case when selisih > 0 then selisih end as lebih_mahal,
       case when selisih <= 0 then selisih end as lebih_murah
from u
order by selisih desc;
