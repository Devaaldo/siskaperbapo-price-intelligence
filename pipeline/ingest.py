"""
Ingest harian data harga bahan pokok Jawa Timur dari API SPLP Disperindag Jatim.

Port bersih dari pipeline load awal dengan perbaikan pengisian kolom kode_kabupaten_kota
(diambil dari baris historis kabkota_id yang sama atau GeoJSON assets/jatim_kabkota.json)
serta pembatas laju permintaan 60 request/menit.
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from psycopg2.extras import execute_values

from . import db

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
SPLP_BASE = "https://api-splp.layanan.go.id/t/jatimprov.go.id/kominfo/transformer/v1/disperindag/commodity"
JEDA_DETIK = 1.05

DDL = """
create schema if not exists siskaperbapo;

create table if not exists siskaperbapo.harga_kabkota (
    tanggal             date    not null,
    bp_id               integer not null,
    komoditas           text,
    satuan              text,
    kabkota_id          integer not null,
    kode_kabupaten_kota text,
    kabkota             text,
    total_market        integer,
    total_price         bigint,
    avg_price           numeric,
    diambil_pada        timestamptz default now(),
    primary key (tanggal, bp_id, kabkota_id)
);

alter table siskaperbapo.harga_kabkota add column if not exists kode_kabupaten_kota text;

create table if not exists siskaperbapo.harga_provinsi (
    tanggal       date    not null,
    bp_id         integer not null,
    komoditas     text,
    satuan        text,
    harga         numeric,
    harga_kemarin numeric,
    diambil_pada  timestamptz default now(),
    primary key (tanggal, bp_id)
);
"""


def _norm_nama(nama: str) -> str:
    return " ".join(str(nama).strip().lower().split())


def peta_kode_geojson(path: Path = ROOT / "assets" / "jatim_kabkota.json") -> dict[str, str]:
    p = Path(path)
    if not p.exists():
        log.warning("GeoJSON kab/kota tidak ditemukan di %s", p)
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for feat in data.get("features", []):
        props = feat.get("properties") or {}
        nama = props.get("nama")
        kode = props.get("kode")
        if nama and kode is not None:
            out[_norm_nama(nama)] = str(kode).strip()
    return out


def peta_kode_db(conn) -> dict[int, str]:
    with conn.cursor() as cur:
        cur.execute(
            "select kabkota_id, max(kode_kabupaten_kota) "
            "from siskaperbapo.harga_kabkota "
            "where kode_kabupaten_kota is not null "
            "group by kabkota_id"
        )
        rows = cur.fetchall()
    return {int(k): str(v).strip() for k, v in rows if v is not None and str(v).strip()}


def ambil_json(
    path: str,
    params: dict | None,
    api_key: str,
    tries: int = 6,
    jeda: float = JEDA_DETIK,
) -> dict:
    # safe="[]" menjaga parameter date[eq]=... tidak di-encode menjadi %5B dan %5D
    query = "?" + urllib.parse.urlencode(params, safe="[]") if params else ""
    url = SPLP_BASE + path + query
    for i in range(tries):
        if jeda > 0:
            time.sleep(jeda)
        try:
            req = urllib.request.Request(url, headers={"apikey": api_key})
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.load(resp)
        except Exception as exc:
            if i == tries - 1:
                raise
            tunggu = 15 * (i + 1) if jeda > 0 else 0
            log.warning("permintaan SPLP gagal (%s/%s) di %s: %s", i + 1, tries, path, exc)
            if tunggu > 0:
                time.sleep(tunggu)
    raise RuntimeError("gagal mengambil JSON SPLP")


def tarik_tanggal(
    tanggal: str | None,
    api_key: str,
    peta_id: dict[int, str] | None = None,
    peta_nama: dict[str, str] | None = None,
    jeda: float = JEDA_DETIK,
) -> tuple[str, list[dict], list[dict]]:
    params = {"limit": 200}
    if tanggal:
        params["date[eq]"] = tanggal
    data = ambil_json("/price", params, api_key, jeda=jeda)["data"]
    real = str(data.get("date") or tanggal or "")[:10]
    price_list = data.get("priceList") or []

    rows: list[dict] = []
    prov: list[dict] = []
    for c in price_list:
        bp_id = int(c["bp_id"])
        prov.append({
            "tanggal": real,
            "bp_id": bp_id,
            "komoditas": c["commodity_name"],
            "satuan": c["commodity_unit"],
            "harga_provinsi": c["price"],
            "harga_kemarin": c["y_price"],
        })
        city_rows = ambil_json(f"/{bp_id}/price/city", params, api_key, jeda=jeda).get("data") or []
        for x in city_rows:
            kab_id = int(x["kabkota_id"])
            nama_kab = x["kabkota_name"]
            kode = (peta_id or {}).get(kab_id) or (peta_nama or {}).get(_norm_nama(nama_kab))
            rows.append({
                "tanggal": real,
                "bp_id": bp_id,
                "komoditas": c["commodity_name"],
                "satuan": c["commodity_unit"],
                "kabkota_id": kab_id,
                "kode_kabupaten_kota": kode,
                "kabkota": nama_kab,
                "total_market": x["total_market"],
                "total_price": x["total_price"],
                "avg_price": x["avg_price"],
            })
    return real, rows, prov


def simpan(conn, rows: list[dict], prov: list[dict]) -> None:
    with conn.cursor() as cur:
        execute_values(
            cur,
            """
            insert into siskaperbapo.harga_kabkota (
                tanggal, bp_id, komoditas, satuan, kabkota_id,
                kode_kabupaten_kota, kabkota, total_market, total_price, avg_price
            ) values %s
            on conflict (tanggal, bp_id, kabkota_id) do update set
                kode_kabupaten_kota = coalesce(
                    excluded.kode_kabupaten_kota,
                    siskaperbapo.harga_kabkota.kode_kabupaten_kota
                ),
                kabkota      = excluded.kabkota,
                avg_price    = excluded.avg_price,
                total_market = excluded.total_market,
                total_price  = excluded.total_price,
                diambil_pada = now()
            """,
            [
                (
                    r["tanggal"][:10],
                    r["bp_id"],
                    r["komoditas"],
                    r["satuan"],
                    r["kabkota_id"],
                    r["kode_kabupaten_kota"],
                    r["kabkota"],
                    r["total_market"],
                    r["total_price"],
                    r["avg_price"],
                )
                for r in rows
            ],
        )
        execute_values(
            cur,
            """
            insert into siskaperbapo.harga_provinsi (
                tanggal, bp_id, komoditas, satuan, harga, harga_kemarin
            ) values %s
            on conflict (tanggal, bp_id) do update set
                harga         = excluded.harga,
                harga_kemarin = excluded.harga_kemarin,
                diambil_pada  = now()
            """,
            [
                (
                    p["tanggal"][:10],
                    p["bp_id"],
                    p["komoditas"],
                    p["satuan"],
                    p["harga_provinsi"],
                    p["harga_kemarin"],
                )
                for p in prov
            ],
        )
    conn.commit()


def rentang_tanggal(mulai: str, sampai: str) -> list[str]:
    d_mulai = date.fromisoformat(mulai)
    d_sampai = date.fromisoformat(sampai)
    if d_mulai > d_sampai:
        raise ValueError(f"tanggal mulai ({mulai}) lebih besar daripada sampai ({sampai})")
    hasil = []
    cur = d_mulai
    while cur <= d_sampai:
        hasil.append(cur.isoformat())
        cur += timedelta(days=1)
    return hasil


def sync_harian(
    conn,
    mulai: str | None = None,
    sampai: str | None = None,
    mundur_hari: int = 3,
    api_key: str | None = None,
    jeda: float = JEDA_DETIK,
) -> dict:
    db.load_dotenv()
    key = (api_key if api_key is not None else os.getenv("SISKAPERBAPO_APIKEY", "")).strip()
    if not key:
        raise RuntimeError("SISKAPERBAPO_APIKEY kosong; isi di .env sebelum menjalankan ingest")

    with conn.cursor() as cur:
        cur.execute(DDL)
    conn.commit()

    if mulai is None and sampai is None:
        kemarin = date.today() - timedelta(days=1)
        mulai = (kemarin - timedelta(days=mundur_hari - 1)).isoformat()
        sampai = kemarin.isoformat()
    elif mulai is not None and sampai is None:
        sampai = mulai
    elif mulai is None and sampai is not None:
        mulai = sampai

    todo = rentang_tanggal(mulai, sampai)
    with conn.cursor() as cur:
        cur.execute("select distinct tanggal::text from siskaperbapo.harga_provinsi")
        have = {str(r[0])[:10] for r in cur.fetchall()}

    peta_id = peta_kode_db(conn)
    peta_nama = peta_kode_geojson()

    ditarik: list[str] = []
    dilewati: list[str] = []
    total_baris_kabkota = 0

    for tgl in todo:
        if tgl in have:
            dilewati.append(tgl)
            log.info("tanggal %s sudah ada, dilewati", tgl)
            continue
        real, rows, prov = tarik_tanggal(tgl, key, peta_id=peta_id, peta_nama=peta_nama, jeda=jeda)
        if not rows or not prov:
            raise RuntimeError(f"{tgl}: data SPLP kosong")
        simpan(conn, rows, prov)
        have.add(real)
        ditarik.append(real)
        total_baris_kabkota += len(rows)
        log.info("ingest %s selesai: kab=%s, prov=%s", real, len(rows), len(prov))

    return {
        "status": "ok",
        "ditarik": ditarik,
        "dilewati": dilewati,
        "total_baris_kabkota": total_baris_kabkota,
    }
