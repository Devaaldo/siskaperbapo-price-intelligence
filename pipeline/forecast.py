"""Forecast harga harian 1-30 hari ke depan untuk 5 komoditas x 38 kab/kota.

Pendekatan direct multi-horizon: satu model LightGBM per horizon h. Fitur diambil dari
hari origin (semua sudah diketahui saat itu), targetnya harga h hari setelah origin.
Dua baseline ikut dihitung supaya angkanya bisa dibandingkan: naive (harga origin) dan
seasonal naive (harga 7 hari sebelum origin).

Metrik: MAE, MAPE, MASE (dibagi rata-rata |y - y_t-7| di data latih, jadi MASE < 1
berarti lebih baik dari seasonal naive), dan bias (rata-rata error, tanda + = terlalu tinggi).
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor

from .db import query_df

log = logging.getLogger(__name__)

HORIZONS = tuple(range(1, 31))
TEST_HARI = 30
FEATURES = ["lag_1", "lag_7", "lag_30", "delta_1", "delta_7", "ma_7", "std_ret_30",
            "dow", "month", "komoditas", "kabkota_id"]
CATEGORICAL = ["komoditas", "kabkota_id"]
KEY = ["komoditas", "kabkota_id"]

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
    # Kategori dibekukan dari seluruh data supaya kode kategori konsisten di train dan predict.
    for col in CATEGORICAL:
        d[col] = d[col].astype(pd.CategoricalDtype(sorted(d[col].unique())))
    return d.sort_values(KEY + ["origin"]).reset_index(drop=True)


def with_target(df: pd.DataFrame, h: int) -> pd.DataFrame:
    """Fitur di hari origin, target harga h hari sesudahnya (digabung lewat tanggal, bukan shift)."""
    future = df[["origin", "komoditas", "kabkota_id", "harga"]].copy()
    future["target_tanggal"] = future["origin"]
    future["origin"] = future["target_tanggal"] - pd.Timedelta(days=h)
    future = future.rename(columns={"harga": "y"})
    return df.merge(
        future[["origin", "komoditas", "kabkota_id", "y", "target_tanggal"]],
        on=["origin", *KEY],
        how="inner",
    )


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


def forecast_from_frame(df: pd.DataFrame, test_hari: int = TEST_HARI) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Kembalikan (evaluasi, prediksi). Tidak menyentuh database."""
    df = prepare(df)
    if df.empty:
        raise ValueError("data kosong: tidak ada baris fokus di analytics.harga_clean_harian")

    akhir = df["origin"].max()
    uji_mulai = akhir - pd.Timedelta(days=test_hari - 1)
    asal = df[df["origin"] == akhir]

    evaluasi, kandidat, horizon_ok = [], {"lightgbm": [], "lightgbm_delta": []}, []
    for h in HORIZONS:
        d = with_target(df, h)
        train = d[d["target_tanggal"] < uji_mulai]
        test = d[d["target_tanggal"] >= uji_mulai]
        if train.empty or test.empty:
            log.warning("horizon %s dilewati: train %s baris, test %s baris", h, len(train), len(test))
            continue

        scale = (
            (train["y"] - train["lag_7"]).abs()
            .groupby([train["komoditas"], train["kabkota_id"]], observed=True)
            .mean()
            .rename("scale")
        )
        test = test.merge(scale.reset_index(), on=KEY, how="left")
        test = test[test["scale"].notna() & (test["scale"] > 0)]
        if test.empty:
            log.warning("horizon %s dilewati: skala MASE tidak tersedia", h)
            continue

        # Dua keluarga model: level harga langsung, dan selisih terhadap harga hari origin.
        # Varian selisih adalah penawar jebakan lag-1 (model tidak sekadar menyalin harga terakhir).
        model_level = build_model()
        model_level.fit(features(train), train["y"], categorical_feature=CATEGORICAL)

        ada_lag = train["lag_1"].notna()
        model_delta = build_model()
        model_delta.fit(features(train)[ada_lag], (train["y"] - train["lag_1"])[ada_lag],
                        categorical_feature=CATEGORICAL)

        y = test["y"].to_numpy(dtype=float)
        scale_arr = test["scale"].to_numpy(dtype=float)
        lag1_test = test["lag_1"].to_numpy(dtype=float)
        tebakan = {
            "lightgbm": model_level.predict(features(test)),
            "lightgbm_delta": model_delta.predict(features(test)) + lag1_test,
            "naive": lag1_test,
            "seasonal_naive": test["lag_7"].to_numpy(dtype=float),
            "ma7": test["ma_7"].to_numpy(dtype=float),
        }
        for name, yhat in tebakan.items():
            pakai = ~np.isnan(yhat)
            evaluasi.append({"cutoff": akhir, "model": name, "horizon": h,
                             **metrics(y[pakai], yhat[pakai], scale_arr[pakai])})

        asal_x = features(asal)
        lag1_asal = asal["lag_1"].to_numpy(dtype=float)
        level_asal = model_level.predict(asal_x)
        kandidat["lightgbm"].append(level_asal)
        kandidat["lightgbm_delta"].append(
            np.where(np.isnan(lag1_asal), level_asal, model_delta.predict(asal_x) + lag1_asal)
        )
        horizon_ok.append(h)
        log.info("horizon %2d selesai: train %s baris, test %s baris", h, len(train), len(test))

    if not horizon_ok:
        raise RuntimeError("tidak ada horizon yang bisa diprediksi; cek jumlah baris fokus")

    # Model yang dipakai untuk ramalan akhir: keluarga dengan MASE rata-rata terbaik pada
    # horizon 7/14/30. Pemilihan memakai jendela uji, jadi dilaporkan sebagai batasan.
    ev = pd.DataFrame(evaluasi)
    uji_h = ev[ev["horizon"].isin([7, 14, 30])]
    rata_mase = uji_h[uji_h["model"].isin(kandidat)].groupby("model")["mase"].mean()
    pemenang = str(rata_mase.idxmin())
    log.info("mase rata-rata (%s) -> model dipakai: %s",
             ", ".join(f"{k}={v:.3f}" for k, v in rata_mase.items()), pemenang)

    prediksi = []
    for h, yhat in zip(horizon_ok, kandidat[pemenang]):
        prediksi.append(pd.DataFrame({
            "origin": akhir,
            "tanggal_prediksi": akhir + pd.Timedelta(days=h),
            "horizon": h,
            "komoditas": asal["komoditas"].astype(str).to_numpy(),
            "kabkota_id": asal["kabkota_id"].astype(int).to_numpy(),
            "kabkota": asal["kabkota"].astype(str).to_numpy(),
            "yhat": yhat,
            "model": pemenang,
        }))
    prediksi = pd.concat(prediksi, ignore_index=True)
    if prediksi["yhat"].isna().any():
        log.warning("%s baris prediksi bernilai kosong", int(prediksi["yhat"].isna().sum()))
    return ev, prediksi


def write_results(conn, evaluasi: pd.DataFrame, prediksi: pd.DataFrame) -> None:
    with conn.cursor() as cur:
        cur.execute(DDL)
        cur.execute("truncate analytics.evaluasi_model, analytics.hasil_forecast")
        cur.executemany(
            """insert into analytics.evaluasi_model
               (cutoff, model, horizon, n_obs, mae, mape, mase, bias)
               values (%s,%s,%s,%s,%s,%s,%s,%s)""",
            [tuple(r) for r in evaluasi[["cutoff", "model", "horizon", "n_obs", "mae", "mape", "mase", "bias"]]
             .itertuples(index=False, name=None)],
        )
        cur.executemany(
            """insert into analytics.hasil_forecast
               (origin, tanggal_prediksi, horizon, komoditas, kabkota_id, kabkota, yhat, model)
               values (%s,%s,%s,%s,%s,%s,%s,%s)""",
            [tuple(r) for r in prediksi[["origin", "tanggal_prediksi", "horizon", "komoditas",
                                         "kabkota_id", "kabkota", "yhat", "model"]]
             .itertuples(index=False, name=None)],
        )
    conn.commit()


def run(conn) -> tuple[pd.DataFrame, pd.DataFrame]:
    df = load_clean(conn)
    evaluasi, prediksi = forecast_from_frame(df)
    write_results(conn, evaluasi, prediksi)
    log.info("tersimpan: %s baris evaluasi, %s baris prediksi", len(evaluasi), len(prediksi))
    return evaluasi, prediksi
