# Koneksi Postgres dan helper query. Tanpa ORM.

from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import psycopg2

ROOT = Path(__file__).resolve().parent.parent


# Muat .env tanpa menimpa environment yang sudah diisi lebih dulu (mis. PGHOST di container).
def load_dotenv(path: Path = ROOT / ".env") -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def connect() -> "psycopg2.extensions.connection":
    load_dotenv()
    return psycopg2.connect(
        host=os.getenv("PGHOST", "localhost"),
        port=os.getenv("PGPORT", "5432"),
        dbname=os.getenv("PGDATABASE", "postgres"),
        user=os.getenv("PGUSER", "postgres"),
        password=os.getenv("PGPASSWORD", ""),
    )


def query_df(conn, sql: str, params=None) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
        columns = [d[0] for d in cur.description]
    return pd.DataFrame(rows, columns=columns)


# Jalankan satu file SQL (boleh berisi beberapa statement) lalu commit.
def execute_script(conn, path: Path) -> None:
    with conn.cursor() as cur:
        cur.execute(Path(path).read_text(encoding="utf-8"))
    conn.commit()
