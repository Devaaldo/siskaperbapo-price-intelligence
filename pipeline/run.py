# CLI: python -m pipeline.run [ingest|clean|evaluate|forecast|narrate|all]

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from . import db, forecast, ingest, narrate

ROOT = Path(__file__).resolve().parent.parent


def step_ingest(conn, dari: str | None = None, sampai: str | None = None) -> dict:
    hasil = ingest.sync_harian(conn, mulai=dari, sampai=sampai)
    print(
        f"ingest SPLP: {len(hasil['ditarik'])} hari ditarik "
        f"({hasil['total_baris_kabkota']:,} baris), {len(hasil['dilewati'])} hari dilewati"
    )
    return hasil


def step_clean(conn) -> None:
    db.execute_script(conn, ROOT / "sql" / "02_build_clean.sql")
    n = db.query_df(
        conn,
        "select count(*) as total, count(*) filter (where fokus) as fokus "
        "from analytics.harga_clean_harian",
    )
    print(f"harga_clean_harian: {int(n['total'][0]):,} baris ({int(n['fokus'][0]):,} baris fokus)")

    db.execute_script(conn, ROOT / "sql" / "04_build_anomali.sql")
    s = db.query_df(
        conn,
        "select status, count(*) as n from analytics.anomali_harga "
        "where tanggal = (select max(tanggal) from analytics.anomali_harga) and fokus "
        "group by status order by status",
    )
    print("anomali_harga, tanggal terakhir, 5 komoditas fokus:", dict(zip(s["status"], s["n"])))


def step_evaluate(conn) -> None:
    evaluasi = forecast.run_evaluasi(conn)
    ringkas = (evaluasi[evaluasi["horizon"].isin([1, 7, 14, 30])]
               .pivot_table(index="horizon", columns="model", values="mase", aggfunc="mean"))
    print(f"\nMASE rata-rata {evaluasi['cutoff'].nunique()} jendela uji (kecil = lebih baik; "
          "bandingkan antar model di horizon yang sama):")
    print(ringkas.round(3).to_string())


def step_forecast(conn) -> None:
    prediksi = forecast.run(conn)
    pilihan = prediksi.drop_duplicates(["komoditas", "horizon"])
    print(f"\nprediksi tersimpan: {len(prediksi):,} baris, origin {prediksi['origin'].max():%Y-%m-%d}")
    print("horizon per model, tiap komoditas:")
    print(pilihan.groupby(["komoditas", "model"]).size().unstack(fill_value=0).to_string())


def step_narrate(conn) -> None:
    for baris in narrate.run(conn):
        print(f"[{baris['status']}/{baris['percobaan']}] {baris['komoditas']}: {baris['narasi']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Pipeline analitik harga bahan pokok Jawa Timur")
    parser.add_argument("step", nargs="?", default="all", choices=["ingest", "clean", "evaluate", "forecast", "narrate", "all"])
    parser.add_argument("--dari", help="Tanggal mulai YYYY-MM-DD (khusus step ingest)")
    parser.add_argument("--sampai", help="Tanggal akhir YYYY-MM-DD (khusus step ingest)")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    conn = db.connect()
    try:
        if args.step == "ingest":
            step_ingest(conn, dari=args.dari, sampai=args.sampai)
        if args.step in ("clean", "all"):
            step_clean(conn)
        if args.step in ("evaluate", "all"):
            step_evaluate(conn)
        if args.step in ("forecast", "all"):
            step_forecast(conn)
        if args.step in ("narrate", "all"):
            step_narrate(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
