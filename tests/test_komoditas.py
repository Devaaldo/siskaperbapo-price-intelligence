# Daftar komoditas fokus hidup di tiga tempat: api/main.py, scripts/build_dashboard.py, dan
# web/src/api.ts. SQL menandai fokus lewat bp_id, jadi tidak bisa ikut satu sumber bersama.
# Uji ini yang menjaga ketiga daftar tetap sama dan berurutan sama; tanpa ini, menambah atau
# mengganti komoditas di satu tempat saja akan lolos tanpa suara.

from __future__ import annotations

import re
from pathlib import Path

from api.main import FOKUS as FOKUS_API
from scripts.build_dashboard import FOKUS as FOKUS_DASHBOARD

ROOT = Path(__file__).resolve().parent.parent


def test_daftar_komoditas_sama_di_api_dashboard_dan_web():
    teks = (ROOT / "web" / "src" / "api.ts").read_text(encoding="utf-8")
    fokus_web = re.findall(r'nilai:\s*"([^"]+)"', teks)
    assert len(fokus_web) == 5, "pola `nilai: \"...\"` di web/src/api.ts berubah"
    assert FOKUS_API == FOKUS_DASHBOARD == fokus_web


def test_sql_menandai_lima_bp_id_fokus():
    # 02_build_clean.sql: `bp_id in (2, 16, 39, 50, 92) as fokus`
    sql = (ROOT / "sql" / "02_build_clean.sql").read_text(encoding="utf-8")
    baris = next(l for l in sql.splitlines() if "as fokus" in l)
    assert len(re.findall(r"\d+", baris)) == len(FOKUS_API)
