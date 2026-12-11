"""
Forecast harga harian 1-30 hari ke depan untuk 5 komoditas x 38 kab/kota.

Direct multi-horizon: satu LightGBM per horizon h. Fitur diambil di hari origin t (semua
sudah diketahui di t), targetnya harga di t+h.

Model yang dibandingkan:
  lightgbm        level harga
  lightgbm_delta  selisih terhadap harga terakhir (penawar jebakan lag-1)
  naive           harga terakhir yang diketahui di t
  seasonal_naive  harga di hari yang sama pada pekan terakhir yang sudah lewat, t+h-7*ceil(h/7)
  ma7             rata-rata 7 hari sampai t
  kombinasi       rata-rata naive dan lightgbm_delta, bobot sama (M4: kombinasi sederhana
                  menang karena menghindari ramalan buruk, bukan karena bobotnya optimal)

Evaluasi rolling-origin (Tashman 2000): 12 jendela uji 30 hari yang tidak tumpang tindih,
mundur dari tanggal data terakhir. Model untuk ramalan dipilih per komoditas x horizon dari
MASE rata-rata di semua jendela, termasuk naive.

MASE (Hyndman & Koehler 2006): MAE dibagi rata-rata |harga_t - harga_t-1| tiap deret di
periode latih. Skalanya sama untuk semua horizon, jadi MASE wajar naik seiring h; nilai di
atas 1 tidak berarti kalah dari baseline. Bandingkan antar model di horizon yang sama.
"""

from __future__ import annotations

import logging
import math

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor

from .db import query_df

log = logging.getLogger(__name__)

HORIZONS = tuple(range(1, 31))
TEST_HARI = 30
JENDELA = 12

"""
Hari besar sesuai SKB 3 Menteri (libur nasional hari pertama). 2026: SKB No. 1497/2/5 Tahun
2025; 2027: SKB No. 1205/3/2 Tahun 2026, masih bisa digeser Keputusan Menteri Agama hasil
sidang isbat. Ramadhan tidak dicatat terpisah: +-30 hari sebelum Idulfitri sudah tertangkap
oleh fitur hari_ke_lebaran.
"""
IDUL_FITRI = pd.to_datetime(["2023-04-22", "2024-04-10", "2025-03-31", "2026-03-21", "2027-03-10"])
IDUL_ADHA = pd.to_datetime(["2023-06-29", "2024-06-17", "2025-06-06", "2026-05-27", "2027-05-17"])
KALENDER = ["hari_ke_lebaran", "hari_sejak_lebaran", "hari_ke_iduladha", "hari_ke_natal", "hari_sejak_natal"]

FEATURES = ["harga", "lag_1", "lag_7", "lag_30", "delta_1", "delta_7", "ma_7", "std_ret_30",
            "dow", "month", "komoditas", "kabkota_id", *KALENDER]
CATEGORICAL = ["komoditas", "kabkota_id"]
KEY = ["komoditas", "kabkota_id"]
MODELS = ("lightgbm", "lightgbm_delta", "naive", "seasonal_naive", "ma7", "kombinasi")

DDL = """
create schema if not exists analytics;

create table if not exists analytics.evaluasi_model (
    cutoff   date    not null,
    model    text    not null,
    horizon  integer not null,
    n_obs    integer,
    mae      double precision,
    mape     double precision,
    mase     double precision,
    bias     double precision,
    primary key (cutoff, model, horizon)
);

create table if not exists analytics.evaluasi_komoditas (
    cutoff    date    not null,
    komoditas text    not null,
    model     text    not null,
    horizon   integer not null,
    n_obs     integer,
    mae       double precision,
    mase      double precision,
    bias      double precision,
    primary key (cutoff, komoditas, model, horizon)
);

-- galat rata-rata 190 deret per tanggal target; bahan uji Diebold-Mariano di notebook
create table if not exists analytics.galat_harian (
    cutoff         date    not null,
    model          text    not null,
    horizon        integer not null,
    target_tanggal date    not null,
    ae             double precision,
    se             double precision,
    primary key (cutoff, model, horizon, target_tanggal)
);

create table if not exists analytics.hasil_forecast (
    origin           date    not null,
    tanggal_prediksi date    not null,
    horizon          integer not null,
    komoditas        text    not null,
    kabkota_id       integer not null,
    kabkota          text,
    yhat             double precision,
    model            text    not null,
    primary key (tanggal_prediksi, komoditas, kabkota_id)
);
-- interval prediksi 80% (tabel lama dibuat sebelum kolom ini ada)
alter table analytics.hasil_forecast add column if not exists yhat_bawah double precision;
alter table analytics.hasil_forecast add column if not exists yhat_atas  double precision;

-- kuantil galat relatif (aktual / ramalan - 1) model terpilih, semua jendela uji
create table if not exists analytics.interval_galat (
    komoditas text    not null,
    horizon   integer not null,
    model     text    not null,
    n_obs     integer,
    q025      double precision,
    q10       double precision,
    q90       double precision,
    q975      double precision,
    primary key (komoditas, horizon)
);

-- cakupan empiris: kuantil dari 6 jendela lama, diuji di 6 jendela baru
create table if not exists analytics.cakupan_interval (
    komoditas       text             not null,
    nominal         integer          not null,
    cakupan         double precision,
    lebar_rata_pers double precision,
    n_obs           integer,
    primary key (komoditas, nominal)
);
"""

# (nominal %, kuantil bawah, kuantil atas)
INTERVAL = ((80, "q10", "q90"), (95, "q025", "q975"))
KUANTIL = {"q025": 0.025, "q10": 0.10, "q90": 0.90, "q975": 0.975}


def load_clean(conn) -> pd.DataFrame:
    return query_df(
        conn,
        """
        select tanggal, komoditas, kabkota_id, kabkota, harga,
               lag_1, lag_7, lag_30, delta_1, delta_7, ma_7, std_ret_30
        from analytics.harga_clean_harian
        where fokus
        order by komoditas, kabkota_id, tanggal
        """,
    )


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    d = df.rename(columns={"tanggal": "origin"}).copy()
    d["origin"] = pd.to_datetime(d["origin"])
    d["dow"] = d["origin"].dt.dayofweek
    d["month"] = d["origin"].dt.month
    # harga terakhir yang diketahui di t; jangkar untuk naive dan model selisih
    d["jangkar"] = d["harga"].fillna(d["lag_1"])
    # kategori dibekukan dari seluruh data supaya kodenya sama di train dan predict
    for col in CATEGORICAL:
        d[col] = d[col].astype(pd.CategoricalDtype(sorted(d[col].unique())))
    return d.sort_values(KEY + ["origin"]).reset_index(drop=True)


def kalender(target: pd.Series) -> pd.DataFrame:
    """
    Jarak tanggal target ke hari besar, dalam hari. Dipotong (60/30/14 hari) supaya pohon
    tidak menghafal hitungan hari yang hanya terjadi sekali; di luar jendela nilainya konstan.
    Ex-ante: tanggal hari besar sudah diketahui jauh sebelum origin.
    """
    t = pd.to_datetime(target).to_numpy(dtype="datetime64[D]")

    def ke(tgl: pd.DatetimeIndex, batas: int) -> np.ndarray:
        d = tgl.to_numpy(dtype="datetime64[D]")
        i = np.searchsorted(d, t, side="left")
        if (i >= len(d)).any():
            raise ValueError("tanggal hari besar belum lengkap untuk tanggal target ini")
        return np.minimum((d[i] - t).astype(int), batas)

    def sejak(tgl: pd.DatetimeIndex, batas: int) -> np.ndarray:
        d = tgl.to_numpy(dtype="datetime64[D]")
        i = np.searchsorted(d, t, side="right") - 1
        return np.where(i >= 0, np.minimum((t - d[np.clip(i, 0, None)]).astype(int), batas), batas)

    tahun = pd.DatetimeIndex(target).year
    natal = pd.to_datetime([f"{y}-12-25" for y in range(tahun.min() - 1, tahun.max() + 2)])
    return pd.DataFrame({
        "hari_ke_lebaran": ke(IDUL_FITRI, 60),
        "hari_sejak_lebaran": sejak(IDUL_FITRI, 30),
        "hari_ke_iduladha": ke(IDUL_ADHA, 30),
        "hari_ke_natal": ke(natal, 30),
        "hari_sejak_natal": sejak(natal, 14),
    }, index=target.index)


def _tanggal_musiman(target: pd.Series, h: int) -> pd.Series:
    return target - pd.Timedelta(days=7 * math.ceil(h / 7))


def with_target(df: pd.DataFrame, h: int) -> pd.DataFrame:
    # target dan nilai seasonal naive digabung lewat tanggal, bukan shift, jadi aman dari baris bolong
    harga = df[["origin", *KEY, "harga"]]
    d = df.assign(target_tanggal=df["origin"] + pd.Timedelta(days=h)).merge(
        harga.rename(columns={"origin": "target_tanggal", "harga": "y"}), on=["target_tanggal", *KEY])
    d["tanggal_musiman"] = _tanggal_musiman(d["target_tanggal"], h)
    d = d.merge(harga.rename(columns={"origin": "tanggal_musiman", "harga": "y_musiman"}),
                on=["tanggal_musiman", *KEY], how="left")
    return pd.concat([d, kalender(d["target_tanggal"])], axis=1)


def features(df: pd.DataFrame) -> pd.DataFrame:
    return df[FEATURES]


def metrics(y: np.ndarray, yhat: np.ndarray, scale: np.ndarray) -> dict:
    err = yhat - y
    valid = y > 0
    return {
        "n_obs": int(len(y)),
        "mae": float(np.mean(np.abs(err))),
        "mape": float(np.mean(np.abs(err[valid] / y[valid])) * 100) if valid.any() else float("nan"),
        "mase": float(np.mean(np.abs(err) / scale)),
        "bias": float(np.mean(err)),
    }


def build_model() -> LGBMRegressor:
    return LGBMRegressor(
        n_estimators=300,
        learning_rate=0.05,
        num_leaves=31,
        min_child_samples=20,
        subsample=0.9,
        subsample_freq=1,
        random_state=0,
        verbose=-1,
    )


def _semua_tebakan(level: np.ndarray, delta: np.ndarray, jangkar: np.ndarray,
                   musiman: np.ndarray, ma7: np.ndarray) -> dict[str, np.ndarray]:
    lgb_delta = delta + jangkar
    return {
        "lightgbm": level,
        "lightgbm_delta": lgb_delta,
        "naive": jangkar,
        "seasonal_naive": musiman,
        "ma7": ma7,
        "kombinasi": (jangkar + lgb_delta) / 2,
    }


def forecast_from_frame(df: pd.DataFrame, test_hari: int = TEST_HARI
                        ) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Satu jendela uji: test_hari terakhir dari df. Tidak menyentuh database.

    Kembalikan (evaluasi, ramalan, uji):
      evaluasi  metrik per model x horizon
      ramalan   ramalan semua model dari tanggal terakhir df, per deret x horizon
      uji       prediksi per baris di jendela uji (untuk metrik per komoditas dan uji DM)
    """
    df = prepare(df)
    if df.empty:
        raise ValueError("data kosong: tidak ada baris fokus di analytics.harga_clean_harian")

    akhir = df["origin"].max()
    uji_mulai = akhir - pd.Timedelta(days=test_hari - 1)
    asal = df[df["origin"] == akhir]
    harga_per_tanggal = df.set_index(["origin", *KEY])["harga"]

    # skala MASE: galat naive satu hari di periode latih, per deret
    latih = df[df["origin"] < uji_mulai]
    scale = (latih["delta_1"].abs().groupby([latih["komoditas"], latih["kabkota_id"]], observed=True)
             .mean().rename("scale").reset_index())

    evaluasi, uji, ramalan = [], [], []
    for h in HORIZONS:
        d = with_target(df, h).dropna(subset=["y", "jangkar"])
        train = d[d["target_tanggal"] < uji_mulai]
        test = d[d["target_tanggal"] >= uji_mulai].merge(scale, on=KEY, how="left")
        test = test[test["scale"] > 0]
        if train.empty or test.empty:
            log.warning("horizon %s dilewati: train %s baris, test %s baris", h, len(train), len(test))
            continue

        model_level = build_model()
        model_level.fit(features(train), train["y"], categorical_feature=CATEGORICAL)
        model_delta = build_model()
        model_delta.fit(features(train), train["y"] - train["jangkar"], categorical_feature=CATEGORICAL)

        tebakan = _semua_tebakan(
            model_level.predict(features(test)), model_delta.predict(features(test)),
            test["jangkar"].to_numpy(dtype=float), test["y_musiman"].to_numpy(dtype=float),
            test["ma_7"].to_numpy(dtype=float))
        # semua model dinilai di baris yang sama, supaya angkanya bisa dibandingkan
        pakai = np.all([np.isfinite(v) for v in tebakan.values()], axis=0)
        y = test["y"].to_numpy(dtype=float)[pakai]
        skala = test["scale"].to_numpy(dtype=float)[pakai]
        for name, yhat in tebakan.items():
            evaluasi.append({"cutoff": akhir, "model": name, "horizon": h, **metrics(y, yhat[pakai], skala)})
            uji.append(pd.DataFrame({
                "cutoff": akhir, "horizon": h, "model": name,
                "target_tanggal": test["target_tanggal"].to_numpy()[pakai],
                "komoditas": test["komoditas"].astype(str).to_numpy()[pakai],
                "kabkota_id": test["kabkota_id"].astype(int).to_numpy()[pakai],
                "jangkar": test["jangkar"].to_numpy(dtype=float)[pakai],
                "y": y, "yhat": yhat[pakai], "scale": skala,
            }))

        # ramalan ke depan dari origin terakhir, untuk semua model
        tgl_musiman = akhir + pd.Timedelta(days=h - 7 * math.ceil(h / 7))
        idx_musiman = pd.MultiIndex.from_arrays([np.full(len(asal), tgl_musiman),
                                                 asal["komoditas"], asal["kabkota_id"]])
        asal_h = pd.concat([asal, kalender(pd.Series(akhir + pd.Timedelta(days=h), index=asal.index))], axis=1)
        semua = _semua_tebakan(
            model_level.predict(features(asal_h)), model_delta.predict(features(asal_h)),
            asal["jangkar"].to_numpy(dtype=float),
            harga_per_tanggal.reindex(idx_musiman).to_numpy(dtype=float),
            asal["ma_7"].to_numpy(dtype=float))
        for name, yhat in semua.items():
            ramalan.append(pd.DataFrame({
                "origin": akhir, "tanggal_prediksi": akhir + pd.Timedelta(days=h), "horizon": h,
                "komoditas": asal["komoditas"].astype(str).to_numpy(),
                "kabkota_id": asal["kabkota_id"].astype(int).to_numpy(),
                "kabkota": asal["kabkota"].astype(str).to_numpy(),
                "yhat": yhat, "model": name,
            }))
        log.info("cutoff %s horizon %2d: train %s baris, uji %s baris",
                 f"{akhir:%Y-%m-%d}", h, len(train), int(pakai.sum()))

    if not evaluasi:
        raise RuntimeError("tidak ada horizon yang bisa dievaluasi; cek jumlah baris fokus")
    return pd.DataFrame(evaluasi), pd.concat(ramalan, ignore_index=True), pd.concat(uji, ignore_index=True)


def evaluasi_rolling(df: pd.DataFrame, jendela: int = JENDELA, test_hari: int = TEST_HARI
                     ) -> tuple[pd.DataFrame, pd.DataFrame]:
    # Jendela ke-k memakai data sampai (akhir - k*test_hari); jendela uji tidak tumpang tindih.
    tanggal = pd.to_datetime(df["tanggal"])
    akhir = tanggal.max()
    evaluasi, uji = [], []
    for k in range(jendela):
        cutoff = akhir - pd.Timedelta(days=k * test_hari)
        ev, _, u = forecast_from_frame(df[tanggal <= cutoff], test_hari)
        evaluasi.append(ev)
        uji.append(u)
        log.info("jendela %s/%s (cutoff %s) selesai", k + 1, jendela, f"{cutoff:%Y-%m-%d}")
    return pd.concat(evaluasi, ignore_index=True), pd.concat(uji, ignore_index=True)


def pilih_model(evaluasi_komoditas: pd.DataFrame) -> pd.DataFrame:
    """
    Model dengan MASE rata-rata terkecil di semua jendela, per komoditas x horizon.

    Per komoditas karena perilakunya berbeda: harga yang diatur (beras, minyak goreng) paling
    baik ditebak dengan harga terakhir, sedangkan cabe, bawang, dan telur mendapat manfaat dari
    model di horizon panjang. Kalau seri, naive menang (seasonal_naive identik dengan naive di
    h kelipatan 7). Pemilihan memakai jendela yang sama dengan pelaporan akurasi, jadi akurasi
    model terpilih sedikit optimistis.
    """
    rata = (evaluasi_komoditas.groupby(["komoditas", "horizon", "model"])["mase"].mean()
            .round(9).reset_index())
    rata["bukan_naive"] = rata["model"] != "naive"
    rata = rata.sort_values(["komoditas", "horizon", "mase", "bukan_naive"])
    return rata.drop_duplicates(["komoditas", "horizon"])[["komoditas", "horizon", "model"]].reset_index(drop=True)


def ringkas_uji(uji: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    galat = uji.assign(ae=(uji["yhat"] - uji["y"]).abs(), se=(uji["yhat"] - uji["y"]) ** 2,
                       err=uji["yhat"] - uji["y"])
    galat["ase"] = galat["ae"] / galat["scale"]
    per_komoditas = (galat.groupby(["cutoff", "komoditas", "model", "horizon"])
                     .agg(n_obs=("ae", "size"), mae=("ae", "mean"), mase=("ase", "mean"), bias=("err", "mean"))
                     .reset_index())
    harian = (galat.groupby(["cutoff", "model", "horizon", "target_tanggal"])[["ae", "se"]]
              .mean().reset_index())
    return per_komoditas, harian


def _kuantil_galat(galat: pd.DataFrame) -> pd.DataFrame:
    return (galat.groupby(["komoditas", "horizon", "model"])["rel"]
            .agg(n_obs="size", **{k: (lambda s, q=q: s.quantile(q)) for k, q in KUANTIL.items()})
            .reset_index())


def interval_galat(uji: pd.DataFrame, pilihan: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Interval prediksi empiris dari galat relatif model terpilih di jendela uji.

    Galat relatif (aktual / ramalan - 1) dipakai supaya satu kuantil berlaku untuk kab/kota
    dengan tingkat harga berbeda. Cakupan diuji jujur: kuantil dihitung dari separuh jendela
    yang lebih lama, lalu diukur di separuh yang lebih baru yang tidak ikut kalibrasi. Kuantil
    yang disimpan untuk ramalan memakai semua jendela.

    Kembalikan (kuantil, cakupan).
    """
    g = uji.merge(pilihan, on=["komoditas", "horizon", "model"])
    g = g[g["yhat"] > 0].assign(rel=lambda d: d["y"] / d["yhat"] - 1)

    cutoff = np.sort(g["cutoff"].unique())
    batas = cutoff[len(cutoff) // 2]
    q_lama = _kuantil_galat(g[g["cutoff"] < batas])
    baru = g[g["cutoff"] >= batas].merge(q_lama.drop(columns="n_obs"), on=["komoditas", "horizon", "model"])
    cakupan = []
    for nominal, bawah, atas in INTERVAL:
        lo, hi = baru["yhat"] * (1 + baru[bawah]), baru["yhat"] * (1 + baru[atas])
        masuk = (baru["y"] >= lo) & (baru["y"] <= hi)
        lebar = (hi - lo) / baru["yhat"] * 100
        for komoditas, idx in baru.groupby("komoditas").groups.items():
            cakupan.append({"komoditas": komoditas, "nominal": nominal,
                            "cakupan": float(masuk[idx].mean() * 100),
                            "lebar_rata_pers": float(lebar[idx].mean()), "n_obs": int(len(idx))})
    return _kuantil_galat(g), pd.DataFrame(cakupan)


def _tulis(cur, tabel: str, df: pd.DataFrame) -> None:
    kolom = list(df.columns)
    cur.execute(f"truncate analytics.{tabel}")
    cur.executemany(
        f"insert into analytics.{tabel} ({', '.join(kolom)}) values ({', '.join(['%s'] * len(kolom))})",
        list(df.itertuples(index=False, name=None)),
    )


def run_evaluasi(conn) -> pd.DataFrame:
    evaluasi, uji = evaluasi_rolling(load_clean(conn))
    per_komoditas, harian = ringkas_uji(uji)
    kuantil, cakupan = interval_galat(uji, pilih_model(per_komoditas))
    with conn.cursor() as cur:
        cur.execute(DDL)
        _tulis(cur, "evaluasi_model", evaluasi[["cutoff", "model", "horizon", "n_obs", "mae", "mape", "mase", "bias"]])
        _tulis(cur, "evaluasi_komoditas", per_komoditas)
        _tulis(cur, "galat_harian", harian)
        _tulis(cur, "interval_galat", kuantil[["komoditas", "horizon", "model", "n_obs", *KUANTIL]])
        _tulis(cur, "cakupan_interval", cakupan)
    conn.commit()
    log.info("cakupan interval di jendela baru: %s",
             cakupan.groupby("nominal")["cakupan"].mean().round(1).to_dict())
    log.info("evaluasi tersimpan: %s baris model, %s baris komoditas, %s baris harian",
             len(evaluasi), len(per_komoditas), len(harian))
    return evaluasi


def run(conn) -> pd.DataFrame:
    # Ramalan dari origin terakhir; model per komoditas x horizon dari analytics.evaluasi_komoditas.
    evaluasi = query_df(conn, "select komoditas, model, horizon, mase from analytics.evaluasi_komoditas")
    if evaluasi.empty:
        raise RuntimeError("analytics.evaluasi_komoditas kosong; jalankan step evaluate dulu")
    pilihan = pilih_model(evaluasi)
    _, ramalan, _ = forecast_from_frame(load_clean(conn))
    prediksi = ramalan.merge(pilihan, on=["komoditas", "horizon", "model"])
    kuantil = query_df(conn, "select komoditas, horizon, model, q10, q90 from analytics.interval_galat")
    prediksi = prediksi.merge(kuantil, on=["komoditas", "horizon", "model"], how="left")
    if prediksi["q10"].isna().any():
        log.warning("interval belum ada untuk %s baris; jalankan step evaluate", int(prediksi["q10"].isna().sum()))
    prediksi["yhat_bawah"] = prediksi["yhat"] * (1 + prediksi["q10"])
    prediksi["yhat_atas"] = prediksi["yhat"] * (1 + prediksi["q90"])
    if prediksi["yhat"].isna().any():
        log.warning("%s baris prediksi bernilai kosong", int(prediksi["yhat"].isna().sum()))
    with conn.cursor() as cur:
        cur.execute(DDL)
        _tulis(cur, "hasil_forecast", prediksi[["origin", "tanggal_prediksi", "horizon", "komoditas",
                                                "kabkota_id", "kabkota", "yhat", "model",
                                                "yhat_bawah", "yhat_atas"]])
    conn.commit()
    log.info("pemakaian model (komoditas x horizon): %s", pilihan["model"].value_counts().to_dict())
    return prediksi
