"""
NorthStar - generate a realistic inference window for drift analysis (Lab 6).

Builds features for real customers as of a LATER date than the training cutoff
(default 2026-06-30, one quarter after FEATURE_CUTOFF 2026-04-01), then invokes
the endpoint ONE ROW PER REQUEST so data capture records one row per prediction.

Why not replay sample.csv or the baseline?
  * sample.csv is one row - the drift job drops duplicate payloads (trap 13).
  * Replaying the baseline would compare the training set against itself.
  * Features at a later date are what production traffic would actually be.

Why one row per request?
  A multi-row payload is captured as ONE string, so 200 batched predictions
  become one row in the comparison window.

Routing: requests are NOT pinned to a variant, so the 90/10 split applies.
To land >= 500 rows in the champion window, send ~700+.

    py monitoring/send_traffic.py --n 800
"""

import argparse
import os
import sys
import time

import boto3
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from build_baseline import FEATURE_COLUMNS, clean  # noqa: E402
from data.feature_engineering import build_churn_feature_set  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default="northstar-raw-sample.csv")
    ap.add_argument("--as-of", default="2026-06-30",
                    help="Feature date for the 'production' window.")
    ap.add_argument("--n", type=int, default=800, help="Requests to send.")
    ap.add_argument("--endpoint", default="northstar-churn-prod")
    ap.add_argument("--region", default="us-east-1")
    ap.add_argument("--seed", type=int, default=6)
    args = ap.parse_args()

    tx = clean(pd.read_csv(args.raw))
    history = tx[tx["purchase_date"] <= pd.Timestamp(args.as_of)]
    roster = history[["customer_id"]].drop_duplicates().reset_index(drop=True)
    feats = build_churn_feature_set(roster, history, args.as_of)[FEATURE_COLUMNS]
    feats = feats.astype(float).sample(n=min(args.n, len(feats)),
                                       random_state=args.seed)
    print(f"sending {len(feats)} single-row requests to {args.endpoint} "
          f"(features as of {args.as_of})")

    rt = boto3.client("sagemaker-runtime", region_name=args.region)
    variants, errors, t0 = {}, 0, time.time()
    for i, row in enumerate(feats.itertuples(index=False), 1):
        body = ",".join(repr(float(v)) for v in row)
        try:
            resp = rt.invoke_endpoint(EndpointName=args.endpoint,
                                      ContentType="text/csv", Body=body)
            v = resp.get("InvokedProductionVariant", "?")
            variants[v] = variants.get(v, 0) + 1
        except Exception as exc:  # keep going; count failures
            errors += 1
            if errors <= 3:
                print(f"  request {i} failed: {exc}")
        if i % 100 == 0:
            print(f"  {i}/{len(feats)}  {variants}  errors={errors}  "
                  f"{time.time() - t0:.0f}s")

    print(f"done: {variants} errors={errors}")
    print("Capture is written asynchronously - wait a few minutes, then:\n"
          "  aws s3 ls s3://$B/datacapture/$EP/champion/ --recursive | wc -l")
    return 0 if errors == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
