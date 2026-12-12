# Ringkasan bahasa manusia per komoditas, dengan pemeriksa angka.
#
# Alur: payload angka -> LLM -> semua angka di narasi diekstrak dan dibandingkan dengan
# payload (toleransi 0,5% atau 0,5 satuan) -> kalau meleset, minta ulang sekali dengan
# daftar angka yang salah -> kalau masih meleset, pakai template deterministik.

from __future__ import annotations

import json
import logging
import math
import os
import re
import time
import urllib.error
import urllib.request

from .db import query_df

log = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "Kamu analis harga pangan Pemerintah Provinsi Jawa Timur. Tulis satu paragraf Bahasa "
    "Indonesia formal berisi 3 kalimat, tanpa markdown, tanpa bullet, tanpa judul. Gunakan "
    "hanya angka yang ada pada data JSON yang diberikan. Jangan menambah angka lain dan "
    "jangan memberi saran kebijakan. Tulis angka dengan format Indonesia: titik pemisah ribuan, "
    "koma desimal (Rp69.609; 15,3 persen), dan tanggal seperti 10 Desember 2026."
)

NUMBER = re.compile(r"\d[\d.,]*")
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# blok penalaran model: <think> (DeepSeek/Qwen) atau <thought> (Gemma 4)
THINK = re.compile(r"<(think|thought)\b.*?</\1\s*>", re.S | re.I)
MIN_CHARS = 120  # narasi 3 kalimat; di bawah ini berarti jawaban kosong atau terpotong

DDL = """
create schema if not exists analytics;

create table if not exists analytics.ai_ringkasan (
    tanggal   date        not null,
    komoditas text        not null,
    model     text,
    narasi    text        not null,
    status    text        not null,   -- llm | template
    percobaan integer     not null,
    payload   jsonb       not null,
    dibuat    timestamptz not null default now(),
    primary key (tanggal, komoditas)
);
"""


def load_snapshot(conn):
    return query_df(
        conn,
        """
        select tanggal, komoditas, kabkota, satuan, harga, lag_7, lag_30
        from analytics.harga_clean_harian
        where fokus and tanggal = (select max(tanggal) from analytics.harga_clean_harian)
        """,
    )


def load_forecast(conn):
    return query_df(
        conn,
        """
        select komoditas, horizon, avg(yhat) as yhat, avg(yhat_bawah) as bawah, avg(yhat_atas) as atas,
               min(tanggal_prediksi) as tanggal
        from analytics.hasil_forecast
        group by komoditas, horizon
        """,
    )


def load_akurasi(conn):
    # MAE rupiah per komoditas untuk horizon 7 hari, rata-rata semua jendela uji, dari model
    # yang benar-benar dipakai untuk ramalan 7 hari.
    return query_df(conn, """
        select e.komoditas, e.model, avg(e.mae) as mae, count(distinct e.cutoff) as jendela
        from analytics.evaluasi_komoditas e
        join (select distinct komoditas, model from analytics.hasil_forecast where horizon = 7) f
          on f.komoditas = e.komoditas and f.model = e.model
        where e.horizon = 7
        group by e.komoditas, e.model""")


# Perubahan rata-rata provinsi (%), hanya dari kab/kota yang tersurvei di kedua tanggal,
# supaya kab/kota yang absen di salah satu hari tidak menggeser angkanya.
def _pct(g, kolom_dasar: str) -> float | None:
    pasangan = g[["harga", kolom_dasar]].dropna()
    dasar = pasangan[kolom_dasar].mean()
    if pasangan.empty or dasar == 0:
        return None
    return round(float((pasangan["harga"].mean() - dasar) / dasar * 100), 1)


def build_payload(komoditas: str, g, fc, akurasi) -> dict:
    harga = g["harga"].dropna()
    if harga.empty:
        raise ValueError(f"{komoditas}: tidak ada harga pada tanggal terakhir")

    rata = float(harga.mean())
    termahal = g.loc[harga.idxmax()]
    termurah = g.loc[harga.idxmin()]
    ramalan = {
        int(h): int(round(float(v)))
        for h, v in zip(fc["horizon"], fc["yhat"])
    }
    akurasi_k = akurasi[akurasi["komoditas"] == komoditas]
    # rata-rata batas interval 80% kab/kota, hanya horizon 7 dan 30 supaya narasi tidak penuh angka
    kisaran = [{"horizon_hari": int(h), "bawah": int(round(float(b))), "atas": int(round(float(a)))}
               for h, b, a in zip(fc["horizon"], fc["bawah"], fc["atas"])
               if int(h) in (7, 30) and b == b and a == a]

    return {
        "komoditas": komoditas,
        "satuan": str(g["satuan"].iloc[0]),
        "tanggal_data": str(g["tanggal"].iloc[0]),
        "harga_rata_provinsi": int(round(rata)),
        "perubahan_7_hari_persen": _pct(g, "lag_7"),
        "perubahan_30_hari_persen": _pct(g, "lag_30"),
        "kabkota_termahal": {"nama": str(termahal["kabkota"]), "harga": int(round(float(termahal["harga"])))},
        "kabkota_termurah": {"nama": str(termurah["kabkota"]), "harga": int(round(float(termurah["harga"])))},
        "jumlah_kabkota_disurvei": int(harga.size),
        "horizon_hari": sorted(ramalan),
        "perkiraan_harga": [
            {"horizon_hari": h, "harga": v} for h, v in sorted(ramalan.items())
        ],
        "kisaran_80_persen": sorted(kisaran, key=lambda r: r["horizon_hari"]),
        "tingkat_keyakinan_kisaran_persen": 80,
        # MAE dalam rupiah lebih mudah dibaca pembaca awam daripada MASE
        "akurasi_uji": {
            "model": str(akurasi_k["model"].iloc[0]) if len(akurasi_k) else None,
            "horizon_uji_hari": 7,
            "rata_rata_meleset_rupiah": int(round(float(akurasi_k["mae"].iloc[0]))) if len(akurasi_k) else None,
            "jumlah_periode_uji": int(akurasi_k["jendela"].iloc[0]) if len(akurasi_k) else None,
        },
    }


# Semua tafsiran wajar satu token angka (pemisah ribuan vs desimal).
def parse_number(token: str) -> set[float]:
    token = token.strip(".,")
    if not token:
        return set()
    hasil: set[float] = set()
    if "," in token and "." in token:
        hasil.add(float(token.replace(".", "").replace(",", ".")))
    elif "," in token:
        hasil.add(float(token.replace(",", ".")))
        if re.fullmatch(r"\d{1,3}(,\d{3})+", token):
            hasil.add(float(token.replace(",", "")))
    elif "." in token:
        hasil.add(float(token))
        if re.fullmatch(r"\d{1,3}(\.\d{3})+", token):
            hasil.add(float(token.replace(".", "")))
    else:
        hasil.add(float(token))
    return {h for h in hasil if h == h}


# Angka yang boleh dipakai narasi: isi payload, nilai mutlaknya, dan bagian tanggal.
def flatten_numbers(obj) -> list[float]:
    angka: list[float] = []

    def walk(o):
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, (list, tuple)):
            for v in o:
                walk(v)
        elif isinstance(o, bool):
            return
        elif isinstance(o, (int, float)):
            if math.isfinite(o):
                angka.append(float(o))
        elif isinstance(o, str):
            for iso in ISO_DATE.findall(o):
                angka.extend(float(p) for p in iso.split("-"))
            # Angka yang tertulis di dalam teks payload (mis. "MASE agregat 190 deret") juga sah.
            for token in NUMBER.findall(o):
                angka.extend(parse_number(token))

    walk(obj)
    return angka + [abs(a) for a in angka]


# Token angka di narasi yang tidak punya padanan di payload.
def check_numbers(text: str, allowed, tol_abs: float = 0.5, tol_rel: float = 0.005) -> list[str]:
    salah = []
    for token in NUMBER.findall(text):
        kandidat = parse_number(token)
        if not kandidat:
            continue
        cocok = any(
            abs(c - a) <= max(tol_abs, tol_rel * abs(a)) for c in kandidat for a in allowed
        )
        if not cocok:
            salah.append(token)
    return salah


def strip_think(text: str) -> str:
    return THINK.sub("", text).strip()


def call_llm(messages, timeout: int = 90):
    base = os.environ.get("LLM_BASE_URL", "").rstrip("/")
    if not base:
        raise RuntimeError("LLM_BASE_URL belum diisi")
    model = os.environ.get("LLM_MODEL", "gemma-4-26b-a4b-it")
    key = os.environ.get("LLM_API_KEY", "")
    body = {"model": model, "messages": messages, "temperature": 0.2, "max_tokens": 1200, "stream": False}
    # opsional: Gemini API menerima reasoning_effort; "minimal" memangkas waktu tunggu Gemma 4
    if os.environ.get("LLM_REASONING_EFFORT"):
        body["reasoning_effort"] = os.environ["LLM_REASONING_EFFORT"]
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(f"{base}/chat/completions", data=json.dumps(body).encode(), headers=headers)
    # free tier Gemini sesekali menjawab 503/429 karena penuh sesaat; coba ulang sekali sebelum jatuh ke templat
    for coba in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                jenis = resp.headers.get("content-type", "")
                raw = resp.read().decode("utf-8")
            break
        except urllib.error.HTTPError as e:
            if coba == 2 or e.code not in (429, 503):
                raise
            time.sleep(2)
    if "event-stream" not in jenis:
        data = json.loads(raw)
        pilihan = data["choices"][0]
        return pilihan["message"]["content"].strip(), data.get("model", model), pilihan.get("finish_reason", "stop")

    # sebagian router tetap mengirim SSE walau stream=false; gabungkan potongan delta
    teks, model_jawab, selesai = [], model, None
    for baris in raw.splitlines():
        if not baris.startswith("data:") or baris.strip() == "data: [DONE]":
            continue
        potong = json.loads(baris[5:])
        model_jawab = potong.get("model", model_jawab)
        for c in potong.get("choices", []):
            teks.append((c.get("delta") or {}).get("content") or "")
            selesai = c.get("finish_reason") or selesai
    return "".join(teks).strip(), model_jawab, selesai or "stop"


# Format angka Indonesia: 42500 -> "42.500", 3.2 -> "3,2".
def _id(x) -> str:
    if isinstance(x, int):
        return f"{x:,}".replace(",", ".")
    return str(x).replace(".", ",")


def template(payload: dict) -> str:
    p7 = payload.get("perubahan_7_hari_persen")
    p30 = payload.get("perubahan_30_hari_persen")
    ramalan = {r["horizon_hari"]: r["harga"] for r in payload.get("perkiraan_harga", [])}
    akurasi = payload.get("akurasi_uji", {})
    kisaran = {r["horizon_hari"]: r for r in payload.get("kisaran_80_persen", [])}

    tgl = payload["tanggal_data"]
    bulan = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September",
             "Oktober", "November", "Desember"]
    tanggal = f"{int(tgl[8:10])} {bulan[int(tgl[5:7]) - 1]} {tgl[:4]}" if len(tgl) >= 10 else tgl
    nama = payload["komoditas"].split(" / ")[0].lower()
    kalimat = [
        f"Per {tanggal}, harga {nama} rata-rata "
        f"{payload['jumlah_kabkota_disurvei']} kabupaten/kota tercatat "
        f"{_id(payload['harga_rata_provinsi'])} rupiah per {payload['satuan']}."
    ]
    if p7 is not None and p30 is not None:
        kalimat.append(
            f"Dibanding 7 hari sebelumnya berubah {_id(p7)} persen dan dibanding 30 hari sebelumnya "
            f"{_id(p30)} persen, dengan harga tertinggi {_id(payload['kabkota_termahal']['harga'])} rupiah di "
            f"{payload['kabkota_termahal']['nama']} serta terendah "
            f"{_id(payload['kabkota_termurah']['harga'])} rupiah di {payload['kabkota_termurah']['nama']}."
        )
    if 7 in ramalan and 30 in ramalan:
        kalimat.append(
            f"Perkiraan untuk 7 hari ke depan {_id(ramalan[7])} rupiah dan 30 hari ke depan "
            f"{_id(ramalan[30])} rupiah"
            + (f" (kisaran 80 persen {_id(kisaran[30]['bawah'])} sampai {_id(kisaran[30]['atas'])} rupiah)"
               if 30 in kisaran else "")
            + (f"; pada {akurasi['jumlah_periode_uji']} periode uji, ramalan 7 hari rata-rata meleset "
               f"{_id(akurasi['rata_rata_meleset_rupiah'])} rupiah."
               if akurasi.get("rata_rata_meleset_rupiah") is not None else ".")
        )
    return " ".join(kalimat)


def compose_bertahap(payload: dict):
    """
    Generator tahap penulisan narasi, dipakai pipeline harian dan endpoint web (yang mengalirkan
    tahap ini ke browser). Event: ("menulis", {percobaan}), ("cek", {percobaan, angka, salah,
    masalah}), lalu terakhir ("hasil", {narasi, status, percobaan, model}).
    """
    allowed = flatten_numbers(payload)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]
    for percobaan in (1, 2):
        yield "menulis", {"percobaan": percobaan, "model": os.environ.get("LLM_MODEL", "gemma-4-26b-a4b-it")}
        try:
            teks, model, selesai = call_llm(messages)
        except Exception as exc:  # koneksi, timeout, atau respons tak terduga
            log.warning("%s: LLM gagal (%s), pakai template", payload["komoditas"], exc)
            yield "hasil", {"narasi": template(payload), "status": "template", "percobaan": percobaan,
                            "model": "template", "alasan": "model bahasa tidak bisa dihubungi"}
            return

        teks = strip_think(teks)
        masalah = []
        if selesai != "stop":
            masalah.append(f"jawaban terpotong (finish_reason={selesai})")
        if len(teks) < MIN_CHARS:
            masalah.append(f"jawaban terlalu pendek ({len(teks)} karakter)")
        salah = check_numbers(teks, allowed)
        if salah:
            masalah.append("angka tidak ada di data: " + ", ".join(salah))
        yield "cek", {"percobaan": percobaan, "angka": len(NUMBER.findall(teks)), "salah": salah,
                      "masalah": masalah}
        if not masalah:
            yield "hasil", {"narasi": teks, "status": "llm", "percobaan": percobaan, "model": model}
            return

        log.info("%s: %s", payload["komoditas"], "; ".join(masalah))
        messages += [
            {"role": "assistant", "content": teks or "(kosong)"},
            {"role": "user", "content": "Jawaban sebelumnya bermasalah: " + "; ".join(masalah)
                                        + ". Tulis ulang 3 kalimat ringkas, hanya angka dari data JSON."},
        ]
    yield "hasil", {"narasi": template(payload), "status": "template", "percobaan": 2, "model": "template",
                    "alasan": "dua draf model memuat angka yang tidak ada di data"}


# Kembalikan (narasi, status, percobaan, model).
def compose(payload: dict) -> tuple[str, str, int, str]:
    for jenis, isi in compose_bertahap(payload):
        if jenis == "hasil":
            return isi["narasi"], isi["status"], isi["percobaan"], isi["model"]
    raise RuntimeError("compose_bertahap selesai tanpa hasil")


def payload_komoditas(conn, komoditas: str) -> dict:
    snapshot = load_snapshot(conn)
    g = snapshot[snapshot["komoditas"] == komoditas]
    if g.empty:
        raise ValueError(f"{komoditas}: tidak ada data di tanggal terakhir")
    ramalan = load_forecast(conn)
    return build_payload(komoditas, g, ramalan[ramalan["komoditas"] == komoditas], load_akurasi(conn))


def run(conn, hanya: str | None = None) -> list[dict]:
    snapshot = load_snapshot(conn)
    ramalan = load_forecast(conn)
    akurasi = load_akurasi(conn)
    if snapshot.empty:
        raise RuntimeError("analytics.harga_clean_harian kosong; jalankan step clean dulu")

    hasil = []
    with conn.cursor() as cur:
        cur.execute(DDL)
        for komoditas, g in snapshot.groupby("komoditas", observed=True):
            if hanya and komoditas != hanya:
                continue
            payload = build_payload(
                komoditas,
                g,
                ramalan[ramalan["komoditas"] == komoditas],
                akurasi,
            )
            narasi, status, percobaan, model = compose(payload)
            cur.execute(
                """insert into analytics.ai_ringkasan
                   (tanggal, komoditas, model, narasi, status, percobaan, payload)
                   values (%s,%s,%s,%s,%s,%s,%s::jsonb)
                   on conflict (tanggal, komoditas) do update set
                     model = excluded.model, narasi = excluded.narasi, status = excluded.status,
                     percobaan = excluded.percobaan, payload = excluded.payload, dibuat = now()""",
                (payload["tanggal_data"], komoditas, model, narasi, status, percobaan,
                 json.dumps(payload, ensure_ascii=False)),
            )
            hasil.append({"komoditas": komoditas, "status": status, "percobaan": percobaan,
                          "model": model, "narasi": narasi})
            log.info("%s: %s (%s percobaan)", komoditas, status, percobaan)
    conn.commit()
    return hasil
