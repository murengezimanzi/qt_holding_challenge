# QT Holding — Data & Analytics Intern Take-Home Challenge

**Godwin Murengezi** | Python / Data Engineer

---

## Project Overview

An end-to-end transaction analytics pipeline built in response to the QT Holding Data & Analytics Intern take-home challenge. The pipeline generates 1M+ synthetic transactions, cleans and loads them into a star-schema DuckDB warehouse, runs 10 analytical SQL queries, and surfaces insights through an interactive Streamlit dashboard.

---

## File Structure

```
qt_holding_challenge/
│
├── data/
│   └── QTH_Data_Intern-transactions_data_set.xlsx   ← original source file
│
├── output/
│   └── synthetic_transactions.csv                   ← generated (1.1M rows, ~81MB)
│
├── database/
│   └── qt_holding.duckdb                            ← generated after ETL run
│
├── generate_synthetic_data.py   ← Phase 1: synthetic data generation
├── schema.sql                   ← Phase 2: star schema DDL
├── etl_pipeline.py              ← Phase 2: extract → validate → transform → load
├── analytics_queries.sql        ← Phase 3: 10 analytical SQL queries
├── dashboard.py                 ← Phase 4: Streamlit dashboard
│
├── requirements.txt
├── Dockerfile
└── README.md
```

---

## Quickstart

### 1. Clone and install dependencies

```bash
git clone https://github.com/<your-username>/qt-holding-challenge.git
cd qt-holding-challenge

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Place the source file

Put `QTH_Data_Intern-transactions_data_set.xlsx` into the `data/` folder.

### 3. Generate synthetic data (Phase 1)

```bash
python generate_synthetic_data.py
```

Output: `output/synthetic_transactions.csv` (~81MB, 1,108,800 rows)  
Runtime: ~45–60 seconds on a standard laptop.

### 4. Run the ETL pipeline (Phase 2)

```bash
python etl_pipeline.py
```

Output: `database/qt_holding.duckdb`  
Logs: `etl.log`

Expected output:
```
PIPELINE COMPLETE in ~20s
  Rows read:         1,108,800
  Rows deduplicated:     8,800
  Rows loaded:       1,069,260
  Rows quarantined:     30,740
  Yield rate:            96.43%
```

### 5. Run the dashboard (Phase 4)

```bash
streamlit run dashboard.py
```

Opens at **http://localhost:8501**

> The dashboard reads `qt_holding.duckdb` from the project root. Make sure the ETL has been run first.

### 6. Run analytics queries (Phase 3)

```bash
python -c "
import duckdb, pathlib
con = duckdb.connect('database/qt_holding.duckdb')
sql = pathlib.Path('analytics_queries.sql').read_text()
# Run individual queries by copy-pasting into DuckDB CLI or a notebook
"
```

Or open a DuckDB CLI session:
```bash
duckdb database/qt_holding.duckdb
```

---

## Running with Docker

```bash
docker build -t qt-holding-challenge .
docker run -p 8501:8501 qt-holding-challenge
```

Dashboard available at **http://localhost:8501**

---

## Architecture

### Star Schema

```
         dim_date ──────────────┐
         dim_channel ───────────┤
                                ▼
         dim_product ──► fact_transactions ◄── quarantine_transactions
         dim_payment ───────────┘               (rejected records)
                                                etl_run_log
                                                (pipeline metadata)
```

### ETL Cleaning Rules

| Code | Rule |
|---|---|
| `EXACT_DUPLICATE` | Identical row — keep first, drop rest |
| `DUPLICATE_TXN_ID` | Same ID, different data — keep earliest timestamp |
| `NULL_TIMESTAMP` | `order_timestamp` is null |
| `INVALID_TIMESTAMP` | Unparseable date (e.g. `2026-13-01 99:99`) |
| `FUTURE_TIMESTAMP` | Date after 2030-01-01 (placeholder) |
| `NULL_CHANNEL` | `channel` is null |
| `NULL_PRODUCT` | `product_category` is null |
| `NULL_AMOUNT` | `amount` is null |
| `NON_POSITIVE_AMOUNT` | `amount` ≤ 0 |

---

## Key Findings

- **$90.3M GMV** across 914,815 completed transactions over 2 years
- **Saturday spike**: +45% above average day GMV — the dominant operational insight
- **Web** drives 50.9% of GMV; **Mobile App** 36.2%; **Partner Marketplace** 12.9%
- **Electronics** leads product GMV at 24.8%
- Refund rates are uniform across channels (~7.8%) — no channel-specific fulfilment issue
- Pipeline yield: **96.43%** of raw records pass all quality checks

---

## Tech Stack

| Layer | Tool |
|---|---|
| Database | DuckDB 1.5 |
| Data Generation | Python, NumPy, pandas |
| ETL | Python, pandas, DuckDB |
| Analytics | SQL (CTEs, window functions) |
| Dashboard | Streamlit, Plotly |
| Containerisation | Docker |

---

## Design Decisions

**Why DuckDB?** Embedded, zero-config, columnar, reads CSV/Parquet natively, and executes analytical SQL 10–50× faster than pandas at million-row scale. No server to spin up — ideal for a take-home challenge and for early-stage production.

**Why log-normal for amounts?** E-commerce transaction amounts are right-skewed and always positive — log-normal fits empirically (fitted on `log(amount)` from the source data: μ=4.24, σ=0.84).

**Why quarantine over drop?** Dropped records are unrecoverable. Quarantined records with structured reason codes can be audited, reported on, and re-processed once the upstream issue is fixed.

**Why star schema over flat table?** Dimension tables are queried constantly in analytical workloads. Separating them reduces fact table width, enables partial scans, and makes the data model self-documenting.
