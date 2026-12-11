# Forecast harga harian 1-30 hari ke depan untuk 5 komoditas x 38 kab/kota.
#
# Direct multi-horizon: satu LightGBM per horizon h. Fitur diambil di hari origin t (semua
# sudah diketahui di t), targetnya harga di t+h.
#
# Baseline:
#   naive          harga terakhir yang diketahui di t
#   seasonal_naive harga di hari yang sama pada pekan terakhir yang sudah lewat, t+h-7*ceil(h/7)
#   ma7            rata-rata 7 hari sampai t
#
# MASE (Hyndman & Koehler 2006): MAE dibagi rata-rata |harga_t - harga_t-1| tiap deret di
# periode latih. Skalanya sama untuk semua horizon, jadi MASE wajar naik seiring h. Nilai di
# atas 1 tidak berarti kalah dari baseline; bandingkan antar model pada horizon yang sama.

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
FEATURES = ["harga", "lag_1", "lag_7", "lag_30", "delta_1", "delta_7", "ma_7", "std_ret_30",
            "dow", "month", "komoditas", "kabkota_id"]
CATEGORICAL = ["komoditas", "kabkota_id"]
KEY = ["komoditas", "kabkota_id"]
MODELS = ("lightgbm", "lightgbm_delta", "naive", "seasonal_naive", "ma7")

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
"""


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


def with_target(df: pd.DataFrame, h: int) -> pd.DataFrame:
    # target dan nilai seasonal naive digabung lewat tanggal, bukan shift, jadi aman dari baris bolong
    harga = df[["origin", *KEY, "harga"]]
    d = df.assign(target_tanggal=df["origin"] + pd.Timedelta(days=h)).merge(
        harga.rename(columns={"origin": "target_tanggal", "harga": "y"}), on=["target_tanggal", *KEY])
    d["tanggal_musiman"] = d["target_tanggal"] - pd.Timedelta(days=7 * math.ceil(h / 7))
    return d.merge(harga.rename(columns={"origin": "tanggal_musiman", "harga": "y_musiman"}),
                   on=["tanggal_musiman", *KEY], how="left")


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


def forecast_from_frame(df: pd.DataFrame, test_hari: int = TEST_HARI
                        ) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    # Kembalikan (evaluasi, prediksi, uji). uji = prediksi per baris di jendela uji, untuk uji
    # signifikansi di notebook. Tidak menyentuh database.
    df = prepare(df)
    if df.empty:
        raise ValueError("data kosong: tidak ada baris fokus di analytics.harga_clean_harian")

    akhir = df["origin"].max()
    uji_mulai = akhir - pd.Timedelta(days=test_hari - 1)
    asal = df[df["origin"] == akhir]

    # skala MASE: galat naive satu hari di periode latih, per deret
    latih = df[df["origin"] < uji_mulai]
    scale = (latih["delta_1"].abs().groupby([latih["komoditas"], latih["kabkota_id"]], observed=True)
             .mean().rename("scale").reset_index())

    evaluasi, uji, kandidat, horizon_ok = [], [], {"lightgbm": [], "lightgbm_delta": []}, []
    for h in HORIZONS:
        d = with_target(df, h).dropna(subset=["y", "jangkar"])
        train = d[d["target_tanggal"] < uji_mulai]
        test = d[d["target_tanggal"] >= uji_mulai].merge(scale, on=KEY, how="left")
        test = test[test["scale"] > 0]
        if train.empty or test.empty:
            log.warning("horizon %s dilewati: train %s baris, test %s baris", h, len(train), len(test))
            continue

        # Dua keluarga model: level harga, dan selisih terhadap harga terakhir. Varian selisih
        # mencegah model sekadar menyalin harga terakhir (jebakan lag-1).
        model_level = build_model()
        model_level.fit(features(train), train["y"], categorical_feature=CATEGORICAL)
        model_delta = build_model()
        model_delta.fit(features(train), train["y"] - train["jangkar"], categorical_feature=CATEGORICAL)

        jangkar = test["jangkar"].to_numpy(dtype=float)
        tebakan = {
            "lightgbm": model_level.predict(features(test)),
            "lightgbm_delta": model_delta.predict(features(test)) + jangkar,
            "naive": jangkar,
            "seasonal_naive": test["y_musiman"].to_numpy(dtype=float),
            "ma7": test["ma_7"].to_numpy(dtype=float),
        }
        # semua model dinilai di baris yang sama, supaya angkanya bisa dibandingkan
        pakai = np.all([np.isfinite(v) for v in tebakan.values()], axis=0)
        y = test["y"].to_numpy(dtype=float)[pakai]
        skala = test["scale"].to_numpy(dtype=float)[pakai]
        for name, yhat in tebakan.items():
            evaluasi.append({"cutoff": akhir, "model": name, "horizon": h, **metrics(y, yhat[pakai], skala)})
            uji.append(pd.DataFrame({
                "horizon": h, "model": name,
                "target_tanggal": test["target_tanggal"].to_numpy()[pakai],
                "komoditas": test["komoditas"].astype(str).to_numpy()[pakai],
                "kabkota_id": test["kabkota_id"].astype(int).to_numpy()[pakai],
                "jangkar": jangkar[pakai], "y": y, "yhat": yhat[pakai], "scale": skala,
            }))

        asal_x = features(asal)
        kandidat["lightgbm"].append(model_level.predict(asal_x))
        kandidat["lightgbm_delta"].append(model_delta.predict(asal_x) + asal["jangkar"].to_numpy(dtype=float))
        horizon_ok.append(h)
        log.info("horizon %2d selesai: train %s baris, test %s baris", h, len(train), int(pakai.sum()))

    if not horizon_ok:
        raise RuntimeError("tidak ada horizon yang bisa diprediksi; cek jumlah baris fokus")

    # Model untuk ramalan akhir: keluarga LightGBM dengan MASE rata-rata terbaik di h 7/14/30.
    # Dipilih dari jendela uji yang sama, jadi disebut sebagai batasan di laporan.
    ev = pd.DataFrame(evaluasi)
    uji_h = ev[ev["horizon"].isin([7, 14, 30])]
    rata_mase = uji_h[uji_h["model"].isin(kandidat)].groupby("model")["mase"].mean()
    pemenang = str(rata_mase.idxmin())
    log.info("mase rata-rata (%s) -> model dipakai: %s",
             ", ".join(f"{k}={v:.3f}" for k, v in rata_mase.items()), pemenang)

    prediksi = pd.concat([
        pd.DataFrame({
            "origin": akhir,
            "tanggal_prediksi": akhir + pd.Timedelta(days=h),
            "horizon": h,
            "komoditas": asal["komoditas"].astype(str).to_numpy(),
            "kabkota_id": asal["kabkota_id"].astype(int).to_numpy(),
            "kabkota": asal["kabkota"].astype(str).to_numpy(),
            "yhat": yhat,
            "model": pemenang,
        })
        for h, yhat in zip(horizon_ok, kandidat[pemenang])
    ], ignore_index=True)
    if prediksi["yhat"].isna().any():
        log.warning("%s baris prediksi bernilai kosong", int(prediksi["yhat"].isna().sum()))
    return ev, prediksi, pd.concat(uji, ignore_index=True)


def write_results(conn, evaluasi: pd.DataFrame, prediksi: pd.DataFrame) -> None:
    with conn.cursor() as cur:
        cur.execute(DDL)
        cur.execute("truncate analytics.evaluasi_model, analytics.hasil_forecast")
        cur.executemany(
            """insert into analytics.evaluasi_model
               (cutoff, model, horizon, n_obs, mae, mape, mase, bias)
               values (%s,%s,%s,%s,%s,%s,%s,%s)""",
            list(evaluasi[["cutoff", "model", "horizon", "n_obs", "mae", "mape", "mase", "bias"]]
                 .itertuples(index=False, name=None)),
        )
        cur.executemany(
            """insert into analytics.hasil_forecast
               (origin, tanggal_prediksi, horizon, komoditas, kabkota_id, kabkota, yhat, model)
               values (%s,%s,%s,%s,%s,%s,%s,%s)""",
            list(prediksi[["origin", "tanggal_prediksi", "horizon", "komoditas",
                           "kabkota_id", "kabkota", "yhat", "model"]]
                 .itertuples(index=False, name=None)),
        )
    conn.commit()


def run(conn) -> tuple[pd.DataFrame, pd.DataFrame]:
    evaluasi, prediksi, _ = forecast_from_frame(load_clean(conn))
    write_results(conn, evaluasi, prediksi)
    log.info("tersimpan: %s baris evaluasi, %s baris prediksi", len(evaluasi), len(prediksi))
    return evaluasi, prediksi
