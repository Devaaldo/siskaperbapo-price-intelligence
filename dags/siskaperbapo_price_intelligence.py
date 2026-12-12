# DAG Airflow 3: tarik data harian SPLP lalu bangun ulang analytics.* setiap pagi.
#
# Jika SISKAPERBAPO_APIKEY belum diisi di environment, task ingest dilewati agar pengujian
# analitik lokal tetap berjalan, sementara task kedua tetap memvalidasi kesegaran data mentah.

from __future__ import annotations

import os
from datetime import date, timedelta

import pendulum
from airflow.sdk import dag, task

MAKS_TERLAMBAT_HARI = 3


def _jalankan(langkah: str) -> None:
    # pipeline/ dipasang di /opt/airflow/project (PYTHONPATH di docker-compose.yaml)
    from pipeline import db, run

    conn = db.connect()
    try:
        getattr(run, langkah)(conn)
    finally:
        conn.close()


@dag(
    dag_id="siskaperbapo_price_intelligence",
    schedule="0 1 * * *",
    start_date=pendulum.datetime(2026, 1, 1, tz="Asia/Jakarta"),
    catchup=False,
    max_active_runs=1,
    default_args={
        "owner": "akbar",
        "retries": 2,
        "retry_delay": timedelta(minutes=5),
    },
    tags=["siskaperbapo", "price-intelligence", "analytics"],
)
def siskaperbapo_price_intelligence():
    @task(execution_timeout=timedelta(minutes=30))
    def tarik_data_splp() -> dict[str, object]:
        from pipeline import db, ingest

        db.load_dotenv()
        api_key = os.getenv("SISKAPERBAPO_APIKEY", "").strip()
        if not api_key:
            return {"status": "skip", "alasan": "SISKAPERBAPO_APIKEY kosong"}

        conn = db.connect()
        try:
            return ingest.sync_harian(conn, api_key=api_key)
        finally:
            conn.close()

    @task
    def cek_data_mentah() -> dict[str, str | int]:
        # gagal kalau data basi atau ada tanggal bolong di 30 hari terakhir
        from pipeline import db

        conn = db.connect()
        try:
            with conn.cursor() as cur:
                cur.execute("select count(*), max(tanggal) from siskaperbapo.harga_kabkota")
                total, max_tgl = cur.fetchone()
                if not total or max_tgl is None:
                    raise RuntimeError("siskaperbapo.harga_kabkota kosong")
                terlambat = (date.today() - max_tgl).days
                if terlambat > MAKS_TERLAMBAT_HARI:
                    raise RuntimeError(f"data terakhir {max_tgl} ({terlambat} hari lalu); jalankan ingest dulu")

                cur.execute(
                    """
                    select coalesce(array_agg(g.d order by g.d), '{}')
                    from generate_series(%(t)s::date - 29, %(t)s::date, '1 day') as g(d)
                    where not exists (select 1 from siskaperbapo.harga_kabkota h where h.tanggal = g.d::date)
                    """,
                    {"t": max_tgl},
                )
                bolong = cur.fetchone()[0]
                if bolong:
                    raise RuntimeError(f"ada tanggal bolong di 30 hari terakhir: {bolong}")
            return {"total_rows": int(total), "max_tanggal": max_tgl.isoformat()}
        finally:
            conn.close()

    @task
    def bangun_clean_dan_anomali() -> None:
        _jalankan("step_clean")

    @task(execution_timeout=timedelta(hours=1))
    def evaluasi_rolling() -> None:
        # 12 jendela uji x 30 horizon, +-30 menit
        _jalankan("step_evaluate")

    @task
    def jalankan_forecast() -> None:
        _jalankan("step_forecast")

    @task
    def buat_ringkasan_ai() -> None:
        _jalankan("step_narrate")

    (tarik_data_splp() >> cek_data_mentah() >> bangun_clean_dan_anomali() >> evaluasi_rolling()
     >> jalankan_forecast() >> buat_ringkasan_ai())


siskaperbapo_price_intelligence()
