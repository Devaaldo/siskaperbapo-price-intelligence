# Uji unit pembanding statistik (Holt-Winters, SARIMA, DM-HLN, anti-kebocoran masa depan).

from __future__ import annotations

import numpy as np
import pandas as pd

from pipeline import stat_benchmark as sb


def _buat_frame_sintetik(n_hari: int = 180, shock_akhir: float = 0.0) -> pd.DataFrame:
    tgl = pd.date_range("2026-01-01", periods=n_hari, freq="D")
    baris = []
    for kom, base, amp in (("Cabe Rawit Merah", 42000.0, 1200.0), ("Bawang Merah", 31000.0, 800.0)):
        idx = np.arange(n_hari, dtype=float)
        harga = base + 12.0 * idx + amp * np.sin(2.0 * np.pi * idx / 7.0)
        if shock_akhir:
            # Ubah 7 hari terakhir (tepat sesudah origin terakhir) untuk menguji kebocoran masa depan.
            harga[-7:] += shock_akhir
        s = pd.Series(harga, index=tgl)
        for kab_id, nama, offset in ((1, "Kota Surabaya", 300.0), (2, "Kota Malang", -300.0)):
            hk = s + offset
            baris.append(pd.DataFrame({
                "tanggal": tgl,
                "komoditas": kom,
                "kabkota_id": kab_id,
                "kabkota": nama,
                "harga": hk.to_numpy(),
                "lag_1": hk.shift(1).to_numpy(),
                "lag_7": hk.shift(7).to_numpy(),
                "lag_30": hk.shift(30).to_numpy(),
                "delta_1": hk.diff(1).to_numpy(),
                "delta_7": hk.diff(7).to_numpy(),
                "ma_7": hk.rolling(7, min_periods=1).mean().to_numpy(),
                "std_ret_30": hk.pct_change().rolling(30, min_periods=1).std(ddof=0).to_numpy(),
            }))
    return pd.concat(baris, ignore_index=True)


def test_seri_harian_tidak_backfill_nan_awal():
    tgl = pd.date_range("2026-01-01", periods=10, freq="D")
    s = pd.Series([np.nan, np.nan, 100.0, np.nan, 105.0, 110.0], index=tgl[:6])
    out = sb._seri_harian(s)
    assert out.index.min() == tgl[2]
    assert out.loc[tgl[3]] == 100.0


def test_hw_dan_sarima_aman_untuk_deret_musiman_dan_datar():
    tgl = pd.date_range("2026-01-01", periods=90, freq="D")
    musiman = pd.Series(15000.0 + 400.0 * np.sin(np.arange(90) * 2.0 * np.pi / 7.0), index=tgl)
    datar = pd.Series(np.full(90, 15000.0), index=tgl)

    for fn in (sb.ramal_holt_winters, sb.ramal_sarima):
        fc_m = fn(musiman, 7)
        fc_d = fn(datar, 7)
        assert fc_m.shape == (7,)
        assert fc_d.shape == (7,)
        assert np.all(np.isfinite(fc_m)) and np.all(fc_m > 0)
        assert np.allclose(fc_d, 15000.0)


def test_dm_hln_identik_dan_berbeda_nyata():
    sama = sb.dm_hln(np.array([1.0, 2.0, 3.0, 4.0]), np.array([1.0, 2.0, 3.0, 4.0]), h=1)
    assert sama["dm_hln"] == 0.0
    assert sama["p_value"] == 1.0

    rng = np.random.default_rng(7)
    b = 10.0 + rng.normal(0.0, 0.5, size=36)
    a = 4.0 + rng.normal(0.0, 0.5, size=36)
    beda = sb.dm_hln(a, b, h=1)
    assert beda["dm_hln"] < 0
    assert beda["p_value"] < 0.001


def test_evaluasi_provinsi_bebas_kebocoran_masa_depan():
    df_asli = _buat_frame_sintetik(n_hari=180, shock_akhir=0.0)
    df_ubah = _buat_frame_sintetik(n_hari=180, shock_akhir=25000.0)

    pred_asli, ringkasan, dm_df = sb.evaluasi_provinsi(df_asli, jendela=2, test_hari=7, max_workers=1)
    pred_ubah, _, _ = sb.evaluasi_provinsi(df_ubah, jendela=2, test_hari=7, max_workers=1)

    assert set(pred_asli["model"]) == {
        "naive", "seasonal_naive", "holt_winters", "sarima", "lightgbm_delta", "kombinasi"
    }
    assert not ringkasan.empty
    assert not dm_df.empty

    # Mengubah y di jendela uji terakhir tidak boleh mengubah yhat sedikit pun pada origin tersebut.
    origin_akhir = pred_asli["origin"].max()
    p1 = pred_asli[pred_asli["origin"] == origin_akhir].sort_values(["komoditas", "model", "horizon"])
    p2 = pred_ubah[pred_ubah["origin"] == origin_akhir].sort_values(["komoditas", "model", "horizon"])
    assert np.allclose(p1["yhat"].to_numpy(), p2["yhat"].to_numpy())
