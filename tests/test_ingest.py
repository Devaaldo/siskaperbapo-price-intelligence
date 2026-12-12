# Uji unit ingest SPLP tanpa jaringan dan tanpa Postgres.

from __future__ import annotations

import io
import json
import pytest

from pipeline import db, ingest


class _FakeResponse(io.BytesIO):
    def __init__(self, payload: dict):
        super().__init__(json.dumps(payload).encode("utf-8"))

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class _FakeCursor:
    def __init__(self, kode_db_rows=None, have_dates=None):
        self.kode_db_rows = kode_db_rows or []
        self.have_dates = have_dates or []
        self.executed: list[str] = []
        self._last_mode = ""

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql: str, _params=None):
        self.executed.append(sql)
        low = sql.lower()
        if "max(kode_kabupaten_kota)" in low:
            self._last_mode = "kode_db"
        elif "from siskaperbapo.harga_provinsi" in low:
            self._last_mode = "have_dates"
        else:
            self._last_mode = ""

    def fetchall(self):
        if self._last_mode == "kode_db":
            return self.kode_db_rows
        if self._last_mode == "have_dates":
            return [(d,) for d in self.have_dates]
        return []


class _FakeConn:
    def __init__(self, kode_db_rows=None, have_dates=None):
        self.cur = _FakeCursor(kode_db_rows=kode_db_rows, have_dates=have_dates)
        self.commits = 0

    def cursor(self):
        return self.cur

    def commit(self):
        self.commits += 1


def test_peta_kode_geojson_muat_38_kabkota():
    peta = ingest.peta_kode_geojson()
    assert len(peta) == 38
    assert peta["kota surabaya"] == "3578"
    assert peta["kabupaten bangkalan"] == "3526"


def test_tarik_tanggal_isi_kode_db_dan_fallback_geojson_serta_query_mentah(monkeypatch):
    urls_terpanggil: list[str] = []

    def fake_urlopen(req, timeout=60):
        urls_terpanggil.append(req.full_url)
        assert req.headers.get("Apikey") == "kunci-uji"
        if "/price/city" in req.full_url:
            return _FakeResponse({
                "data": [
                    {
                        "kabkota_id": 1,
                        "kabkota_name": "Kota Surabaya",
                        "total_market": 8,
                        "total_price": 96000,
                        "avg_price": 12000,
                    },
                    {
                        "kabkota_id": 99,
                        "kabkota_name": "Kabupaten Bangkalan",
                        "total_market": 3,
                        "total_price": 33000,
                        "avg_price": 11000,
                    },
                ]
            })
        return _FakeResponse({
            "data": {
                "date": "2026-12-11",
                "priceList": [
                    {
                        "bp_id": 2,
                        "commodity_name": "Beras Premium",
                        "commodity_unit": "kg",
                        "price": 15000,
                        "y_price": 14900,
                    }
                ],
            }
        })

    monkeypatch.setattr(ingest.urllib.request, "urlopen", fake_urlopen)

    peta_id = {1: "3578"}
    peta_nama = ingest.peta_kode_geojson()
    real, rows, prov = ingest.tarik_tanggal(
        "2026-12-11", "kunci-uji", peta_id=peta_id, peta_nama=peta_nama, jeda=0
    )

    assert real == "2026-12-11"
    assert len(prov) == 1
    assert len(rows) == 2
    assert rows[0]["kode_kabupaten_kota"] == "3578"
    assert rows[1]["kode_kabupaten_kota"] == "3526"
    assert all("date[eq]=2026-12-11" in u for u in urls_terpanggil)


def test_sync_harian_gagal_kalau_apikey_kosong(monkeypatch):
    monkeypatch.setattr(db, "load_dotenv", lambda *_a, **_kw: None)
    monkeypatch.delenv("SISKAPERBAPO_APIKEY", raising=False)
    conn = _FakeConn()
    with pytest.raises(RuntimeError, match="SISKAPERBAPO_APIKEY kosong"):
        ingest.sync_harian(conn, mulai="2026-12-10", sampai="2026-12-11", jeda=0)


def test_sync_harian_lewati_tanggal_sudah_ada_dan_upsert_sisa(monkeypatch):
    monkeypatch.setattr(db, "load_dotenv", lambda *_a, **_kw: None)
    conn = _FakeConn(kode_db_rows=[(1, "3578")], have_dates=["2026-12-10"])

    dipanggil_tanggal: list[str] = []
    upsert_calls: list[tuple[str, list]] = []

    def fake_tarik(tanggal, api_key, peta_id=None, peta_nama=None, jeda=0):
        dipanggil_tanggal.append(tanggal)
        return (
            tanggal,
            [
                {
                    "tanggal": tanggal,
                    "bp_id": 2,
                    "komoditas": "Beras Premium",
                    "satuan": "kg",
                    "kabkota_id": 1,
                    "kode_kabupaten_kota": peta_id.get(1),
                    "kabkota": "Kota Surabaya",
                    "total_market": 8,
                    "total_price": 120000,
                    "avg_price": 15000,
                }
            ],
            [
                {
                    "tanggal": tanggal,
                    "bp_id": 2,
                    "komoditas": "Beras Premium",
                    "satuan": "kg",
                    "harga_provinsi": 15000,
                    "harga_kemarin": 14900,
                }
            ],
        )

    def fake_execute_values(_cur, sql, values):
        upsert_calls.append((sql, list(values)))

    monkeypatch.setattr(ingest, "tarik_tanggal", fake_tarik)
    monkeypatch.setattr(ingest, "execute_values", fake_execute_values)

    hasil = ingest.sync_harian(
        conn,
        mulai="2026-12-10",
        sampai="2026-12-11",
        api_key="kunci-uji",
        jeda=0,
    )

    assert dipanggil_tanggal == ["2026-12-11"]
    assert hasil["dilewati"] == ["2026-12-10"]
    assert hasil["ditarik"] == ["2026-12-11"]
    assert hasil["total_baris_kabkota"] == 1
    assert len(upsert_calls) == 2
    assert "coalesce" in upsert_calls[0][0].lower()
    assert upsert_calls[0][1][0][5] == "3578"
