# Bangun dashboard Metabase "Siskaperbapo Price Intelligence" dari sql/03_metabase_queries.sql.
#
# Idempoten: kartu dicocokkan per nama (dibuat atau diperbarui), dashboard ditulis ulang utuh
# (tab, kartu, filter). Koneksi Postgres di Metabase harus sudah ada (lihat README).
#
#     python scripts/build_dashboard.py --key-file <file berisi API key Metabase>

from __future__ import annotations

import argparse
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_NAME = "Siskaperbapo (Postgres Elysia)"
DASH_NAME = "Siskaperbapo Price Intelligence"
FOKUS = ["Cabe Rawit Merah / kg", "Bawang Merah / kg", "Beras Premium / kg",
         "Telur Ayam Ras / kg", "Minyak Goreng Kemasan Premium / liter"]

# Palet: slot kategorikal tervalidasi (skill dataviz, validate_palette.js) dan status tetap.
BIRU, ORANYE, AQUA, KUNING, MAGENTA = "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"
# Tint pastel khusus conditional formatting tabel Metabase (di-blend 0,65 alpha di atas putih):
# #fde293 -> #feecb9 (kontras 9,7:1 AAA), #f8b8b8 -> #fad1d1 (kontras 8,2:1 AAA).
WASPADA, KRITIS = "#fde293", "#f8b8b8"
SEKUENSIAL_BIRU = ["#cce3fd", "#84b9f3", "#338ced", "#2370cd", "#0e3d7e"]
HIJAU = "#008a17"
# 6 slot ini lolos validate_palette.js (CVD adjacent ΔE >= 11,8); legenda + tabel akurasi jadi relief kontras
WARNA_MODEL = {m: {"color": c, "line.marker_enabled": False} for m, c in (
    ("lightgbm_delta", BIRU), ("naive", ORANYE), ("seasonal_naive", AQUA),
    ("ma7", KUNING), ("lightgbm", MAGENTA), ("kombinasi", HIJAU))}

TAB_RINGKASAN, TAB_TREN, TAB_DISPARITAS, TAB_MODEL = -1, -2, -3, -4
TABS = [(TAB_RINGKASAN, "Ringkasan"), (TAB_TREN, "Tren & forecast"),
        (TAB_DISPARITAS, "Disparitas wilayah"), (TAB_MODEL, "Akurasi model")]

STATUS_RULES = [  # teks status selalu tampil; warna hanya penanda tambahan
    {"columns": ["status_ipa"], "type": "single", "operator": "starts-with", "value": "siaga",
     "color": KRITIS, "highlight_row": False},
    {"columns": ["status_ipa"], "type": "single", "operator": "starts-with", "value": "waspada",
     "color": WASPADA, "highlight_row": False},
]

# kunci: (judul, deskripsi, display, visualization_settings, tab, (row, col, w, h))
KARTU = {
    "harga_provinsi": (
        "Harga rata-rata provinsi", "Rp per satuan, rata-rata 38 kab/kota pada tanggal data terakhir; "
        "perubahan dibanding hari sebelumnya.", "smartscalar",
        {"scalar.switch_positive_negative": True}, TAB_RINGKASAN, (0, 0, 6, 4)),
    "perubahan_30": (
        "Perubahan 30 hari (%)", "Harga rata-rata provinsi hari terakhir dibanding 30 hari sebelumnya.",
        "scalar", {"scalar.field": "perubahan_30_hari_persen", "column_settings": {
            '["name","perubahan_30_hari_persen"]': {"suffix": " %"}}}, TAB_RINGKASAN, (0, 6, 6, 4)),
    "koefisien_variasi": (
        "Disparitas antar kab/kota (koefisien variasi)", "Simpangan baku harga 38 kab/kota dibagi rata-ratanya, "
        "tanggal terakhir. Makin besar, makin timpang.", "scalar",
        {"column_settings": {'["name","koefisien_variasi_persen"]': {"suffix": " %"}}}, TAB_RINGKASAN, (0, 12, 6, 4)),
    "jumlah_siaga": (
        "Kab/kota berstatus siaga (dari 38)", "IPA >= 1: pertumbuhan harga 3 dan 12 bulan jauh di atas riwayatnya "
        "sendiri. Mengukur tingkat terhadap riwayat, bukan arah harian: harga yang sedang turun dari puncak "
        "bisa tetap siaga.", "scalar", {}, TAB_RINGKASAN, (0, 18, 6, 4)),
    "matriks_anomali": (
        "Peringatan dini: status anomali harga (IPA) per kab/kota",
        "Adaptasi Indicator of Food Price Anomalies FAO GIEWS / SDG 2.c.1: IPA = 0,4 x kuartalan + 0,6 x tahunan, "
        "laju tumbuh majemuk yang distandarkan. normal < 0,5 <= waspada < 1 <= siaga. Tanggal data terakhir. "
        "Tidak mengikuti filter komoditas: menampilkan kelima komoditas fokus.",
        "table", {"table.pivot": True, "table.pivot_column": "komoditas", "table.cell_column": "status_ipa",
                  "table.column_formatting": STATUS_RULES}, TAB_RINGKASAN, (4, 0, 24, 14)),
    "kpi_fokus": (
        "Harga terbaru 5 komoditas fokus", "Rata-rata provinsi, perubahan 7 hari, jumlah kab/kota yang tersurvei.",
        "table", {"column_settings": {
            '["name","komoditas"]': {"column_title": "Komoditas"},
            '["name","harga_rata"]': {"column_title": "Harga rata-rata (Rp)"},
            '["name","perubahan_7_hari_persen"]': {"column_title": "Perubahan 7 hari", "suffix": " %",
                                                   "decimals": 1},
            '["name","kabkota_disurvei"]': {"column_title": "Kab/kota tersurvei"}}},
        TAB_RINGKASAN, (18, 0, 10, 8)),
    "ringkasan_ai": (
        "Ringkasan AI (angka diperiksa ulang terhadap data)", "status llm = lolos pemeriksa angka; "
        "template = narasi deterministik karena LLM gagal diperiksa.", "table",
        {"table.columns": [{"name": n, "enabled": n in ("komoditas", "narasi", "status")} for n in
                           ("komoditas", "tanggal", "narasi", "status", "percobaan", "model")]},
        TAB_RINGKASAN, (18, 10, 14, 8)),
    "tren_forecast": (
        "Harga aktual 180 hari dan prediksi 30 hari ke depan", "Rata-rata provinsi. Prediksi dari model terpilih "
        "per komoditas x horizon (MASE terendah di 12 jendela uji). Batas 80%: rata-rata batas interval "
        "kab/kota, dari sebaran galat relatif di jendela uji; cakupannya diuji di tab Akurasi model.", "line",
        {"graph.dimensions": ["tanggal"],
         "graph.metrics": ["harga_aktual", "harga_prediksi", "batas_bawah_80", "batas_atas_80"],
         "graph.x_axis.title_text": "Tanggal", "graph.y_axis.title_text": "Rp per satuan",
         "series_settings": {"harga_aktual": {"color": BIRU, "title": "Aktual", "line.marker_enabled": False},
                             "harga_prediksi": {"color": ORANYE, "title": "Prediksi", "line.style": "dashed",
                                                "line.marker_enabled": False},
                             "batas_bawah_80": {"color": ORANYE, "title": "Batas bawah 80%", "line.style": "dotted",
                                                "line.size": "S", "line.marker_enabled": False},
                             "batas_atas_80": {"color": ORANYE, "title": "Batas atas 80%", "line.style": "dotted",
                                               "line.size": "S", "line.marker_enabled": False}}},
        TAB_TREN, (0, 0, 24, 9)),
    "pola_musiman": (
        "Pola musiman: harga per minggu, satu garis per tahun", "Rata-rata provinsi per minggu ISO. Puncak yang "
        "berulang di minggu yang sama tiap tahun menandai pola musiman (Ramadhan bergeser +-11 hari per tahun).",
        "line", {"graph.dimensions": ["minggu_ke", "tahun"], "graph.metrics": ["harga"],
                 "graph.x_axis.title_text": "Minggu ke-", "graph.y_axis.title_text": "Rp per satuan",
                 "series_settings": {"2024": {"color": BIRU, "line.marker_enabled": False},
                                     "2025": {"color": ORANYE, "line.marker_enabled": False},
                                     "2026": {"color": AQUA, "line.marker_enabled": False}}},
        TAB_TREN, (9, 0, 24, 9)),
    "peta_harga": (
        "Peta harga terakhir per kab/kota", "Harga terakhir yang tersurvei. Batas wilayah: BIG 2026 "
        "(dmxsan/indonesia-admin-boundaries).", "map",
        {"map.type": "region", "map.region": "jatim_kabkota", "map.dimension": "kode", "map.metric": "harga",
         "map.colors": SEKUENSIAL_BIRU}, TAB_DISPARITAS, (0, 0, 12, 17)),
    "selisih_provinsi": (
        "Selisih terhadap rata-rata provinsi (%)", "Positif = lebih mahal dari rata-rata provinsi. Ke-38 kab/kota ditampilkan; kartu sengaja tinggi agar Metabase tidak melipat baris ke \"Lainnya\" (yang akan menjumlahkan persen).", "row",
        {"graph.dimensions": ["kabkota"], "graph.metrics": ["selisih_persen"],
         "graph.x_axis.title_text": "Selisih (%)", "graph.y_axis.title_text": "",
         "series_settings": {"selisih_persen": {"color": BIRU}}}, TAB_DISPARITAS, (0, 12, 12, 17)),
    "sebaran_bulanan": (
        "Sebaran harga antar kab/kota per bulan", "Tiap kotak merangkum rata-rata bulanan 38 kab/kota. Kotak yang "
        "memanjang = disparitas melebar.", "boxplot",
        {"graph.dimensions": ["bulan"], "graph.metrics": ["harga"],
         "graph.x_axis.title_text": "Bulan", "graph.y_axis.title_text": "Rp per satuan",
         "series_settings": {"harga": {"color": BIRU}}}, TAB_DISPARITAS, (17, 0, 12, 9)),
    "volatilitas_vs_harga": (
        "Mahal sekaligus tidak stabil? Harga vs volatilitas, 90 hari", "Satu titik = satu kab/kota. Kanan atas = "
        "harga tinggi dan paling bergejolak.", "scatter",
        {"graph.dimensions": ["harga_rata_90_hari"], "graph.metrics": ["volatilitas_persen"],
         "graph.x_axis.title_text": "Harga rata-rata 90 hari (Rp)",
         "graph.y_axis.title_text": "Volatilitas harian (%)",
         "series_settings": {"volatilitas_persen": {"color": BIRU}}}, TAB_DISPARITAS, (17, 12, 12, 9)),
    "kurva_mase": (
        "MASE per horizon, rata-rata 12 jendela uji (kecil = lebih baik)",
        "MAE dibagi rata-rata perubahan harga harian di data latih (Hyndman & Koehler 2006). Garis 1 = "
        "galat setara menebak harga kemarin di data latih; wajar dilewati pada horizon panjang. Evaluasi "
        "rolling-origin: 12 jendela uji 30 hari yang tidak tumpang tindih. Tidak mengikuti filter komoditas.",
        "line",
        {"graph.dimensions": ["horizon", "model"], "graph.metrics": ["mase"],
         "graph.show_goal": True, "graph.goal_value": 1, "graph.goal_label": "naive 1 hari (data latih)",
         "graph.x_axis.title_text": "Horizon (hari)", "graph.y_axis.title_text": "MASE",
         "series_settings": WARNA_MODEL},
        TAB_MODEL, (0, 0, 14, 10)),
    "akurasi_model": (
        "Akurasi pada horizon 7, 14, 30 hari", "Rata-rata 12 jendela uji. MAE dan bias dalam rupiah, MAPE "
        "dalam persen. Kolom dipakai menandai model yang menghasilkan ramalan saat ini.", "table",
        {"column_settings": {
            '["name","jendela_uji"]': {"column_title": "Jendela uji"},
            '["name","mae"]': {"column_title": "MAE (Rp)"},
            '["name","mape_persen"]': {"column_title": "MAPE (%)"},
            '["name","mase"]': {"column_title": "MASE", "decimals": 3},
            '["name","bias"]': {"column_title": "Bias (Rp)"},
            '["name","dipakai"]': {"column_title": "Dipakai"}}}, TAB_MODEL, (0, 14, 10, 10)),
    "akurasi_komoditas": (
        "Rata-rata meleset (rupiah) per horizon untuk komoditas terpilih",
        "MAE per horizon, rata-rata 12 jendela uji, untuk komoditas di filter.", "line",
        {"graph.dimensions": ["horizon", "model"], "graph.metrics": ["mae_rupiah"],
         "graph.x_axis.title_text": "Horizon (hari)", "graph.y_axis.title_text": "Rp",
         "series_settings": WARNA_MODEL},
        TAB_MODEL, (10, 0, 24, 9)),
    "cakupan_interval": (
        "Seberapa sering harga aktual jatuh di dalam interval prediksi",
        "Kuantil galat dihitung dari 6 jendela uji lama, lalu diuji di 6 jendela baru yang tidak ikut "
        "kalibrasi. Cakupan yang jauh di bawah nominal berarti interval terlalu sempit.", "table",
        {"column_settings": {
            '["name","komoditas"]': {"column_title": "Komoditas"},
            '["name","nominal_persen"]': {"column_title": "Nominal (%)"},
            '["name","cakupan_persen"]': {"column_title": "Cakupan aktual (%)"},
            '["name","lebar_rata_persen"]': {"column_title": "Lebar rata-rata (% harga)"},
            '["name","n_obs"]': {"column_title": "Jumlah observasi"}}},
        TAB_MODEL, (19, 0, 24, 7)),
}
PAKAI_FILTER = {k for k in KARTU if k not in ("matriks_anomali", "kpi_fokus", "ringkasan_ai",
                                              "kurva_mase", "akurasi_model", "cakupan_interval")}

"""
Dashboard publik yang diembed di web: satu layar tanpa tab, enam kartu, bahasa awam
(aturan 5 detik; Few 2006: satu layar, tanpa detail berlebihan). Urutan: tiga angka jawaban,
tren + perkiraan, lalu di mana mahal/murah. Istilah teknis (IPA, MASE, horizon) hanya di
dashboard analis. Filter komoditas dikunci di token (lihat api/main.py), jadi tidak tampil.
Warna: biru dan bata lolos validate_palette.js (CVD protan dE 18,5); garis putus-putus dan
posisi kiri/kanan jadi penanda kedua selain warna.
"""
DASH_PUBLIK = "Pantau Harga Jatim"
BIRU_TUA, BATA = "#2a6fb0", "#c2603a"
# kunci kartu publik yang memakai ulang kueri kartu analis
ALIAS = {"publik_tren": "tren_forecast", "publik_peta": "peta_harga", "publik_musiman": "pola_musiman"}
KARTU_PUBLIK = {
    "publik_harga": (
        "Harga rata-rata hari ini",
        "Rata-rata dari 38 kabupaten/kota pada tanggal data terakhir. Satuan mengikuti komoditas (kg atau liter).",
        "scalar", {"scalar.compact_primary_number": False,
                   "column_settings": {'["name","harga"]': {"prefix": "Rp "}}}, None, (0, 0, 8, 3)),
    "publik_ubah7": (
        "Dibanding seminggu lalu",
        "Perubahan harga rata-rata provinsi dibanding 7 hari sebelumnya, dalam persen.",
        "scalar", {},
        None, (0, 8, 8, 3)),
    "publik_tidak_biasa": (
        "Wilayah harga tidak biasa (dari 38)",
        "Jumlah kabupaten/kota yang kenaikan harganya dalam 3 dan 12 bulan jauh di atas kebiasaannya sendiri "
        "(status waspada atau siaga, indikator anomali harga FAO). 0 berarti semua wilayah masih wajar.",
        "scalar", {}, None, (0, 16, 8, 3)),
    "publik_tren": (
        "Harga 6 bulan terakhir dan perkiraan 30 hari ke depan",
        "Garis biru: harga rata-rata harian. Garis bata putus-putus: perkiraan model. Garis titik-titik: "
        "rentang tempat harga biasanya jatuh (8 dari 10 kali pada uji masa lalu). Perkiraan bukan janji harga.",
        "line", {"graph.dimensions": ["tanggal"],
                 "graph.metrics": ["harga_aktual", "harga_prediksi", "batas_bawah_80", "batas_atas_80"],
                 "graph.x_axis.title_text": "", "graph.y_axis.title_text": "Rupiah",
                 "series_settings": {
                     "harga_aktual": {"color": BIRU_TUA, "title": "Harga", "line.marker_enabled": False},
                     "harga_prediksi": {"color": BATA, "title": "Perkiraan", "line.style": "dashed",
                                        "line.marker_enabled": False},
                     "batas_bawah_80": {"color": BATA, "title": "Perkiraan terendah", "line.style": "dotted",
                                        "line.size": "S", "line.marker_enabled": False},
                     "batas_atas_80": {"color": BATA, "title": "Perkiraan tertinggi", "line.style": "dotted",
                                       "line.size": "S", "line.marker_enabled": False}}},
        None, (3, 0, 24, 8)),
    "publik_peta": (
        "Peta harga: makin gelap makin mahal",
        "Harga terakhir yang tersurvei di tiap kabupaten/kota. Arahkan kursor ke wilayah untuk melihat angkanya.",
        "map", {"map.type": "region", "map.region": "jatim_kabkota", "map.dimension": "kode",
                "map.metric": "harga", "map.colors": SEKUENSIAL_BIRU}, None, (11, 0, 12, 9)),
    "publik_ujung": (
        "Paling mahal dan paling murah dibanding rata-rata",
        "Lima kabupaten/kota termahal dan lima termurah, dalam persen terhadap rata-rata Jawa Timur.",
        "row", {"graph.dimensions": ["wilayah"], "graph.metrics": ["lebih_mahal", "lebih_murah"],
                "stackable.stack_type": "stacked", "graph.x_axis.title_text": "Selisih (%)",
                "graph.y_axis.title_text": "", "graph.show_values": False,
                "series_settings": {"lebih_mahal": {"color": BATA, "title": "Lebih mahal"},
                                    "lebih_murah": {"color": BIRU_TUA, "title": "Lebih murah"}}},
        None, (11, 12, 12, 9)),
    "publik_musiman": (
        "Pola tahunan: harga per minggu tiap tahun",
        "Rata-rata harga per minggu, satu garis per tahun. Puncak yang muncul di minggu yang sama setiap tahun "
        "biasanya terkait Ramadhan, Lebaran, atau akhir tahun.",
        "line", {"graph.dimensions": ["minggu_ke", "tahun"], "graph.metrics": ["harga"],
                 "graph.x_axis.title_text": "Minggu ke-", "graph.y_axis.title_text": "Rupiah",
                 "series_settings": {"2024": {"color": "#b8c2ba", "line.marker_enabled": False},
                                     "2025": {"color": "#7f8c83", "line.marker_enabled": False},
                                     "2026": {"color": BIRU_TUA, "line.marker_enabled": False}}},
        None, (20, 0, 24, 8)),
}


def baca_kueri() -> dict[str, str]:
    teks = (ROOT / "sql" / "03_metabase_queries.sql").read_text(encoding="utf-8")
    blok = re.findall(r"^-- @(\w+)\n(.*?)(?=^-- @|\Z)", teks, flags=re.M | re.S)
    return {k: re.sub(r"^--.*\n", "", q, flags=re.M).strip().rstrip(";") for k, q in blok}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--key-file", required=True, type=Path)
    ap.add_argument("--url", default="http://localhost:3000")
    ap.add_argument("--db-name", default=DB_NAME, help="nama koneksi Postgres di Admin > Databases")
    args = ap.parse_args()
    key = args.key_file.read_text().strip()

    def api(method: str, path: str, body=None):
        req = urllib.request.Request(f"{args.url}/api{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"x-api-key": key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{method} {path} -> {e.code}: {e.read()[:500]!r}")

    kueri = baca_kueri()
    dipakai = set(KARTU) | {ALIAS.get(k, k) for k in KARTU_PUBLIK}
    assert set(kueri) == dipakai, set(kueri) ^ dipakai
    db = next(d for d in api("GET", "/database")["data"] if d["name"] == args.db_name)
    ada = {c["name"]: c for c in api("GET", "/card") if not c.get("archived")}

    def tulis_kartu(defs: dict, pakai_filter: set) -> dict:
        kartu_id, gagal = {}, []
        for k, (judul, desk, display, viz, _, _) in defs.items():
            native: dict = {"query": kueri[ALIAS.get(k, k)]}
            if k in pakai_filter:
                native["template-tags"] = {"komoditas": {
                    "id": f"komoditas-{k}", "name": "komoditas", "display-name": "Komoditas",
                    "type": "text", "required": True, "default": FOKUS[0]}}
            body = {"name": judul, "description": desk, "display": display, "visualization_settings": viz,
                    "dataset_query": {"type": "native", "database": db["id"], "native": native}}
            c = api("PUT", f"/card/{ada[judul]['id']}", body) if judul in ada else api("POST", "/card", body)
            kartu_id[k] = c["id"]
            hasil = api("POST", f"/card/{c['id']}/query")
            print(f"{k:22s} kartu {c['id']:3d}  {hasil.get('status')}  {hasil.get('row_count')} baris")
            if hasil.get("status") != "completed":
                gagal.append(f"{k}: {str(hasil.get('error'))[:200]}")
        if gagal:
            raise SystemExit("kueri kartu gagal, dashboard tidak ditulis:\n" + "\n".join(gagal))
        return kartu_id

    def tulis_dashboard(nama: str, desk: str, defs: dict, kartu_id: dict, pakai_filter: set,
                        tabs: list, embed: bool) -> dict:
        dash = next((d for d in api("GET", "/dashboard") if d["name"] == nama), None) \
            or api("POST", "/dashboard", {"name": nama})
        param = {"id": "komoditas", "name": "Komoditas", "slug": "komoditas", "type": "string/=",
                 "sectionId": "string", "default": [FOKUS[0]], "required": True,
                 "values_query_type": "list", "values_source_type": "static-list",
                 "values_source_config": {"values": FOKUS}}
        dashcards = [{
            "id": -i, "card_id": kartu_id[k], "dashboard_tab_id": tab,
            "row": r, "col": c, "size_x": w, "size_y": h,
            "parameter_mappings": [{"parameter_id": "komoditas", "card_id": kartu_id[k],
                                    "target": ["variable", ["template-tag", "komoditas"]]}]
            if k in pakai_filter else []}
            for i, (k, (_, _, _, _, tab, (r, c, w, h))) in enumerate(defs.items(), 1)]
        # locked: nilai komoditas datang dari token yang ditandatangani backend, widget filter tidak tampil
        api("PUT", f"/dashboard/{dash['id']}", {
            "description": desk, "width": "full", "parameters": [param],
            "tabs": [{"id": t, "name": n} for t, n in tabs], "dashcards": dashcards,
            "enable_embedding": embed, "embedding_params": {"komoditas": "locked"} if embed else {}})
        for k, cid in kartu_id.items():
            api("PUT", f"/card/{cid}", {"enable_embedding": embed, "embedding_params":
                                         {"komoditas": "locked"} if embed and k in pakai_filter else {}})
        print(f"dashboard {dash['id']} ({nama}): {args.url}/dashboard/{dash['id']}")
        return dash

    # dashboard analis: lengkap, 4 tab, dipakai di Metabase langsung (tidak diembed)
    analis = tulis_kartu(KARTU, PAKAI_FILTER)
    tulis_dashboard(DASH_NAME, "Harga bahan pokok Jawa Timur (Siskaperbapo, Disperindag Jatim): peringatan dini "
                    "anomali, tren dan prediksi 30 hari, disparitas wilayah, akurasi model.",
                    KARTU, analis, PAKAI_FILTER, TABS, embed=False)

    # dashboard publik: yang diembed di web
    publik = tulis_kartu(KARTU_PUBLIK, set(KARTU_PUBLIK))
    dash = tulis_dashboard(DASH_PUBLIK, "Harga bahan pokok Jawa Timur untuk warga: harga hari ini, arah "
                           "perubahan, perkiraan sebulan, dan wilayah termahal/termurah.",
                           KARTU_PUBLIK, publik, set(KARTU_PUBLIK), [], embed=True)

    # daftar izin token embed untuk backend (api/main.py); ID berbeda per instance Metabase.
    # METABASE_IDS_FILE sama dengan yang dibaca api/main.py (di VM: volume /data)
    keluar = Path(os.getenv("METABASE_IDS_FILE", ROOT / "api" / "metabase_ids.json"))
    keluar.write_text(json.dumps({"dashboard": dash["id"], "kartu": publik}, indent=2), encoding="utf-8")
    print(f"ID embed -> {keluar}")


if __name__ == "__main__":
    main()
