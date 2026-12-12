"""
Pembanding model statistik klasik (Holt-Winters dan SARIMA) terhadap model produksi.

Evaluasi memakai asal tetap (fixed origin) pada 12 jendela uji 30 hari yang tidak tumpang
tindih, mundur dari tanggal data terakhir. Semua model hanya membaca data sampai tanggal origin
masing-masing (tanpa look-ahead), termasuk saat menghitung skala MASE Hyndman-Koehler.
"""

from __future__ import annotations

import math
import warnings
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.tsa.holtwinters import ExponentialSmoothing
from statsmodels.tsa.statespace.sarimax import SARIMAX

from . import forecast


def _seri_harian(s: pd.Series) -> pd.Series:
    # Hanya forward-fill untuk menutup celah harian; bfill dilarang agar tidak membaca masa depan.
    seri = s.copy()
    seri.index = pd.to_datetime(seri.index)
    return seri.sort_index().asfreq("D").ffill().dropna().astype(float)


def _fallback_holt_nonseasonal(y: pd.Series, h: int) -> np.ndarray | None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            fit = ExponentialSmoothing(
                y,
                trend="add",
                damped_trend=True,
                seasonal=None,
                initialization_method="estimated",
            ).fit(optimized=True)
            fc = np.asarray(fit.forecast(h), dtype=float)
            if len(fc) == h and np.all(np.isfinite(fc)) and np.all(fc > 0):
                return fc
        except Exception:
            return None
    return None


def ramal_holt_winters(latih: pd.Series, h: int) -> np.ndarray:
    y = _seri_harian(latih)
    if y.empty:
        raise ValueError("deret latih kosong")
    last = float(y.iloc[-1])
    if len(y) < 14 or float(y.std()) <= 1e-9:
        return np.full(h, last, dtype=float)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            fit = ExponentialSmoothing(
                y,
                trend="add",
                damped_trend=True,
                seasonal="add",
                seasonal_periods=7,
                initialization_method="estimated",
            ).fit(optimized=True)
            fc = np.asarray(fit.forecast(h), dtype=float)
            if len(fc) == h and np.all(np.isfinite(fc)) and np.all(fc > 0):
                return fc
        except Exception:
            pass

    fallback = _fallback_holt_nonseasonal(y, h)
    if fallback is not None:
        return fallback
    return np.full(h, last, dtype=float)


def ramal_sarima(latih: pd.Series, h: int, maxiter: int = 50) -> np.ndarray:
    y = _seri_harian(latih)
    if y.empty:
        raise ValueError("deret latih kosong")
    last = float(y.iloc[-1])
    if len(y) < 30 or float(y.std()) <= 1e-9:
        return np.full(h, last, dtype=float)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            fit = SARIMAX(
                y,
                order=(1, 1, 1),
                seasonal_order=(0, 1, 1, 7),
                enforce_stationarity=False,
                enforce_invertibility=False,
            ).fit(disp=False, maxiter=maxiter)
            fc = np.asarray(fit.forecast(steps=h), dtype=float)
            if len(fc) == h and np.all(np.isfinite(fc)) and np.all(fc > 0):
                return fc
        except Exception:
            pass

    return ramal_holt_winters(y, h)


def dm_hln(loss_a: np.ndarray, loss_b: np.ndarray, h: int = 1) -> dict:
    """Uji Diebold-Mariano dengan koreksi Harvey-Leybourne-Newbold (1997)."""
    d = np.asarray(loss_a, dtype=float) - np.asarray(loss_b, dtype=float)
    n = len(d)
    koreksi = n + 1 - 2 * h + h * (h - 1) / n if n > 0 else 0.0
    if koreksi <= 0 or n < 3:
        return {
            "n_hari": int(n),
            "mean_diff": float(d.mean()) if n else float("nan"),
            "dm_hln": float("nan"),
            "p_value": float("nan"),
        }
    if np.allclose(d, 0.0):
        return {"n_hari": int(n), "mean_diff": 0.0, "dm_hln": 0.0, "p_value": 1.0}

    d_c = d - d.mean()
    var = float(d_c @ d_c / n)
    for k in range(1, h):
        var += 2.0 * (1.0 - k / h) * float(d_c[k:] @ d_c[:-k] / n)
    stat = float(d.mean() / np.sqrt(max(var, 1e-12) / n)) * float(np.sqrt(koreksi / n))
    return {
        "n_hari": int(n),
        "mean_diff": float(d.mean()),
        "dm_hln": stat,
        "p_value": float(2.0 * stats.t.sf(abs(stat), df=n - 1)),
    }


def siapkan_panel_provinsi(df: pd.DataFrame) -> pd.DataFrame:
    """Agregasi rata-rata harian provinsi per komoditas dengan lag kausal yang sama."""
    d = df.copy()
    d["tanggal"] = pd.to_datetime(d["tanggal"])
    valid = d[d["harga"].notna()]
    prov = (
        valid.groupby(["komoditas", "tanggal"], as_index=False)["harga"]
        .mean()
        .sort_values(["komoditas", "tanggal"])
    )
    tgl_all = pd.date_range(prov["tanggal"].min(), prov["tanggal"].max(), freq="D")

    bagian = []
    for kom, g in prov.groupby("komoditas", sort=True):
        s = g.set_index("tanggal")["harga"].reindex(tgl_all)
        lag_1 = s.shift(1)
        lag_7 = s.shift(7)
        lag_30 = s.shift(30)
        ret = pd.Series(np.where(lag_1 > 0, s / lag_1 - 1.0, np.nan), index=s.index)
        bagian.append(pd.DataFrame({
            "tanggal": tgl_all,
            "komoditas": kom,
            "kabkota_id": 0,
            "kabkota": "Jawa Timur",
            "harga": s.to_numpy(dtype=float),
            "lag_1": lag_1.to_numpy(dtype=float),
            "lag_7": lag_7.to_numpy(dtype=float),
            "lag_30": lag_30.to_numpy(dtype=float),
            "delta_1": (s - lag_1).to_numpy(dtype=float),
            "delta_7": (s - lag_7).to_numpy(dtype=float),
            "ma_7": s.rolling(7, min_periods=1).mean().to_numpy(dtype=float),
            "std_ret_30": ret.rolling(30, min_periods=1).std(ddof=0).to_numpy(dtype=float),
        }))
    return pd.concat(bagian, ignore_index=True)


def _potong_sampai_origin(s: pd.Series, origin: pd.Timestamp) -> pd.Series:
    sub = s[s.index <= origin].sort_index()
    valid = sub.dropna()
    if valid.empty:
        return valid
    return sub.reindex(pd.date_range(valid.index.min(), origin, freq="D")).ffill().dropna().astype(float)


def _worker_provinsi(tugas: tuple[str, pd.Timestamp, pd.Series, int]) -> tuple[str, pd.Timestamp, np.ndarray, np.ndarray]:
    kom, origin, seri, test_hari = tugas
    hw = ramal_holt_winters(seri, test_hari)
    sar = ramal_sarima(seri, test_hari)
    return kom, origin, hw, sar


def _worker_panel_hw(
    tugas: tuple[str, int, pd.Timestamp, pd.Series, int],
) -> tuple[str, int, pd.Timestamp, np.ndarray]:
    kom, kab_id, origin, seri, test_hari = tugas
    return kom, kab_id, origin, ramal_holt_winters(seri, test_hari)


def _origins_tetap(akhir: pd.Timestamp, jendela: int, test_hari: int) -> list[pd.Timestamp]:
    return [
        akhir - pd.Timedelta(days=k * test_hari + test_hari)
        for k in reversed(range(jendela))
    ]


def _ringkas_prediksi(pred: pd.DataFrame) -> pd.DataFrame:
    d = pred.copy()
    d["err"] = d["yhat"] - d["y"]
    d["ae"] = d["err"].abs()
    d["ase"] = d["ae"] / d["scale"]
    d["ape"] = np.where(d["y"] > 0, (d["ae"] / d["y"]) * 100.0, np.nan)

    semua = (
        d.groupby(["model", "horizon"], as_index=False)
        .agg(n_obs=("ae", "size"), mae=("ae", "mean"), mape=("ape", "mean"), mase=("ase", "mean"), bias=("err", "mean"))
        .assign(komoditas="Semua Fokus")
    )
    per_kom = (
        d.groupby(["komoditas", "model", "horizon"], as_index=False)
        .agg(n_obs=("ae", "size"), mae=("ae", "mean"), mape=("ape", "mean"), mase=("ase", "mean"), bias=("err", "mean"))
    )
    kolom = ["komoditas", "model", "horizon", "n_obs", "mae", "mape", "mase", "bias"]
    return pd.concat([semua[kolom], per_kom[kolom]], ignore_index=True)


def _uji_dm_vs_naive(pred: pd.DataFrame, penantang: tuple[str, ...], horizons_per_h: tuple[int, ...], test_hari: int) -> pd.DataFrame:
    d = pred.copy()
    d["ae"] = (d["yhat"] - d["y"]).abs()
    d["se"] = (d["yhat"] - d["y"]) ** 2

    baris_dm = []

    def jalankan(sub: pd.DataFrame, cakupan: str, label_h: str, group_col: str, h_dm: int) -> None:
        agg = sub.groupby(["model", group_col], as_index=False)[["ae", "se"]].mean()
        pivot = agg.pivot(index=group_col, columns="model")
        if ("ae", "naive") not in pivot.columns:
            return
        for model in penantang:
            if ("ae", model) not in pivot.columns:
                continue
            pair = pivot[[("ae", model), ("ae", "naive"), ("se", model), ("se", "naive")]].dropna().sort_index()
            for col_metrik, label_metrik in (("ae", "MAE"), ("se", "MSE")):
                res = dm_hln(pair[(col_metrik, model)].to_numpy(), pair[(col_metrik, "naive")].to_numpy(), h=h_dm)
                baris_dm.append({
                    "cakupan": cakupan,
                    "komparasi": f"{model} vs naive",
                    "horizon": label_h,
                    "metrik": label_metrik,
                    **res,
                })

    jalankan(d, "Semua Fokus", f"1..{test_hari} (gabungan)", "target_tanggal", test_hari)
    for kom, g in d.groupby("komoditas", sort=True):
        jalankan(g, str(kom), f"1..{test_hari} (gabungan)", "target_tanggal", test_hari)

    for h in horizons_per_h:
        sub_h = d[d["horizon"] == h]
        if not sub_h.empty:
            jalankan(sub_h, "Semua Fokus", f"h={h}", "origin", 1)

    return pd.DataFrame(baris_dm)


def evaluasi_provinsi(
    df: pd.DataFrame,
    jendela: int = forecast.JENDELA,
    test_hari: int = forecast.TEST_HARI,
    max_workers: int = 6,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Bandingkan 6 model pada level provinsi di 12 asal tetap (fixed origin) yang sama."""
    prov_raw = siapkan_panel_provinsi(df)
    prep = forecast.prepare(prov_raw)
    akhir = prep["origin"].max()
    origins = _origins_tetap(akhir, jendela=jendela, test_hari=test_hari)

    harga_idx = prep.set_index(["komoditas", "origin"])["harga"]
    seri_per_kom = {
        str(k): g.set_index("origin")["harga"]
        for k, g in prep.groupby("komoditas", observed=True, sort=False)
    }

    tugas = []
    for origin in origins:
        for kom, s in seri_per_kom.items():
            latih_s = _potong_sampai_origin(s, origin)
            if not latih_s.empty:
                tugas.append((kom, origin, latih_s, test_hari))

    if max_workers > 1:
        with ProcessPoolExecutor(max_workers=max_workers) as pool:
            hasil_stat = list(pool.map(_worker_provinsi, tugas))
    else:
        hasil_stat = [_worker_provinsi(t) for t in tugas]

    stat_map: dict[tuple[str, pd.Timestamp], tuple[np.ndarray, np.ndarray]] = {
        (kom, origin): (hw, sar) for kom, origin, hw, sar in hasil_stat
    }

    # Precompute tabel ber-target per horizon sekali, lalu slice target_tanggal <= origin_k di tiap jendela
    by_h = {
        h: forecast.with_target(prep, h).dropna(subset=["y", "jangkar"])
        for h in range(1, test_hari + 1)
    }

    lgb_preds: dict[tuple[pd.Timestamp, int], pd.Series] = {}
    for origin in origins:
        asal = prep[prep["origin"] == origin]
        for h in range(1, test_hari + 1):
            d_h = by_h[h]
            train = d_h[d_h["target_tanggal"] <= origin]
            if train.empty or asal.empty:
                continue
            model_delta = forecast.build_model()
            model_delta.fit(forecast.features(train), train["y"] - train["jangkar"], categorical_feature=forecast.CATEGORICAL)
            asal_h = pd.concat(
                [asal, forecast.kalender(pd.Series(origin + pd.Timedelta(days=h), index=asal.index))],
                axis=1,
            )
            yhat_delta = model_delta.predict(forecast.features(asal_h)) + asal["jangkar"].to_numpy(dtype=float)
            lgb_preds[(origin, h)] = pd.Series(yhat_delta, index=asal["komoditas"].astype(str).to_numpy())

    baris_pred = []
    for origin in origins:
        latih = prep[prep["origin"] <= origin]
        scale_map = {
            str(k): float(v)
            for k, v in latih.groupby("komoditas", observed=True)["delta_1"]
            .apply(lambda s: float(s.abs().mean()))
            .items()
        }
        asal = prep[prep["origin"] == origin].set_index(prep[prep["origin"] == origin]["komoditas"].astype(str))

        for kom, row_asal in asal.iterrows():
            skala = float(scale_map.get(kom, float("nan")))
            if not np.isfinite(skala) or skala <= 0:
                continue
            jangkar = float(row_asal["jangkar"])
            hw_arr, sar_arr = stat_map.get((kom, origin), (None, None))
            if hw_arr is None or sar_arr is None:
                continue

            for h in range(1, test_hari + 1):
                tgl_target = origin + pd.Timedelta(days=h)
                y_val = harga_idx.get((kom, tgl_target), float("nan"))
                tgl_mus = tgl_target - pd.Timedelta(days=7 * math.ceil(h / 7))
                s_naive = harga_idx.get((kom, tgl_mus), float("nan"))
                lgb_series = lgb_preds.get((origin, h))
                lgb_val = float(lgb_series.get(kom, float("nan"))) if lgb_series is not None else float("nan")

                kandidat = {
                    "naive": jangkar,
                    "seasonal_naive": float(s_naive) if pd.notna(s_naive) else float("nan"),
                    "holt_winters": float(hw_arr[h - 1]),
                    "sarima": float(sar_arr[h - 1]),
                    "lightgbm_delta": lgb_val,
                    "kombinasi": 0.5 * (jangkar + lgb_val),
                }
                if not (np.isfinite(y_val) and all(np.isfinite(v) for v in kandidat.values())):
                    continue
                for model_nama, yhat in kandidat.items():
                    baris_pred.append({
                        "origin": origin,
                        "target_tanggal": tgl_target,
                        "horizon": h,
                        "komoditas": str(kom),
                        "model": model_nama,
                        "y": float(y_val),
                        "yhat": float(yhat),
                        "scale": skala,
                    })

    pred = pd.DataFrame(baris_pred)
    if pred.empty:
        raise RuntimeError("tidak ada prediksi provinsi yang bisa dievaluasi")
    ringkasan = _ringkas_prediksi(pred)
    dm_df = _uji_dm_vs_naive(
        pred,
        penantang=("seasonal_naive", "holt_winters", "sarima", "lightgbm_delta", "kombinasi"),
        horizons_per_h=(1, 7, 14, 30),
        test_hari=test_hari,
    )
    return pred, ringkasan, dm_df


def evaluasi_panel_hw(
    df: pd.DataFrame,
    jendela: int = forecast.JENDELA,
    test_hari: int = forecast.TEST_HARI,
    key_horizons: tuple[int, ...] = (1, 7, 14, 30),
    max_workers: int = 6,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Evaluasi Holt-Winters vs naive/seasonal_naive (semua h) dan LightGBM (h kunci) di 190 deret."""
    prep = forecast.prepare(df)
    akhir = prep["origin"].max()
    origins = _origins_tetap(akhir, jendela=jendela, test_hari=test_hari)

    harga_idx = prep.set_index(["komoditas", "kabkota_id", "origin"])["harga"]
    seri_list = [
        (str(kom), int(kab_id), g.set_index("origin")["harga"])
        for (kom, kab_id), g in prep.groupby(["komoditas", "kabkota_id"], observed=True, sort=False)
    ]

    tugas = []
    for origin in origins:
        for kom, kab_id, s in seri_list:
            latih_s = _potong_sampai_origin(s, origin)
            if not latih_s.empty:
                tugas.append((kom, kab_id, origin, latih_s, test_hari))

    if max_workers > 1:
        with ProcessPoolExecutor(max_workers=max_workers) as pool:
            hasil_hw = list(pool.map(_worker_panel_hw, tugas))
    else:
        hasil_hw = [_worker_panel_hw(t) for t in tugas]

    hw_map: dict[tuple[str, int, pd.Timestamp], np.ndarray] = {
        (kom, kab_id, origin): arr for kom, kab_id, origin, arr in hasil_hw
    }

    lgb_preds: dict[tuple[pd.Timestamp, int], dict[tuple[str, int], float]] = {}
    for h in key_horizons:
        d_h = forecast.with_target(prep, h).dropna(subset=["y", "jangkar"])
        for origin in origins:
            asal = prep[prep["origin"] == origin]
            train = d_h[d_h["target_tanggal"] <= origin]
            if train.empty or asal.empty:
                continue
            model_delta = forecast.build_model()
            model_delta.fit(forecast.features(train), train["y"] - train["jangkar"], categorical_feature=forecast.CATEGORICAL)
            asal_h = pd.concat(
                [asal, forecast.kalender(pd.Series(origin + pd.Timedelta(days=h), index=asal.index))],
                axis=1,
            )
            pred_vals = model_delta.predict(forecast.features(asal_h)) + asal["jangkar"].to_numpy(dtype=float)
            keys = zip(asal["komoditas"].astype(str), asal["kabkota_id"].astype(int))
            lgb_preds[(origin, h)] = dict(zip(keys, map(float, pred_vals)))

    baris_pred = []
    for origin in origins:
        latih = prep[prep["origin"] <= origin]
        scale_map = {
            (str(k[0]), int(k[1])): float(v)
            for k, v in latih.groupby(["komoditas", "kabkota_id"], observed=True)["delta_1"]
            .apply(lambda s: float(s.abs().mean()))
            .items()
        }
        asal = prep[prep["origin"] == origin]
        for row_asal in asal.itertuples(index=False):
            kom = str(row_asal.komoditas)
            kab_id = int(row_asal.kabkota_id)
            skala = float(scale_map.get((kom, kab_id), float("nan")))
            if not np.isfinite(skala) or skala <= 0:
                continue
            jangkar = float(row_asal.jangkar)
            hw_arr = hw_map.get((kom, kab_id, origin))
            if hw_arr is None or not np.isfinite(jangkar):
                continue

            for h in range(1, test_hari + 1):
                tgl_target = origin + pd.Timedelta(days=h)
                y_val = harga_idx.get((kom, kab_id, tgl_target), float("nan"))
                tgl_mus = tgl_target - pd.Timedelta(days=7 * math.ceil(h / 7))
                s_naive = harga_idx.get((kom, kab_id, tgl_mus), float("nan"))
                hw_val = float(hw_arr[h - 1])
                if not (np.isfinite(y_val) and np.isfinite(s_naive) and np.isfinite(hw_val)):
                    continue

                kandidat = {
                    "naive": jangkar,
                    "seasonal_naive": float(s_naive),
                    "holt_winters": hw_val,
                }
                if h in key_horizons:
                    lgb_val = lgb_preds.get((origin, h), {}).get((kom, kab_id), float("nan"))
                    if np.isfinite(lgb_val):
                        kandidat["lightgbm_delta"] = lgb_val
                        kandidat["kombinasi"] = 0.5 * (jangkar + lgb_val)

                for model_nama, yhat in kandidat.items():
                    baris_pred.append({
                        "origin": origin,
                        "target_tanggal": tgl_target,
                        "horizon": h,
                        "komoditas": kom,
                        "kabkota_id": kab_id,
                        "model": model_nama,
                        "y": float(y_val),
                        "yhat": float(yhat),
                        "scale": skala,
                    })

    pred = pd.DataFrame(baris_pred)
    if pred.empty:
        raise RuntimeError("tidak ada prediksi panel yang bisa dievaluasi")
    ringkasan = _ringkas_prediksi(pred)
    dm_panel = _uji_dm_vs_naive(
        pred,
        penantang=("seasonal_naive", "holt_winters", "lightgbm_delta", "kombinasi"),
        horizons_per_h=key_horizons,
        test_hari=test_hari,
    )
    return ringkasan, dm_panel
