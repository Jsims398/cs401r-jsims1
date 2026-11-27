"""
NorthStar - build the Evidently drift baseline (Lab 6 Task 1).

Rebuilds the Lab 2 training feature set locally from the raw transaction file,
using the same logic as the Glue jobs:

  glue-scripts/transform.py        -> cast, drop null customer_id, median /
                                      'unknown' imputation, dedupe on
                                      transaction_id
  glue-scripts/feature_engineer.py -> observation window <= FEATURE_CUTOFF,
                                      one row per customer
                                      (pandas port: data/feature_engineering.py)

Writes ONLY the 11 features the endpoint receives, in FEATURE_COLUMNS order.
churn_label (target), churn_risk_score (Lab 3 recency baseline), customer_id
and loyalty_tier are not model inputs and are left out.

    py monitoring/build_baseline.py
    aws s3 cp monitoring/baseline/baseline.csv \
        s3://northstar-dev-data-<account>/monitoring/baseline/baseline.csv
"""

import argparse
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from data.feature_engineering import build_churn_feature_set  # noqa: E402

# Must match glue-scripts/feature_engineer.py and the 11 features the endpoint
# receives (models/churn/churn_model.py, monitoring/evidently_drift.py).
FEATURE_CUTOFF = "2026-04-01"
FEATURE_COLUMNS = [
    "days_since_last_purchase",
    "customer_tenure_days",
    "purchase_frequency_30d",
    "purchase_frequency_90d",
    "purchase_frequency_180d",
    "avg_order_value",
    "total_spend_90d",
    "total_lifetime_value",
    "avg_basket_size_6m",
    "category_diversity_score",
    "online_to_store_ratio",
]
NUMERIC_COLS = ["order_value", "num_items"]
STRING_COLS = ["transaction_id", "payment_method", "channel", "store_id",
               "product_category"]


def clean(raw: pd.DataFrame) -> pd.DataFrame:
    """Same steps as glue-scripts/transform.py."""
    df = raw.copy()
    df["purchase_date"] = pd.to_datetime(df["purchase_date"], errors="coerce")
    for c in NUMERIC_COLS:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df[df["customer_id"].notna()]
    for c in NUMERIC_COLS:
        med = df[c].median()
        df[c] = df[c].fillna(round(med) if c == "num_items" else med)
    for c in STRING_COLS:
        df[c] = df[c].fillna("unknown")
    df = (df.sort_values(["purchase_date", "order_value"], ascending=False)
            .drop_duplicates("transaction_id", keep="first"))
    return df[df["purchase_date"].notna()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default="northstar-raw-sample.csv")
    ap.add_argument("--out", default="monitoring/baseline/baseline.csv")
    args = ap.parse_args()

    tx = clean(pd.read_csv(args.raw))
    history = tx[tx["purchase_date"] <= pd.Timestamp(FEATURE_CUTOFF)]
    roster = history[["customer_id"]].drop_duplicates().reset_index(drop=True)

    features = build_churn_feature_set(roster, history, FEATURE_CUTOFF)
    out = features[FEATURE_COLUMNS].astype(float)

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    out.to_csv(args.out, index=False)
    print(f"wrote {args.out}: {len(out):,} customers x {out.shape[1]} features")
    print(out.describe().T[["mean", "50%", "min", "max"]].round(3).to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
