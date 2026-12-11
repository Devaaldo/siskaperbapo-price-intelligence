-- 04_build_anomali.sql
-- Indikator anomali harga (IPA) per kab/kota x komoditas x tanggal, adaptasi dari
-- FAO GIEWS / SDG 2.c.1 (Indicator of Food Price Anomalies):
--   CGR   = (P_akhir / P_awal) ^ (1 / jumlah_bulan) - 1          (laju tumbuh majemuk per bulan)
--   XIFPA = (CGR - rata-rata CGR) / simpangan baku CGR          (distandarkan)
--   IPA   = 0,4 * kuartalan + 0,6 * tahunan
--   status: IPA < 0,5 normal; 0,5 <= IPA < 1 waspada; IPA >= 1 siaga.
--
-- Adaptasi (wajib disebut di laporan):
--   1. FAO memakai harga bulanan dan minimal 5 tahun data. Data di sini harian, mulai
--      2023-10-28 (+-3 tahun). P_t = rata-rata bergerak 30 hari, supaya satu hari bolong
--      atau lonjakan sehari tidak memicu peringatan. Kuartalan = P_t vs P_(t-91 hari),
--      tahunan = P_t vs P_(t-365 hari).
--   2. FAO menstandarkan per bulan kalender lintas tahun dengan bobot. Dengan +-2 tahun
--      riwayat CGR tahunan, simpangan baku per bulan kalender hanya dari 2 titik, jadi di
--      sini distandarkan terhadap riwayat deret yang sama (tanpa bobot), memakai jendela
--      yang membesar: status di tanggal t hanya memakai CGR sampai t. Tanpa itu status
--      historis ikut membaca data sesudahnya, dan tidak lagi jujur sebagai peringatan dini.
--      Konsekuensi: kenaikan musiman (Ramadhan, Nataru) ikut terbaca sebagai anomali.
--   3. Komponen baru dihitung setelah ada minimal 180 nilai CGR, jadi status pertama
--      muncul 2025-05-08 (CGR tahunan baru ada mulai +-2024-10).
--
-- Idempoten: TRUNCATE + INSERT, seperti 02_build_clean.sql.

create table if not exists analytics.anomali_harga (
    tanggal             date             not null,
    bp_id               integer          not null,
    komoditas           text             not null,
    kabkota_id          integer          not null,
    kode_kabupaten_kota text,
    kabkota             text,
    harga_ma30          double precision,
    cgr_kuartal         double precision,
    cgr_tahun           double precision,
    ipa_kuartal         double precision,
    ipa_tahun           double precision,
    ipa                 double precision,
    status              text,            -- normal | waspada | siaga
    fokus               boolean          not null,
    primary key (tanggal, bp_id, kabkota_id)
);

truncate analytics.anomali_harga;

insert into analytics.anomali_harga
with ma as (
    select tanggal, bp_id, komoditas, kabkota_id, kode_kabupaten_kota, kabkota, fokus,
           -- avg mengabaikan null (tidak disurvei); minimal 15 hari terisi dari 30
           case when count(harga) over w30 >= 15 then avg(harga) over w30 end as harga_ma30
    from analytics.harga_clean_harian
    window w30 as (partition by kabkota_id, bp_id order by tanggal rows between 29 preceding and current row)
),
cgr as (
    select ma.*,
           -- deret padat (lihat 02_build_clean.sql), jadi lag n baris = n hari kalender
           power(harga_ma30 / nullif(lag(harga_ma30, 91)  over w, 0), 1.0 / 3)  - 1 as cgr_kuartal,
           power(harga_ma30 / nullif(lag(harga_ma30, 365) over w, 0), 1.0 / 12) - 1 as cgr_tahun
    from ma
    window w as (partition by kabkota_id, bp_id order by tanggal)
),
z as (
    select cgr.*,
           case when count(cgr_kuartal) over s >= 180 then
               (cgr_kuartal - avg(cgr_kuartal) over s) / nullif(stddev_samp(cgr_kuartal) over s, 0)
           end as ipa_kuartal,
           case when count(cgr_tahun) over s >= 180 then
               (cgr_tahun - avg(cgr_tahun) over s) / nullif(stddev_samp(cgr_tahun) over s, 0)
           end as ipa_tahun
    from cgr
    -- jendela membesar: hanya riwayat sampai tanggal itu
    window s as (partition by kabkota_id, bp_id order by tanggal rows between unbounded preceding and current row)
)
select tanggal, bp_id, komoditas, kabkota_id, kode_kabupaten_kota, kabkota,
       harga_ma30, cgr_kuartal, cgr_tahun, ipa_kuartal, ipa_tahun,
       0.4 * ipa_kuartal + 0.6 * ipa_tahun as ipa,
       case
           when ipa_kuartal is null or ipa_tahun is null then null
           when 0.4 * ipa_kuartal + 0.6 * ipa_tahun >= 1   then 'siaga'
           when 0.4 * ipa_kuartal + 0.6 * ipa_tahun >= 0.5 then 'waspada'
           else 'normal'
       end as status,
       fokus
from z;

analyze analytics.anomali_harga;
