"""Lab 7 Task 4 counterfactual: what today's recency rule catches, measured on northstar-raw-sample.csv.

Label definition mirrors glue-scripts/feature_engineer.py: features use purchases on or before
FEATURE_CUTOFF (2026-04-01); churn = no purchase in the 90-day holdout (2026-04-01, 2026-06-30].
Usage: python counterfactual_recency_rule.py <path-to-northstar-raw-sample.csv>
"""
import sys
import pandas as pd

df = pd.read_csv(sys.argv[1])
df["purchase_date"] = pd.to_datetime(df.purchase_date, format="mixed")
T, S = pd.Timestamp("2026-04-01"), pd.Timestamp("2026-06-30")
hist = df[df.purchase_date <= T]
hold = df[(df.purchase_date > T) & (df.purchase_date <= S)]
recency = (T - hist.groupby("customer_id").purchase_date.max()).dt.days
y = pd.Series((~recency.index.isin(hold.customer_id.unique())).astype(int), index=recency.index)
n = len(recency)
print(f"rows {len(df)}  customers with history {n}  90-day churn rate {y.mean():.4f}  churners {y.sum()}")
for d in (30, 60, 90):
    m = recency > d
    print(f"rule days_since_last_purchase > {d}: flags {m.sum()} ({m.mean():.1%}), "
          f"catches {y[m].sum()} churners = recall {y[m].sum()/y.sum():.4f}, precision {y[m].mean():.4f}")
k = round(0.10 * n)
top = recency.sort_values(ascending=False).index[:k]
print(f"top 10% by recency (n={k}): recall {y[top].sum()/y.sum():.4f}, precision {y[top].mean():.4f}, "
      f"ceiling at this base rate {min(1, 0.10/y.mean()):.4f}")
