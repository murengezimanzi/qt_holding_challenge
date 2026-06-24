"""
Generates a synthetic transaction dataset that mirrors the statistical
properties of the original QTH source file.

I profiled the source (4,186 rows) to extract amount distribution,
channel/product/status mixes, day-of-week seasonality, and dirty-data
rates, then reproduced all of them at 1M+ scale using vectorised NumPy
so it runs in under a minute on a standard laptop.

The output CSV can be dropped straight into the ETL pipeline.
"""

import os
import numpy as np
import pandas as pd
from datetime import datetime, timedelta

RNG = np.random.default_rng(seed=42)

N = 1_100_000
DUPLICATE_RATE = 0.008

START_DATE = datetime(2024, 1, 1)
END_DATE   = datetime(2025, 12, 31, 23, 59, 59)

# Distributions derived from profiling the source file
CHANNELS = {
    "Web":                 0.508,
    "Mobile App":          0.363,
    "Partner Marketplace": 0.129,
}

# Raw label variants per channel — mirrors the casing mess in the source
CHANNEL_VARIANTS = {
    "Web":                 ["Web", "web", "WEB"],
    "Mobile App":          ["Mobile App", "mobile app", "App"],
    "Partner Marketplace": ["Partner Marketplace", "partner marketplace", "Partner"],
}
CHANNEL_VARIANT_WEIGHTS = {
    "Web":                 [0.34, 0.33, 0.33],
    "Mobile App":          [0.34, 0.33, 0.33],
    "Partner Marketplace": [0.40, 0.35, 0.25],
}

PRODUCT_CATEGORIES = {
    "Electronics": 0.250,
    "Apparel":     0.231,
    "Home":        0.220,
    "Grocery":     0.197,
    "Beauty":      0.102,
}

STATUSES = {
    "completed": 0.856,
    "refunded":  0.078,
    "failed":    0.066,
}

PAYMENT_METHODS = {
    "Wallet":      0.348,
    "BankTransfer":0.331,
    "Card":        0.321,
}

QUANTITY_VALUES  = [1, 2, 3, 4]
QUANTITY_WEIGHTS = [0.5927, 0.2504, 0.0996, 0.0573]

# Log-normal fit on source valid amounts (mu and sigma of log(amount))
AMOUNT_MU    = 4.2416
AMOUNT_SIGMA = 0.8385
AMOUNT_MIN   = 5.0

# Saturday = 20.7%, Sunday = 15.9% — real weekend spike from source
DOW_WEIGHTS = [0.1252, 0.1219, 0.1348, 0.1245, 0.1269, 0.2075, 0.1591]

# Dirty-data rates match what I measured in the source file
DIRTY_RATES = {
    "null_timestamp":     0.0014,
    "sentinel_timestamp": 0.0014,
    "future_timestamp":   0.0014,
    "null_channel":       0.0053,
    "null_product":       0.0036,
    "null_amount":        0.0108,
    "negative_amount":    0.0031,
    "zero_amount":        0.0012,
}


def vchoice(options, weights, size):
    """Weighted random choice, vectorised."""
    probs = np.array(weights, dtype=float)
    probs /= probs.sum()
    return np.array(options)[RNG.choice(len(options), size=size, p=probs)]


def generate_transaction_ids(n):
    return np.array([f"T{str(i).zfill(7)}" for i in range(100000, 100000 + n)])


def generate_timestamps(n):
    """
    Samples dates weighted by day-of-week so Saturday and Sunday are
    proportionally busier, then adds a random second offset within the day.
    """
    total_days = (END_DATE - START_DATE).days + 1
    date_range = [START_DATE + timedelta(days=d) for d in range(total_days)]

    day_weights = np.array([DOW_WEIGHTS[d.weekday()] for d in date_range], dtype=float)
    day_weights /= day_weights.sum()

    chosen_indices = RNG.choice(total_days, size=n, p=day_weights)
    chosen_days    = [date_range[i] for i in chosen_indices]
    random_seconds = RNG.integers(0, 86400, size=n)

    return np.array([
        d + timedelta(seconds=int(s))
        for d, s in zip(chosen_days, random_seconds)
    ], dtype="datetime64[s]")


def generate_channels(n):
    """
    First picks the normalised channel, then samples a raw label variant
    so the output has the same casing inconsistencies as the source.
    """
    norm = vchoice(list(CHANNELS.keys()), list(CHANNELS.values()), n)
    raw  = np.empty(n, dtype=object)
    for ch in CHANNELS:
        mask = norm == ch
        if mask.sum() > 0:
            raw[mask] = vchoice(CHANNEL_VARIANTS[ch], CHANNEL_VARIANT_WEIGHTS[ch], mask.sum())
    return raw


def generate_amounts(n):
    """Log-normal draw, floored at AMOUNT_MIN, rounded to 2 dp."""
    raw = RNG.lognormal(mean=AMOUNT_MU, sigma=AMOUNT_SIGMA, size=n)
    return np.round(np.clip(raw, AMOUNT_MIN, None), 2)


def build_clean_df(n):
    print(f"  Generating {n:,} rows...")
    return pd.DataFrame({
        "transaction_id":   generate_transaction_ids(n),
        "order_timestamp":  generate_timestamps(n),
        "channel":          generate_channels(n),
        "product_category": vchoice(list(PRODUCT_CATEGORIES.keys()), list(PRODUCT_CATEGORIES.values()), n),
        "quantity":         vchoice(QUANTITY_VALUES, QUANTITY_WEIGHTS, n).astype(int),
        "amount":           generate_amounts(n),
        "payment_method":   vchoice(list(PAYMENT_METHODS.keys()), list(PAYMENT_METHODS.values()), n),
        "customer_id":      np.array([f"C{c}" for c in RNG.integers(1000, 4000, size=n)]),
        "status":           vchoice(list(STATUSES.keys()), list(STATUSES.values()), n),
    })


def inject_dirty_data(df):
    """
    Injects the same data quality issues I found in the source file,
    at the same proportional rates. Issues are placed on non-overlapping
    rows where possible so they don't pile up unrealistically.
    """
    n  = len(df)
    df = df.copy()

    def pick(rate, exclude=None):
        count = max(1, int(n * rate))
        pool  = np.where(~exclude)[0] if exclude is not None else np.arange(n)
        return RNG.choice(pool, size=min(count, len(pool)), replace=False)

    used = np.zeros(n, dtype=bool)

    idx = pick(DIRTY_RATES["null_timestamp"], used)
    df.loc[idx, "order_timestamp"] = pd.NaT
    used[idx] = True

    df["order_timestamp"] = df["order_timestamp"].astype(object)
    idx = pick(DIRTY_RATES["sentinel_timestamp"], used)
    df.loc[idx, "order_timestamp"] = "2026-13-01 99:99"
    used[idx] = True

    idx = pick(DIRTY_RATES["future_timestamp"], used)
    df.loc[idx, "order_timestamp"] = "2099-01-01 12:00:00"
    used[idx] = True

    df.loc[pick(DIRTY_RATES["null_channel"]),  "channel"]          = np.nan
    df.loc[pick(DIRTY_RATES["null_product"]),  "product_category"] = np.nan

    amt_used = np.zeros(n, dtype=bool)
    idx = pick(DIRTY_RATES["null_amount"], amt_used)
    df.loc[idx, "amount"] = np.nan
    amt_used[idx] = True

    # Negative amounts on completed records mirrors the anomaly in the source
    completed = (df["status"] == "completed") & ~amt_used
    idx = pick(DIRTY_RATES["negative_amount"], ~completed)
    df.loc[idx, "amount"] = -np.abs(df.loc[idx, "amount"])
    amt_used[idx] = True

    df.loc[pick(DIRTY_RATES["zero_amount"], amt_used), "amount"] = 0.0

    return df


def inject_duplicates(df):
    """Appends ~0.8% duplicate rows and shuffles the whole frame."""
    dupes = df.sample(n=int(len(df) * DUPLICATE_RATE), random_state=42)
    return pd.concat([df, dupes], ignore_index=True).sample(frac=1, random_state=42).reset_index(drop=True)


def main():
    output_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "synthetic_transactions.csv")

    print("Synthetic Transaction Data Generator")
    print("=====================================")

    print("\n[1/4] Building clean base dataset...")
    df = build_clean_df(N)

    print("[2/4] Injecting data quality issues...")
    df = inject_dirty_data(df)

    print("[3/4] Injecting duplicate rows...")
    df = inject_duplicates(df)
    print(f"      Final shape: {df.shape[0]:,} rows x {df.shape[1]} columns")

    print("[4/4] Writing to CSV...")
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    df.to_csv(output_path, index=False)
    size_mb = os.path.getsize(output_path) / (1024 * 1024)
    print(f"      Saved: {output_path} ({size_mb:.1f} MB)")

    print("\nDone.\n")

    # Quick validation
    ts = pd.to_datetime(df["order_timestamp"], errors="coerce")
    clean = df[ts.notna() & (ts < pd.Timestamp("2027-01-01"))]
    amt   = pd.to_numeric(df["amount"], errors="coerce")
    print(f"Rows:              {len(df):>12,}")
    print(f"Duplicates:        {df.duplicated().sum():>12,}")
    print(f"Null timestamps:   {df['order_timestamp'].isna().sum():>12,}")
    print(f"Null amounts:      {df['amount'].isna().sum():>12,}")
    print(f"Negative amounts:  {(amt < 0).sum():>12,}")
    print(f"Zero amounts:      {(amt == 0).sum():>12,}")
    print(f"Amount mean:       ${amt[amt > 0].mean():>11.2f}")
    print(f"Date range:        {ts[ts.notna() & (ts < pd.Timestamp('2027-01-01'))].min().date()} → {ts[ts.notna() & (ts < pd.Timestamp('2027-01-01'))].max().date()}")


if __name__ == "__main__":
    main()