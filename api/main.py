"""
Backend web Siskaperbapo Price Intelligence.

Hanya membaca schema analytics.* (hasil pipeline) dan menandatangani token guest embed
Metabase. Tidak ada tulis ke database dari sini.

    uvicorn api.main:app --port 8000

Env: PG* (koneksi Postgres), METABASE_SECRET_KEY, METABASE_PUBLIC_URL (alamat Metabase yang
dibuka browser), CORS_ORIGINS (dipisah koma, mis. https://siskaperbapo.pages.dev).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel

from pipeline import narrate
from pipeline.db import connect, load_dotenv, query_df

load_dotenv()
FOKUS = ["Cabe Rawit Merah / kg", "Bawang Merah / kg", "Beras Premium / kg",
         "Telur Ayam Ras / kg", "Minyak Goreng Kemasan Premium / liter"]
TOKEN_DETIK = 10 * 60

app = FastAPI(title="Siskaperbapo Price Intelligence API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()],
    # embed.js mengirim POST token dengan cookie, jadi credentials harus diizinkan untuk origin yang terdaftar
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@contextmanager
def _db():
    conn = connect()
    conn.set_session(readonly=True)
    try:
        yield conn
    finally:
        conn.close()


def _baris(sql: str, params=None) -> list[dict]:
    with _db() as conn:
        df = query_df(conn, sql, params)
    return json.loads(df.to_json(orient="records", date_format="iso", double_precision=4))


def _cek_komoditas(komoditas: str) -> str:
    if komoditas not in FOKUS:
        raise HTTPException(404, f"komoditas tidak dikenal; pilih salah satu: {FOKUS}")
    return komoditas


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


# JWT HS256 cukup dengan stdlib; Metabase memverifikasinya dengan secret key yang sama
def tanda_tangan_jwt(payload: dict, secret: str) -> str:
    kepala = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    isi = _b64url(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(secret.encode(), f"{kepala}.{isi}".encode(), hashlib.sha256).digest()
    return f"{kepala}.{isi}.{_b64url(sig)}"


@app.get("/api/health")
def health() -> dict:
    with _db() as conn:
        t = query_df(conn, "select max(tanggal) as data_terakhir from analytics.harga_clean_harian")
    return {"status": "ok", "data_terakhir": str(t["data_terakhir"][0])}


@app.get("/api/komoditas")
def komoditas() -> list[str]:
    return FOKUS


@app.get("/api/ringkasan")
def ringkasan(komoditas: str = Query(...)) -> dict:
    k = _cek_komoditas(komoditas)
    harga = _baris("""
        with t as (select max(tanggal) as t from analytics.harga_clean_harian)
        select c.tanggal, round(avg(c.harga)::numeric) as harga_rata,
               round(((avg(c.harga) filter (where c.lag_7 is not null)
                      / nullif(avg(c.lag_7) filter (where c.harga is not null), 0) - 1) * 100)::numeric, 1)
                   as perubahan_7_hari_persen,
               round((stddev_samp(c.harga) / nullif(avg(c.harga), 0) * 100)::numeric, 1) as koefisien_variasi_persen,
               count(c.harga) as kabkota_disurvei
        from analytics.harga_clean_harian c, t
        where c.komoditas = %(k)s and c.tanggal = t.t
        group by c.tanggal""", {"k": k})
    status = _baris("""
        select status, count(*) as jumlah from analytics.anomali_harga
        where komoditas = %(k)s and tanggal = (select max(tanggal) from analytics.anomali_harga)
        group by status""", {"k": k})
    ramalan = _baris("""
        select horizon, min(model) as model, round(avg(yhat)::numeric) as yhat,
               round(avg(yhat_bawah)::numeric) as bawah_80, round(avg(yhat_atas)::numeric) as atas_80
        from analytics.hasil_forecast where komoditas = %(k)s and horizon in (7, 14, 30)
        group by horizon order by horizon""", {"k": k})
    narasi = _baris("""
        select narasi, status as status_narasi, model as model_llm from analytics.ai_ringkasan
        where komoditas = %(k)s order by tanggal desc limit 1""", {"k": k})
    return {"komoditas": k, "harga": harga[0] if harga else None,
            "status_anomali": {r["status"]: r["jumlah"] for r in status if r["status"]},
            "ramalan": ramalan, "narasi": narasi[0] if narasi else None}


@app.get("/api/evaluasi")
def evaluasi() -> dict:
    return {
        "model": _baris("""
            select horizon, model, count(*) as jendela, avg(mae) as mae, avg(mase) as mase
            from analytics.evaluasi_model where horizon in (1, 7, 14, 30)
            group by horizon, model order by horizon, mase"""),
        "pilihan": _baris("""
            select komoditas, model, count(*) as horizon
            from (select distinct komoditas, horizon, model from analytics.hasil_forecast) f
            group by komoditas, model order by komoditas, model"""),
        "cakupan_interval": _baris("select * from analytics.cakupan_interval order by nominal, komoditas"),
    }


class PermintaanToken(BaseModel):
    entityType: str
    entityId: int
    # atribut custom-context di <metabase-dashboard>: nama komoditas yang dipilih di web
    customContext: str | None = None


def _id_embed() -> dict:
    # ditulis scripts/build_dashboard.py; ID berbeda per instance Metabase
    p = Path(os.getenv("METABASE_IDS_FILE", Path(__file__).with_name("metabase_ids.json")))
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


@app.get("/api/embed-config")
def embed_config() -> dict:
    ids = _id_embed()
    if not ids or not os.getenv("METABASE_PUBLIC_URL"):
        raise HTTPException(503, "embed Metabase belum dikonfigurasi")
    return {"instance_url": os.environ["METABASE_PUBLIC_URL"].rstrip("/"), **ids}


@app.post("/api/metabase-guest-token")
def metabase_guest_token(req: PermintaanToken) -> dict:
    # Satu-satunya pemeriksaan otorisasi guest embed: hanya dashboard dan kartu yang dipublikasikan
    # lewat build_dashboard.py yang boleh ditandatangani.
    secret = os.getenv("METABASE_SECRET_KEY")
    ids = _id_embed()
    if not secret or not ids:
        raise HTTPException(503, "embed Metabase belum dikonfigurasi")
    diizinkan = {("dashboard", ids["dashboard"]), *(("question", i) for i in ids["kartu"].values())}
    if (req.entityType, req.entityId) not in diizinkan:
        raise HTTPException(403, "item ini tidak dipublikasikan untuk embed")
    # filter komoditas dikunci (locked) di dashboard publik: nilainya hanya dari token ini, dan hanya
    # komoditas fokus yang boleh, jadi pembaca tidak bisa mengarahkan kueri ke nilai lain
    komoditas = _cek_komoditas(req.customContext or "")
    payload = {"resource": {req.entityType: req.entityId}, "params": {"komoditas": [komoditas]},
               "exp": int(time.time()) + TOKEN_DETIK}
    return {"jwt": tanda_tangan_jwt(payload, secret)}


# ---------------------------------------------------------------- data untuk halaman utama

@app.get("/api/ikhtisar")
def ikhtisar() -> dict:
    # semua komoditas fokus sekaligus: harga, perubahan 7 hari, sparkline 30 hari, jumlah anomali
    harian = _baris("""
        select komoditas, tanggal, round(avg(harga)::numeric) as harga
        from analytics.harga_clean_harian
        where fokus and harga is not null
          and tanggal > (select max(tanggal) from analytics.harga_clean_harian) - 30
        group by komoditas, tanggal order by komoditas, tanggal""")
    status = _baris("""
        select komoditas, count(*) filter (where status = 'siaga') as siaga,
               count(*) filter (where status = 'waspada') as waspada
        from analytics.anomali_harga
        where fokus and tanggal = (select max(tanggal) from analytics.anomali_harga)
        group by komoditas""")
    st = {r["komoditas"]: r for r in status}
    hasil = []
    for k in FOKUS:
        seri = [r for r in harian if r["komoditas"] == k]
        if not seri:
            continue
        kini, minggu_lalu = seri[-1]["harga"], seri[-8]["harga"] if len(seri) >= 8 else None
        hasil.append({
            "komoditas": k, "harga": kini,
            "perubahan_7_hari_persen": round((kini / minggu_lalu - 1) * 100, 1) if minggu_lalu else None,
            "spark": [r["harga"] for r in seri],
            "siaga": st.get(k, {}).get("siaga", 0), "waspada": st.get(k, {}).get("waspada", 0),
        })
    return {"tanggal": harian[-1]["tanggal"] if harian else None, "komoditas": hasil}


@app.get("/api/posisi")
def posisi(komoditas: str = Query(...)) -> dict:
    # posisi harga hari ini di rentang rata-rata provinsi 365 hari terakhir (0 = termurah, 100 = termahal)
    k = _cek_komoditas(komoditas)
    r = _baris("""
        with d as (
            select tanggal, avg(harga) as h from analytics.harga_clean_harian
            where komoditas = %(k)s and harga is not null
              and tanggal > (select max(tanggal) from analytics.harga_clean_harian) - 365
            group by tanggal)
        select round(min(h)::numeric) as terendah, round(max(h)::numeric) as tertinggi,
               round(avg(h)::numeric) as rata,
               round((100.0 * count(*) filter (where h < (select h from d order by tanggal desc limit 1))
                      / nullif(count(*) - 1, 0))::numeric) as persentil
        from d""", {"k": k})[0]
    return {"komoditas": k, **r}


@app.get("/api/tren")
def tren(komoditas: str = Query(...)) -> dict:
    k = _cek_komoditas(komoditas)
    return {
        "aktual": _baris("""
            select tanggal, round(avg(harga)::numeric) as harga from analytics.harga_clean_harian
            where komoditas = %(k)s and harga is not null
              and tanggal > (select max(tanggal) from analytics.harga_clean_harian) - 180
            group by tanggal order by tanggal""", {"k": k}),
        "ramalan": _baris("""
            select tanggal_prediksi as tanggal, horizon, min(model) as model, round(avg(yhat)::numeric) as yhat,
                   round(avg(yhat_bawah)::numeric) as bawah, round(avg(yhat_atas)::numeric) as atas
            from analytics.hasil_forecast where komoditas = %(k)s
            group by tanggal_prediksi, horizon order by tanggal_prediksi""", {"k": k}),
    }


@app.get("/api/wilayah")
def wilayah(komoditas: str = Query(...)) -> list[dict]:
    # per kab/kota: harga terakhir, selisih terhadap rata-rata provinsi, status anomali, volatilitas 90 hari
    k = _cek_komoditas(komoditas)
    return _baris("""
        with terakhir as (
            select distinct on (kabkota_id) kabkota_id, kode_kabupaten_kota as kode, kabkota, tanggal, harga
            from analytics.harga_clean_harian
            where komoditas = %(k)s and harga is not null
            order by kabkota_id, tanggal desc),
        prov as (select avg(harga) as rata from terakhir),
        vol as (
            select kabkota_id, avg(std_ret_30) * 100 as volatilitas
            from analytics.harga_clean_harian
            where komoditas = %(k)s and tanggal > (select max(tanggal) from analytics.harga_clean_harian) - 90
            group by kabkota_id),
        an as (
            select kabkota_id, status, ipa from analytics.anomali_harga
            where komoditas = %(k)s and tanggal = (select max(tanggal) from analytics.anomali_harga))
        select t.kode, t.kabkota, round(t.harga::numeric) as harga,
               round(((t.harga / p.rata - 1) * 100)::numeric, 1) as selisih_persen,
               an.status, round(an.ipa::numeric, 2) as ipa, round(vol.volatilitas::numeric, 2) as volatilitas
        from terakhir t cross join prov p
        left join an using (kabkota_id) left join vol using (kabkota_id)
        order by t.harga desc""", {"k": k})


@app.get("/api/musiman")
def musiman(komoditas: str = Query(...)) -> list[dict]:
    k = _cek_komoditas(komoditas)
    return _baris("""
        select extract(isoyear from tanggal)::int as tahun, extract(week from tanggal)::int as minggu,
               round(avg(harga)::numeric) as harga
        from analytics.harga_clean_harian
        where komoditas = %(k)s and harga is not null and extract(isoyear from tanggal) >= 2024
        group by 1, 2 order by 1, 2""", {"k": k})


# ---------------------------------------------------------------- briefing AI (SSE)

BRIEFING_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}
CACHE_DETIK = 6 * 3600
BATAS_PER_MENIT = 6
_permintaan: dict[str, list[float]] = {}


class PermintaanBriefing(BaseModel):
    komoditas: str


def _boleh(ip: str) -> bool:
    # batas sederhana per IP supaya kuota LLM gratis tidak habis oleh satu pengunjung
    kini = time.time()
    # buang IP yang sudah diam semenit supaya dict tidak tumbuh terus di endpoint publik
    if len(_permintaan) > 1000:
        for lama in [k for k, v in _permintaan.items() if not v or kini - v[-1] >= 60]:
            _permintaan.pop(lama, None)
    jejak = [t for t in _permintaan.get(ip, []) if kini - t < 60]
    _permintaan[ip] = jejak
    if len(jejak) >= BATAS_PER_MENIT:
        return False
    jejak.append(kini)
    return True


@app.post("/api/briefing", response_class=EventSourceResponse)
def briefing(req: PermintaanBriefing, request: Request):
    """
    Briefing AI yang dibuat saat diminta. Tiap tahap dikirim ke browser begitu terjadi:
    data (payload dari database), menulis (model bahasa dipanggil), cek (angka dicocokkan
    dengan data), hasil. Hasil disimpan 6 jam per komoditas dan tanggal data.
    """
    k = _cek_komoditas(req.komoditas)
    with _db() as conn:
        payload = narrate.payload_komoditas(conn, k)
    kunci = (k, payload["tanggal_data"])
    simpan = BRIEFING_CACHE.get(kunci)
    if simpan and time.time() - simpan[0] < CACHE_DETIK:
        yield ServerSentEvent(event="data", data={"kabkota": payload["jumlah_kabkota_disurvei"],
                                                  "tanggal": payload["tanggal_data"], "tersimpan": True})
        yield ServerSentEvent(event="hasil", data={**simpan[1], "dibuat": simpan[0], "tersimpan": True})
        return
    if not _boleh(request.client.host if request.client else "?"):
        yield ServerSentEvent(event="galat", data={"pesan": "Terlalu banyak permintaan. Coba lagi satu menit lagi."})
        return

    yield ServerSentEvent(event="data", data={"kabkota": payload["jumlah_kabkota_disurvei"],
                                              "tanggal": payload["tanggal_data"], "tersimpan": False})
    for jenis, isi in narrate.compose_bertahap(payload):
        if jenis == "hasil":
            dibuat = time.time()
            # templat tidak disimpan: kegagalan model bisa sementara, permintaan berikutnya mencoba lagi
            if isi["status"] == "llm":
                BRIEFING_CACHE[kunci] = (dibuat, isi)
            isi = {**isi, "dibuat": dibuat, "tersimpan": False}
        yield ServerSentEvent(event=jenis, data=isi)
