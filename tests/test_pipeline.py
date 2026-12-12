# Uji unit tanpa database: forecast sintetis dan pemeriksa angka narasi.

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pipeline import narrate
from pipeline.forecast import MODELS, evaluasi_rolling, forecast_from_frame, pilih_model, prepare, ringkas_uji, with_target


def panel_sintetis(hari: int = 150, n_komoditas: int = 2, n_kabkota: int = 3) -> pd.DataFrame:
    tanggal = pd.date_range("2026-01-01", periods=hari, freq="D")
    baris = []
    for k in range(n_komoditas):
        for kab in range(100, 100 + n_kabkota):
            dasar = 10000 + 2000 * k + 130 * (kab - 100)
            for i, t in enumerate(tanggal):
                harga = dasar * (1 + 0.10 * np.sin(2 * np.pi * i / 30) + 0.02 * np.sin(2 * np.pi * i / 7))
                baris.append((t.date(), f"kom{k}", kab, f"Kab {kab}", round(harga, 2)))

    df = pd.DataFrame(baris, columns=["tanggal", "komoditas", "kabkota_id", "kabkota", "harga"])
    df = df.sort_values(["komoditas", "kabkota_id", "tanggal"]).reset_index(drop=True)
    df["harga_prov"] = df.groupby(["komoditas", "tanggal"], observed=True)["harga"].transform("mean")
    df["selisih_prov"] = df["harga"] - df["harga_prov"]
    grup = df.groupby(["komoditas", "kabkota_id"], observed=True)["harga"]
    df["lag_1"] = grup.shift(1)
    df["lag_7"] = grup.shift(7)
    df["lag_30"] = grup.shift(30)
    df["delta_1"] = df["harga"] - df["lag_1"]
    df["delta_7"] = df["harga"] - df["lag_7"]
    df["ma_7"] = grup.transform(lambda s: s.rolling(7, min_periods=1).mean())
    df["ret"] = df["harga"] / df["lag_1"] - 1
    df["std_ret_30"] = df.groupby(["komoditas", "kabkota_id"], observed=True)["ret"].transform(
        lambda s: s.rolling(30, min_periods=5).std()
    )
    return df.drop(columns=["ret"])


def test_prepare_menambah_kalender_dan_kategori():
    df = prepare(panel_sintetis(hari=40))
    assert df["dow"].between(0, 6).all()
    assert df["month"].between(1, 12).all()
    assert str(df["komoditas"].dtype) == "category"


def test_forecast_menghasilkan_30_horizon_tanpa_kebocoran():
    df = panel_sintetis()
    evaluasi, prediksi, uji = forecast_from_frame(df)

    origin = pd.to_datetime(df["tanggal"]).max()
    assert set(prediksi["horizon"]) == set(range(1, 31))
    assert len(prediksi) == 30 * len(MODELS) * df.groupby(["komoditas", "kabkota_id"]).ngroups
    assert (pd.to_datetime(prediksi["origin"]) == origin).all()
    selisih = (pd.to_datetime(prediksi["tanggal_prediksi"]) - origin).dt.days
    assert (selisih == prediksi["horizon"]).all()
    assert np.isfinite(prediksi["yhat"]).all()

    assert set(evaluasi["model"]) == set(MODELS) == set(prediksi["model"])
    assert np.isfinite(evaluasi["mase"]).all()
    # Uji hanya memakai baris dengan target di 30 hari terakhir, jadi n_obs <= 30 x deret.
    assert evaluasi["n_obs"].max() <= 30 * df.groupby(["komoditas", "kabkota_id"]).ngroups
    # semua model dinilai di baris yang sama
    assert evaluasi.groupby("horizon")["n_obs"].nunique().eq(1).all()
    assert len(uji) == evaluasi["n_obs"].sum()


def test_baseline_naive_dan_seasonal_naive_tanpa_kebocoran():
    d = prepare(panel_sintetis(hari=60, n_komoditas=1, n_kabkota=1))
    harga = d.set_index("origin")["harga"]
    for h in (1, 3, 7, 8, 30):
        t = with_target(d, h).dropna(subset=["y_musiman"]).iloc[-1]
        assert t["target_tanggal"] - t["origin"] == pd.Timedelta(days=h)
        # naive = harga di hari origin itu sendiri, bukan sehari sebelumnya
        assert t["jangkar"] == harga[t["origin"]]
        # seasonal naive = hari yang sama di pekan terakhir yang sudah diketahui di origin
        tgl = t["target_tanggal"] - pd.Timedelta(days=7 * -(-h // 7))
        assert tgl <= t["origin"] and tgl.dayofweek == t["target_tanggal"].dayofweek
        assert t["y_musiman"] == harga[tgl]


def test_metric_mase_dan_bias():
    from pipeline.forecast import metrics

    hasil = metrics(
        y=np.array([100.0, 200.0]),
        yhat=np.array([110.0, 190.0]),
        scale=np.array([10.0, 10.0]),
    )
    assert hasil["n_obs"] == 2
    assert hasil["mae"] == pytest.approx(10.0)
    assert hasil["mase"] == pytest.approx(1.0)
    assert hasil["bias"] == pytest.approx(0.0)
    # MAPE rata-rata: |10/100| dan |10/200| -> 7,5%
    assert hasil["mape"] == pytest.approx(7.5)


def test_parse_number_format_indonesia():
    assert 42500.0 in narrate.parse_number("42.500")
    assert 3.2 in narrate.parse_number("3,2")
    assert narrate.parse_number("1.101") == {1101.0, 1.101}


def test_check_numbers_menolak_angka_karangan():
    allowed = narrate.flatten_numbers({"harga": 42500, "perubahan_7_hari_persen": 3.2, "horizon_hari": [7, 14, 30]})
    assert narrate.check_numbers("Harga 42.500 rupiah, naik 3,2 persen dalam 7 hari.", allowed) == []
    assert narrate.check_numbers("Harga 42.500 rupiah, naik 12 persen dalam 7 hari.", allowed) == ["12"]


def test_strip_think():
    assert narrate.strip_think("<think>draf</think>Hasil akhir.") == "Hasil akhir."


def test_template_deterministik_dan_memakai_angka_payload():
    payload = {
        "komoditas": "Cabe Rawit Merah / kg",
        "satuan": "kg",
        "tanggal_data": "2026-11-01",
        "harga_rata_provinsi": 42500,
        "perubahan_7_hari_persen": 3.2,
        "perubahan_30_hari_persen": -1.4,
        "kabkota_termahal": {"nama": "Kota X", "harga": 51000},
        "kabkota_termurah": {"nama": "Kab Y", "harga": 33000},
        "jumlah_kabkota_disurvei": 38,
        "horizon_hari": [7, 30],
        "perkiraan_harga": [{"horizon_hari": 7, "harga": 43100}, {"horizon_hari": 30, "harga": 44200}],
        "akurasi_uji": {"model": "naive", "horizon_uji_hari": 7, "rata_rata_meleset_rupiah": 1812,
                        "jumlah_periode_uji": 12},
    }
    teks = narrate.template(payload)
    assert teks == narrate.template(payload)
    for angka in ("42.500", "3,2", "43.100", "44.200", "1.812", "12 periode"):
        assert angka in teks
    assert narrate.check_numbers(teks, narrate.flatten_numbers(payload)) == []


def test_rolling_origin_jendela_tidak_tumpang_tindih_dan_pilih_model():
    df = panel_sintetis(hari=200, n_komoditas=1, n_kabkota=2)
    evaluasi, uji = evaluasi_rolling(df, jendela=3, test_hari=30)
    cutoff = sorted(pd.to_datetime(evaluasi["cutoff"].unique()))
    assert [b - a for a, b in zip(cutoff, cutoff[1:])] == [pd.Timedelta(days=30)] * 2
    # tiap jendela hanya menilai target di 30 hari terakhirnya sendiri
    for c, g in uji.groupby("cutoff"):
        assert g["target_tanggal"].min() > c - pd.Timedelta(days=30) and g["target_tanggal"].max() <= c

    per_komoditas, harian = ringkas_uji(uji)
    assert per_komoditas["n_obs"].sum() == len(uji)

    pilihan = pilih_model(per_komoditas)
    assert len(pilihan) == per_komoditas[["komoditas", "horizon"]].drop_duplicates().shape[0]
    rata = per_komoditas.groupby(["komoditas", "horizon", "model"])["mase"].mean()
    for k, h, m in pilihan.itertuples(index=False):
        assert rata[(k, h, m)] <= rata[(k, h)].min() + 1e-9
    # seri dengan naive -> naive; seasonal_naive identik dengan naive di h=7
    assert (pilihan.loc[pilihan["horizon"] == 7, "model"] != "seasonal_naive").all()
    assert harian.groupby(["cutoff", "model", "horizon"]).size().max() <= 30


def test_fitur_kalender_hari_besar():
    from pipeline.forecast import kalender

    k = kalender(pd.Series(pd.to_datetime(["2026-03-11", "2026-03-21", "2026-04-05", "2026-12-26", "2026-07-01"])))
    assert k["hari_ke_lebaran"].tolist() == [10, 0, 60, 60, 60]        # Idulfitri 2026-03-21, dipotong 60
    assert k["hari_sejak_lebaran"].tolist() == [30, 0, 15, 30, 30]
    assert k["hari_ke_natal"].tolist() == [30, 30, 30, 30, 30]
    assert k["hari_sejak_natal"].tolist() == [14, 14, 14, 1, 14]
    assert k.loc[4, "hari_ke_iduladha"] == 30 and kalender(pd.Series(pd.to_datetime(["2026-05-20"])))["hari_ke_iduladha"][0] == 7


def test_interval_galat_kuantil_urut_dan_cakupan_di_jendela_baru():
    from pipeline.forecast import interval_galat

    rng = np.random.default_rng(0)
    baris = []
    for c in pd.date_range("2026-01-31", periods=4, freq="30D"):
        for h in (1, 7):
            for i in range(400):
                yhat = 10000.0
                baris.append({"cutoff": c, "komoditas": "kom0", "horizon": h, "model": "naive",
                              "yhat": yhat, "y": yhat * (1 + rng.normal(0, 0.01 * h))})
    uji = pd.DataFrame(baris)
    pilihan = pd.DataFrame({"komoditas": ["kom0", "kom0"], "horizon": [1, 7], "model": ["naive", "naive"]})
    kuantil, cakupan = interval_galat(uji, pilihan)
    assert (kuantil["q025"] < kuantil["q10"]).all() and (kuantil["q10"] < kuantil["q90"]).all()
    assert (kuantil["q90"] < kuantil["q975"]).all()
    # galat menyebar lebih lebar di h=7, interval juga harus lebih lebar
    lebar = kuantil.set_index("horizon").eval("q90 - q10")
    assert lebar[7] > lebar[1]
    # dua jendela kalibrasi, dua jendela uji: n_obs cakupan = separuh baris
    assert cakupan["n_obs"].eq(len(uji) // 2).all()
    c = cakupan.set_index("nominal")["cakupan"]
    assert 70 < c[80] < 90 and 90 < c[95] <= 100


def test_template_menyebut_kisaran_80_persen():
    payload = {
        "komoditas": "Telur Ayam Ras / kg", "satuan": "kg", "tanggal_data": "2026-12-10",
        "harga_rata_provinsi": 25658, "perubahan_7_hari_persen": 2.8, "perubahan_30_hari_persen": 9.6,
        "kabkota_termahal": {"nama": "Kota Kediri", "harga": 27000},
        "kabkota_termurah": {"nama": "Kabupaten Ponorogo", "harga": 23500},
        "jumlah_kabkota_disurvei": 38,
        "perkiraan_harga": [{"horizon_hari": 7, "harga": 25700}, {"horizon_hari": 30, "harga": 26100}],
        "kisaran_80_persen": [{"horizon_hari": 30, "bawah": 24800, "atas": 27400}],
        "tingkat_keyakinan_kisaran_persen": 80,
        "akurasi_uji": {"model": "kombinasi", "horizon_uji_hari": 7, "rata_rata_meleset_rupiah": 551,
                        "jumlah_periode_uji": 12},
    }
    teks = narrate.template(payload)
    assert "kisaran 80 persen 24.800 sampai 27.400 rupiah" in teks
    assert narrate.check_numbers(teks, narrate.flatten_numbers(payload)) == []


def test_compose_bertahap_lolos_lalu_template_kalau_angka_karangan(monkeypatch):
    payload = {"komoditas": "X / kg", "satuan": "kg", "tanggal_data": "2026-12-10", "harga_rata_provinsi": 42500,
               "perubahan_7_hari_persen": 3.2, "perubahan_30_hari_persen": -1.4,
               "kabkota_termahal": {"nama": "A", "harga": 51000}, "kabkota_termurah": {"nama": "B", "harga": 33000},
               "jumlah_kabkota_disurvei": 38,
               "perkiraan_harga": [{"horizon_hari": 7, "harga": 43100}, {"horizon_hari": 30, "harga": 44200}]}
    benar = ("Harga rata-rata 42.500 rupiah per kg di 38 kabupaten/kota, naik 3,2 persen dalam 7 hari; tertinggi "
             "51.000 di A dan terendah 33.000 di B. Perkiraan 7 hari 43.100 rupiah.")
    monkeypatch.setattr(narrate, "call_llm", lambda m, timeout=90: (benar, "tiruan", "stop"))
    assert [e for e, _ in narrate.compose_bertahap(payload)] == ["menulis", "cek", "hasil"]
    assert narrate.compose(payload) == (benar, "llm", 1, "tiruan")

    karangan = "Harga naik 99 persen dan akan mencapai 77.777 rupiah dalam waktu dekat menurut perkiraan yang sangat yakin."
    monkeypatch.setattr(narrate, "call_llm", lambda m, timeout=90: (karangan * 2, "tiruan", "stop"))
    assert [e for e, _ in narrate.compose_bertahap(payload)] == ["menulis", "cek", "menulis", "cek", "hasil"]
    assert narrate.compose(payload)[1:] == ("template", 2, "template")
