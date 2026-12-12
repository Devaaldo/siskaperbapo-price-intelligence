# Siskaperbapo Price Intelligence

[![CI](https://github.com/Devaaldo/siskaperbapo-price-intelligence/actions/workflows/ci.yml/badge.svg)](https://github.com/Devaaldo/siskaperbapo-price-intelligence/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

An analytics pipeline and public dashboard for food prices in East Java, built on the
[Siskaperbapo](https://siskaperbapo.jatimprov.go.id) dataset published by the provincial office of
industry and trade. Daily prices for 38 regencies and cities are cleaned into a modelled table,
forecast 30 days ahead for five staple commodities, and summarised by a language model whose every
number is checked back against the data before it is shown. The pipeline, API, and frontend are
complete and tested (30 tests, no database required, CI green); cloud deployment and the written
report are still pending.

It was built as the final project of a data engineering and data science internship at SEAL
(Social Economic Accelerator Lab).

## Data

| | |
|---|---|
| Source | Siskaperbapo, East Java office of industry and trade, through the SPLP gateway (`api-splp.layanan.go.id`); access needs a registered API key |
| Raw table | `siskaperbapo.harga_kabkota`, 2,902,440 rows |
| Range | 2023-10-28 to 2026-12-10, 1,140 consecutive days, no missing dates |
| Coverage | 67 commodities, 38 regencies and cities |
| Focus commodities | premium rice, chicken eggs, shallots, cayenne chili, packaged cooking oil |
| Boundaries | Geospatial Information Agency (BIG) 2026, packaged by `dmxsan/indonesia-admin-boundaries` |

The raw data is not in this repository: it is 2.9 million rows and its rights stay with the
source. What is here is the code that pulls, cleans, and models it, plus every analytics query.

A source value of `avg_price = 0` means the commodity was not surveyed in that regency on that day,
not that the price was zero. There are 436,663 such rows (15.04%); the clean table turns them into
`NULL` so they never enter an aggregate.

## Results

Evaluated on 12 non-overlapping 30-day test windows (cutoffs from 14 January to 10 December 2026),
data through 10 December 2026. Mean MASE, lower is better; compare models within the same horizon.

| Horizon | naive | kombinasi | lightgbm_delta | lightgbm | ma7 | seasonal_naive |
|---|---|---|---|---|---|---|
| 1 day | **0.901** | 1.096 | 1.308 | 2.083 | 2.772 | 4.629 |
| 7 days | **4.629** | 5.429 | 6.503 | 8.732 | 5.845 | 4.629 |
| 14 days | **7.674** | 8.489 | 9.880 | 13.129 | 8.615 | 7.674 |
| 30 days | **12.838** | 13.300 | 14.910 | 17.664 | 13.481 | 14.099 |

Mean MAE in rupiah at h = 1/7/14/30: `naive` 442 / 1,863 / 2,896 / 4,621; `kombinasi`
479 / 1,864 / 2,970 / 3,815.

The honest headline is that `naive`, the last observed price, still wins on aggregate MASE at every
horizon. Daily staple prices move slowly, so the more complex model is not the better one. A
Diebold-Mariano test with the Harvey-Leybourne-Newbold correction over 360 daily errors shows
`lightgbm_delta` significantly worse than `naive` at h = 1, 7, and 14 (p < 0.01), while
`kombinasi` (the average of `naive` and `lightgbm_delta`) matches it at h = 7 and 14 and is
significantly better at h = 30 (MAE p = 0.034, MSE p = 0.031).

The production forecast picks a model per commodity and horizon by lowest MASE:

| Commodity | Horizons on `naive` | Horizons on `kombinasi` |
|---|---|---|
| Premium rice | 30 | 0 |
| Packaged cooking oil | 30 | 0 |
| Shallots | 15 | 15 |
| Cayenne chili | 12 | 18 |
| Chicken eggs | 7 | 23 |

Commodities with administered prices (rice, cooking oil) stay on the last price. Market-priced,
seasonal commodities (chili, shallots, eggs) gain from the model at longer horizons.

Prediction intervals are validated out of sample: error quantiles come from 6 older windows and
coverage is measured on 6 newer windows that were not used for calibration.

| Commodity | 80% coverage | 80% width | 95% coverage | 95% width |
|---|---|---|---|---|
| Shallots | 85.0% | 27.0% of price | 97.4% | 44.4% |
| Premium rice | 82.4% | 0.6% | 94.8% | 3.4% |
| Cayenne chili | 94.7% | 74.5% | 99.1% | 109.4% |
| Packaged cooking oil | 93.5% | 2.4% | 98.3% | 8.0% |
| Chicken eggs | 72.4% | 9.1% | 90.0% | 15.1% |
| Mean | 85.6% | | 95.9% | |

Coverage is on target on average. Per commodity there are caveats: egg intervals are too narrow
because the test half was more volatile than the calibration half, chili intervals are too wide and
skewed upward.

The holiday-feature ablation, the Holt-Winters and SARIMA comparison, and the map of 13 verified
DOIs are in [`docs/bahan_laporan_metodologi_hasil.md`](docs/bahan_laporan_metodologi_hasil.md)
(Indonesian).

## Architecture

```mermaid
flowchart LR
  A[SPLP API<br/>East Java trade office] --> B[ingest.py<br/>60 req/min]
  B --> C[(siskaperbapo<br/>harga_kabkota)]
  C --> D[02_build_clean.sql<br/>04_build_anomali.sql]
  D --> E[(analytics<br/>harga_clean_harian<br/>anomali_harga)]
  E --> F[forecast.py<br/>6 models, rolling origin]
  F --> G[(analytics<br/>hasil_forecast<br/>evaluation, intervals)]
  G --> H[Metabase<br/>signed guest embed]
  G --> I[FastAPI<br/>read-only]
  I --> J[React<br/>Cloudflare Pages]
  I --> K[LLM<br/>with number checker]
  L[Airflow 3<br/>0 1 * * *] -.-> B
```

## Running it

Prerequisites: Python 3.11, PostgreSQL 18 holding a copy of `siskaperbapo.harga_kabkota` and
`siskaperbapo.harga_provinsi` (not shipped, see Data), Docker for Metabase, and Node 22 for the
frontend.

```bash
pip install -e ".[dev]"
cp .env.example .env      # Postgres connection and LLM endpoint, see the comments inside

python -m pipeline.run clean      # analytics.harga_clean_harian and anomali_harga
python -m pipeline.run evaluate   # 12 rolling windows, about 35 minutes
python -m pipeline.run forecast   # 30-day forecast, model per commodity and horizon
python -m pipeline.run narrate    # AI summaries with the number checker
# or all of them: python -m pipeline.run all
```

Pulling new data needs an SPLP API key:

```bash
python -m pipeline.run ingest --dari 2026-12-11 --sampai 2026-12-11
```

Metabase and the frontend:

```bash
docker compose up -d              # Metabase on http://localhost:3000 plus a GeoJSON server
# one-time setup in Metabase: create the admin account, add the PostgreSQL database (name it,
# for example, "Siskaperbapo"), register the jatim_kabkota map (URL http://geo/jatim_kabkota.json,
# key column `kode`, name `nama`), then create an API key under Admin > Authentication
python scripts/build_dashboard.py --key-file <file-with-api-key> --db-name Siskaperbapo

uvicorn api.main:app --port 8000  # backend
cd web && npm ci && npm run dev   # frontend on http://localhost:5173
```

`scripts/build_dashboard.py` is idempotent: cards are matched by name, the dashboards are rewritten
in full, and the public card IDs that may be signed for embedding are written to
`api/metabase_ids.json`.

## Tests

Everything under `tests/` runs without a database, using synthetic series and an Airflow stub:

```bash
python -m pytest -q    # 30 tests: pipeline, ingest, narration, statistics, DAG, API, commodity guard
```

CI (`.github/workflows/ci.yml`) runs pytest on Python 3.11, validates
`deploy/docker-compose.yaml` with `docker compose config`, then lints and builds `web/`.

## Layout

```
pipeline/   db, ingest (SPLP), forecast (6 models), stat_benchmark, narrate (LLM + number checker), run (CLI)
sql/        01 raw-data checks, 02 build the clean table, 03 Metabase card queries, 04 price-anomaly indicator
api/        FastAPI read-only: summary, trend, region, seasonality, evaluation, Metabase guest token, SSE briefing
web/        React 19 + Vite 8: dashboard, embedded Metabase cards, AI summary panel
dags/       Airflow 3 DAG with six daily tasks
scripts/    build_dashboard.py: build Metabase cards and dashboards through the API
notebooks/  01 EDA and forecast evaluation, 02 Holt-Winters and SARIMA comparison
deploy/     production compose (Postgres, Metabase, API, Caddy, Airflow) and the VM runbook
docs/       report material: verified facts, eight tables, citation map
assets/     boundaries of the 38 East Java regencies (BIG 2026), keyed by BPS code
tests/      30 tests without a database
```

## Method

Forecasting is direct multi-horizon: one LightGBM per horizon h (1 to 30 days), trained across all
190 series at once with `komoditas` and `kabkota_id` as categorical features. Features are the price
at the origin day, lags 1/7/30, daily and weekly differences, a 7-day moving average, 30-day
volatility, day of week, month, and holiday-calendar features at the target date (dates from the
joint ministerial decree, so they are known ex ante). Six models are scored on identical test rows:
`lightgbm`, `lightgbm_delta` (difference from the last price, to avoid the lag-1 trap), `naive`,
`seasonal_naive`, `ma7`, and `kombinasi`.

Evaluation uses rolling origins across 12 windows of 30 days instead of one holdout. For
non-stationary series, repeated holdouts give the most trustworthy estimate; a single window can
flip the conclusion just because the period differs. The main metric is MASE (Hyndman and Koehler):
MAE divided by the mean daily change in the training period, so the scale is identical across
horizons. Significance uses Diebold-Mariano with the Harvey-Leybourne-Newbold correction.

The anomaly indicator adapts the FAO Indicator of Food Price Anomalies: compound growth over a
quarter (91 days) and a year (365 days) on a 30-day moving average, standardised against the
series' own history with an expanding window and at least 180 values, then
IPA = 0.4 x quarterly + 0.6 x yearly. Status: normal < 0.5 <= alert < 1 <= critical. FAO uses
monthly data over at least five years with per-calendar-month standardisation; here the data is
daily over about three years, so seasonal increases also read as anomalies.

AI summaries work from a JSON payload of aggregate figures sent to an OpenAI-style endpoint. Every
number in the generated text is extracted and matched against the payload within 0.5% or 0.5 units.
A mismatch triggers exactly one rewrite; a second failure falls back to a deterministic template.

## Limitations

- Raw data covers 2023-10-28 to 2026-12-10. The ingest task only pulls daily updates when
  `SISKAPERBAPO_APIKEY` is set; otherwise it is skipped and the next task verifies data freshness.
- Forecasts are direct per horizon, not recursive, so the trajectory across horizons is not
  guaranteed to be monotone or smooth.
- The model only uses price history and the holiday calendar. Weather, harvest, supply, and policy
  variables are absent; the literature shows that without them, ML rarely beats the last price.
- LightGBM hyperparameters are fixed and not tuned.
- Model selection and accuracy reporting use the same test windows, so the selected model's accuracy
  is slightly optimistic.
- The AI summary is a reading aid, not an official government statement.

## References

- Cerqueira, V., Torgo, L., & Mozetič, I. (2020). Evaluating time series forecasting models.
  *Machine Learning*, 109, 1997-2028. https://doi.org/10.1007/s10994-020-05910-7
- Diebold, F. X., & Mariano, R. S. (1995). Comparing predictive accuracy. *Journal of Business &
  Economic Statistics*, 13(3), 253-263. https://doi.org/10.1080/07350015.1995.10524599
- Harvey, D., Leybourne, S., & Newbold, P. (1997). Testing the equality of prediction mean squared
  errors. *International Journal of Forecasting*, 13(2), 281-291.
  https://doi.org/10.1016/S0169-2070(96)00719-4
- Hewamalage, H., Ackermann, K., & Bergmeir, C. (2023). Forecast evaluation for data scientists.
  *Data Mining and Knowledge Discovery*, 37, 788-832. https://doi.org/10.1007/s10618-022-00894-5
- Hyndman, R. J., & Koehler, A. B. (2006). Another look at measures of forecast accuracy.
  *International Journal of Forecasting*, 22(4), 679-688.
  https://doi.org/10.1016/j.ijforecast.2006.03.001
- Ke, G., Meng, Q., Finley, T., et al. (2017). LightGBM: a highly efficient gradient boosting
  decision tree. *NeurIPS*, 30. https://proceedings.neurips.cc/paper_files/paper/2017/hash/6449f44a102fde848669bdd9eb6b76fa-Abstract.html
- Makridakis, S., Spiliotis, E., & Assimakopoulos, V. (2020). The M4 Competition. *International
  Journal of Forecasting*, 36(1), 54-74. https://doi.org/10.1016/j.ijforecast.2019.04.014
- Tashman, L. J. (2000). Out-of-sample tests of forecasting accuracy. *International Journal of
  Forecasting*, 16(4), 437-450. https://doi.org/10.1016/S0169-2070(00)00065-0

Further references used by the method (Holt, Winters, Gardner and McKenzie, Hyndman and Khandakar,
Mahajan et al., Orozco Cirilo et al., FAO/UNSD SDG 2.c.1) with their DOIs are listed in
[`docs/bahan_laporan_metodologi_hasil.md`](docs/bahan_laporan_metodologi_hasil.md).

## License

The code is MIT licensed, see [LICENSE](LICENSE). That license does not cover the data: prices
remain the property of Siskaperbapo at the East Java office of industry and trade, and the
regency boundaries belong to the Geospatial Information Agency (BIG) 2026.
