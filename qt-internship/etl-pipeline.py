"""
Reads synthetic_transactions.csv, validates and cleans every row,
then loads the clean records into the DuckDB star schema defined in schema.sql.

Pipeline stages:
  EXTRACT   — read raw CSV into a staging DataFrame (all columns as strings)
  VALIDATE  — tag each row with a rejection_reason, or None if it's clean
  TRANSFORM — normalise labels, cast types, derive date_key, resolve FK keys
  LOAD      — bulk-insert facts; write quarantine rows; log the run

I load everything as strings first and cast later so dirty values never
raise parse errors before I've had a chance to classify and quarantine them.

Cleaning rules:
  EXACT_DUPLICATE       — identical row; keep first, drop the rest
  DUPLICATE_TXN_ID      — same transaction_id, different data; keep earliest timestamp
  NULL_TIMESTAMP        — order_timestamp is null or blank
  INVALID_TIMESTAMP     — timestamp can't be parsed (e.g. "2026-13-01 99:99")
  FUTURE_TIMESTAMP      — timestamp is after 2030-01-01 (placeholder / entry error)
  NULL_CHANNEL          — channel is null
  UNKNOWN_CHANNEL       — channel value not in the normalisation map
  NULL_PRODUCT          — product_category is null
  UNKNOWN_PRODUCT       — product_category not in the known list
  NULL_AMOUNT           — amount is null
  NON_POSITIVE_AMOUNT   — amount is zero or negative
"""

import os
import logging
import pandas as pd
import numpy as np
import duckdb
from datetime import datetime

BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
SOURCE_CSV = os.path.join(BASE_DIR, "synthetic_transactions.csv")
DB_PATH    = os.path.join(BASE_DIR, "qt_holding.duckdb")
SCHEMA_SQL = os.path.join(BASE_DIR, "schema.sql")
LOG_FILE   = os.path.join(BASE_DIR, "etl.log")

os.makedirs(BASE_DIR, exist_ok=True)

FUTURE_CUTOFF = pd.Timestamp("2030-01-01")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE),
        logging.StreamHandler(),
    ]
)
log = logging.getLogger("etl")

# All observed raw label variants mapped to their canonical form
CHANNEL_MAP = {
    "web": "Web", "Web": "Web", "WEB": "Web",
    "mobile app": "Mobile App", "Mobile App": "Mobile App",
    "app": "Mobile App", "App": "Mobile App",
    "partner marketplace": "Partner Marketplace",
    "Partner Marketplace": "Partner Marketplace",
    "Partner": "Partner Marketplace", "partner": "Partner Marketplace",
}

CHANNEL_KEYS = {"Web": 1, "Mobile App": 2, "Partner Marketplace": 3}
PRODUCT_KEYS = {"Electronics": 1, "Apparel": 2, "Home": 3, "Grocery": 4, "Beauty": 5}
PAYMENT_KEYS = {"Card": 1, "Wallet": 2, "BankTransfer": 3}


def extract(source):
    log.info(f"EXTRACT  Reading {source}")
    df = pd.read_csv(source, dtype=str, low_memory=False)
    log.info(f"EXTRACT  {len(df):,} rows, {len(df.columns)} columns")
    return df


def validate(df):
    """
    Adds a _rejection_reason column to every row. None means the row is clean.
    Rules run in priority order — the first match wins so a row only gets
    one rejection code even if it has multiple problems.
    """
    log.info("VALIDATE  Tagging rows...")
    df     = df.copy()
    reason = pd.Series([None] * len(df), index=df.index, dtype=object)
    detail = pd.Series([""]  * len(df), index=df.index, dtype=object)

    # Drop exact duplicates first — keep first occurrence
    exact_dupes = df.duplicated(keep="first")
    log.info(f"VALIDATE  Exact duplicates removed: {exact_dupes.sum():,}")
    df     = df[~exact_dupes].copy()
    reason = reason[~exact_dupes].copy()
    detail = detail[~exact_dupes].copy()

    # For duplicate transaction_ids keep the one with the earliest parseable timestamp
    df["_ts_parsed"] = pd.to_datetime(df["order_timestamp"], errors="coerce")
    df = df.sort_values("_ts_parsed", na_position="last")
    dup_id = df["transaction_id"].duplicated(keep="first")
    reason = reason.reindex(df.index)
    detail = detail.reindex(df.index)
    reason[dup_id] = "DUPLICATE_TXN_ID"
    detail[dup_id] = "Same transaction_id; earlier timestamp kept"
    log.info(f"VALIDATE  Duplicate transaction IDs: {dup_id.sum():,}")

    clean = reason.isna()

    null_ts = clean & df["order_timestamp"].isna()
    reason[null_ts] = "NULL_TIMESTAMP"
    detail[null_ts] = "order_timestamp is null or blank"
    clean = reason.isna()

    ts = pd.to_datetime(df.loc[clean, "order_timestamp"], errors="coerce")
    bad_parse = clean & ts.reindex(df.index).isna() & ~null_ts
    reason[bad_parse] = "INVALID_TIMESTAMP"
    detail[bad_parse] = "order_timestamp cannot be parsed as a valid datetime"
    clean = reason.isna()

    ts_all  = pd.to_datetime(df["order_timestamp"], errors="coerce")
    future  = clean & (ts_all > FUTURE_CUTOFF)
    reason[future] = "FUTURE_TIMESTAMP"
    detail[future] = f"order_timestamp is after {FUTURE_CUTOFF.date()} — likely a placeholder"
    clean = reason.isna()

    null_ch = clean & df["channel"].isna()
    reason[null_ch] = "NULL_CHANNEL"
    detail[null_ch] = "channel is null or blank"
    clean = reason.isna()

    norm_ch    = df["channel"].map(CHANNEL_MAP)
    unknown_ch = clean & norm_ch.isna() & ~null_ch
    reason[unknown_ch] = "UNKNOWN_CHANNEL"
    detail[unknown_ch] = "channel value not in normalisation map"
    clean = reason.isna()

    null_prod = clean & df["product_category"].isna()
    reason[null_prod] = "NULL_PRODUCT"
    detail[null_prod] = "product_category is null or blank"
    clean = reason.isna()

    unknown_prod = clean & ~df["product_category"].isin(PRODUCT_KEYS) & ~null_prod
    reason[unknown_prod] = "UNKNOWN_PRODUCT"
    detail[unknown_prod] = "product_category not in known list"
    clean = reason.isna()

    null_amt = clean & df["amount"].isna()
    reason[null_amt] = "NULL_AMOUNT"
    detail[null_amt] = "amount is null or blank"
    clean = reason.isna()

    amt_num = pd.to_numeric(df["amount"], errors="coerce")
    non_pos = clean & (amt_num <= 0)
    reason[non_pos] = "NON_POSITIVE_AMOUNT"
    detail[non_pos] = "amount is zero or negative"

    df["_rejection_reason"] = reason
    df["_rejection_detail"] = detail

    log.info(f"VALIDATE  Clean: {reason.isna().sum():,}  |  Rejected: {reason.notna().sum():,}")
    return df


def transform(df):
    """
    Splits validated data into clean_df and quarantine_df.
    Normalises labels, casts types, derives date_key, resolves FK keys.
    """
    log.info("TRANSFORM  Splitting clean / quarantine...")
    clean_mask    = df["_rejection_reason"].isna()
    quarantine_df = df[~clean_mask].copy()
    clean_df      = df[clean_mask].copy()

    clean_df["channel_norm"]    = clean_df["channel"].map(CHANNEL_MAP)
    clean_df["order_timestamp"] = pd.to_datetime(clean_df["order_timestamp"])
    clean_df["date_key"]        = clean_df["order_timestamp"].dt.strftime("%Y%m%d").astype(int)
    clean_df["quantity"]        = clean_df["quantity"].astype(int)
    clean_df["amount"]          = clean_df["amount"].astype(float).round(2)
    clean_df["channel_key"]     = clean_df["channel_norm"].map(CHANNEL_KEYS)
    clean_df["product_key"]     = clean_df["product_category"].map(PRODUCT_KEYS)
    clean_df["payment_key"]     = clean_df["payment_method"].map(PAYMENT_KEYS)

    clean_df = clean_df[[
        "transaction_id", "date_key", "order_timestamp",
        "channel_key", "product_key", "payment_key",
        "customer_id", "quantity", "amount", "status",
    ]]

    quarantine_df = quarantine_df.rename(columns={
        "transaction_id":   "raw_transaction_id",
        "order_timestamp":  "raw_timestamp",
        "channel":          "raw_channel",
        "product_category": "raw_product",
        "quantity":         "raw_quantity",
        "amount":           "raw_amount",
        "payment_method":   "raw_payment",
        "customer_id":      "raw_customer_id",
        "status":           "raw_status",
        "_rejection_reason":"rejection_reason",
        "_rejection_detail":"rejection_detail",
    })[[
        "raw_transaction_id","raw_timestamp","raw_channel","raw_product",
        "raw_quantity","raw_amount","raw_payment","raw_customer_id","raw_status",
        "rejection_reason","rejection_detail",
    ]].reset_index(drop=True)
    quarantine_df.insert(0, "quarantine_id", range(1, len(quarantine_df) + 1))

    log.info(f"TRANSFORM  Fact rows: {len(clean_df):,}  |  Quarantine: {len(quarantine_df):,}")
    return clean_df, quarantine_df


def build_dim_date(con, start_year=2023, end_year=2026):
    """Pre-populates dim_date for the full range so calendar arithmetic
    never needs to touch the fact table."""
    log.info("LOAD      Populating dim_date...")
    dates = pd.date_range(start=f"{start_year}-01-01", end=f"{end_year}-12-31", freq="D")
    dim   = pd.DataFrame({
        "date_key":     dates.strftime("%Y%m%d").astype(int),
        "full_date":    dates.date,
        "year":         dates.year.astype("int16"),
        "quarter":      dates.quarter.astype("int8"),
        "month":        dates.month.astype("int8"),
        "month_name":   dates.month_name(),
        "week_of_year": dates.isocalendar().week.astype("int8"),
        "day_of_week":  dates.dayofweek.astype("int8"),
        "day_name":     dates.day_name(),
        "is_weekend":   dates.dayofweek >= 5,
    })
    con.execute("DELETE FROM dim_date")
    con.register("dim_date_stage", dim)
    con.execute("INSERT INTO dim_date SELECT * FROM dim_date_stage")
    log.info(f"LOAD      dim_date: {len(dim):,} rows")


def load(con, clean_df, quarantine_df, run_id, source_file, rows_read, rows_deduped):
    con.register("fact_stage",      clean_df)
    con.register("quarantine_stage", quarantine_df)

    log.info("LOAD      Inserting fact_transactions...")
    con.execute("""
        INSERT INTO fact_transactions
            (transaction_id, date_key, order_timestamp,
             channel_key, product_key, payment_key,
             customer_id, quantity, amount, status)
        SELECT
            transaction_id, date_key, order_timestamp,
            channel_key, product_key, payment_key,
            customer_id, quantity, amount, status
        FROM fact_stage
        ON CONFLICT (transaction_id) DO NOTHING
    """)
    rows_loaded = con.execute("SELECT COUNT(*) FROM fact_transactions").fetchone()[0]
    log.info(f"LOAD      fact_transactions: {rows_loaded:,} rows")

    log.info("LOAD      Inserting quarantine_transactions...")
    con.execute("""
        INSERT INTO quarantine_transactions (
            quarantine_id, raw_transaction_id, raw_timestamp, raw_channel,
            raw_product, raw_quantity, raw_amount, raw_payment,
            raw_customer_id, raw_status, rejection_reason, rejection_detail
        )
        SELECT
            quarantine_id, raw_transaction_id, raw_timestamp, raw_channel,
            raw_product, raw_quantity, raw_amount, raw_payment,
            raw_customer_id, raw_status, rejection_reason, rejection_detail
        FROM quarantine_stage
    """)
    rows_q = con.execute("SELECT COUNT(*) FROM quarantine_transactions").fetchone()[0]
    log.info(f"LOAD      quarantine_transactions: {rows_q:,} rows")

    con.execute("""
        UPDATE etl_run_log
        SET run_finished_at=?, rows_loaded=?, rows_quarantined=?, status='SUCCESS'
        WHERE run_id=?
    """, [datetime.now(), rows_loaded, rows_q, run_id])

    return rows_loaded, rows_q


def run_pipeline():
    started = datetime.now()
    log.info("ETL Pipeline — QT Holding Transactions")
    log.info(f"Started: {started.strftime('%Y-%m-%d %H:%M:%S')}")

    con = duckdb.connect(DB_PATH)

    with open(SCHEMA_SQL) as f:
        for stmt in f.read().split(";"):
            stmt = stmt.strip()
            if stmt:
                con.execute(stmt)

    run_id = con.execute("""
        INSERT INTO etl_run_log (run_started_at, source_file, rows_read, status)
        VALUES (?, ?, 0, 'RUNNING') RETURNING run_id
    """, [started, SOURCE_CSV]).fetchone()[0]

    try:
        raw_df    = extract(SOURCE_CSV)
        rows_read = len(raw_df)
        tagged_df = validate(raw_df)
        rows_deduped = rows_read - len(tagged_df)

        clean_df, quarantine_df = transform(tagged_df)
        build_dim_date(con)
        rows_loaded, rows_q = load(con, clean_df, quarantine_df,
                                   run_id, SOURCE_CSV, rows_read, rows_deduped)

        con.execute("UPDATE etl_run_log SET rows_read=?, rows_deduplicated=? WHERE run_id=?",
                    [rows_read, rows_deduped, run_id])

    except Exception as e:
        log.error(f"Pipeline failed: {e}")
        con.execute("UPDATE etl_run_log SET status='FAILED', error_message=? WHERE run_id=?",
                    [str(e)[:500], run_id])
        con.close()
        raise

    con.close()
    elapsed = (datetime.now() - started).total_seconds()

    log.info(f"Pipeline complete in {elapsed:.1f}s")
    log.info(f"  Rows read:         {rows_read:>10,}")
    log.info(f"  Rows deduplicated: {rows_deduped:>10,}")
    log.info(f"  Rows loaded:       {rows_loaded:>10,}")
    log.info(f"  Rows quarantined:  {rows_q:>10,}")
    log.info(f"  Yield rate:        {rows_loaded/rows_read*100:.2f}%")


if __name__ == "__main__":
    run_pipeline()