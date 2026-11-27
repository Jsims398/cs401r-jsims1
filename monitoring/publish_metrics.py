"""
NorthStar - publish model-layer and business-layer metrics to CloudWatch (Lab 6 Task 1).

Runs on YOUR LAPTOP after the Evidently processing job completes. It does not
run inside the job: installing Evidently pushes urllib3 past what botocore in
the sklearn container supports, so put_metric_data from inside is unreliable.

Model layer (from drift_violations.json):
  NorthStar/ChurnModel  DriftDetected        1 if any feature drifted, else 0
  NorthStar/ChurnModel  DriftViolationCount  number of drifted features
Business layer (from captured endpoint OUTPUT, all variants):
  NorthStar/ChurnModel  ChurnAlertVolume     predictions with score >= --alert-threshold
  NorthStar/ChurnModel  PredictionVolume     total captured predictions in the window
  NorthStar/ChurnModel  ChurnAlertVolumeChangePct  % vs prior 7-day average
                                             (only once history exists)
All metrics carry one dimension: EndpointName=<endpoint>.

Optional: --mlflow-app-arn logs the drift run to the "northstar-drift" experiment.

    py monitoring/publish_metrics.py --bucket northstar-dev-data-<account>
"""

import argparse
import datetime as dt
import json
import os
import sys

import boto3

NAMESPACE = "NorthStar/ChurnModel"


def latest_report_prefix(s3, bucket: str) -> str:
    """Newest monitoring/reports/<job>/ that contains drift_violations.json."""
    best = None
    pager = s3.get_paginator("list_objects_v2")
    for page in pager.paginate(Bucket=bucket, Prefix="monitoring/reports/"):
        for o in page.get("Contents", []):
            if o["Key"].endswith("drift_violations.json"):
                if best is None or o["LastModified"] > best["LastModified"]:
                    best = o
    if best is None:
        sys.exit(f"FATAL: no drift_violations.json under s3://{bucket}/monitoring/reports/. "
                 "Has a drift job completed?")
    return best["Key"].rsplit("/", 1)[0] + "/"


def download_reports(s3, bucket: str, prefix: str, out_dir: str) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    for name in ("drift_violations.json", "drift_report.json", "drift_report.html"):
        try:
            s3.download_file(bucket, prefix + name, os.path.join(out_dir, name))
            print(f"downloaded s3://{bucket}/{prefix}{name}")
        except Exception as exc:
            print(f"  (skip {name}: {exc})")
    with open(os.path.join(out_dir, "drift_violations.json")) as fh:
        return json.load(fh)


def churn_alert_volume(s3, bucket: str, endpoint: str, hours: int,
                       threshold: float) -> tuple[int, int]:
    """Count captured predictions (all variants) in the last `hours` hours."""
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    total = alerts = 0
    pager = s3.get_paginator("list_objects_v2")
    for page in pager.paginate(Bucket=bucket, Prefix=f"datacapture/{endpoint}/"):
        for o in page.get("Contents", []):
            if o["LastModified"] < since or not o["Key"].endswith(".jsonl"):
                continue
            body = s3.get_object(Bucket=bucket, Key=o["Key"])["Body"].read()
            for line in body.decode().splitlines():
                try:
                    out = json.loads(line)["captureData"]["endpointOutput"]["data"]
                except (json.JSONDecodeError, KeyError):
                    continue
                for tok in out.replace("\n", ",").split(","):
                    tok = tok.strip()
                    if not tok:
                        continue
                    try:
                        score = float(tok)
                    except ValueError:
                        continue
                    total += 1
                    alerts += score >= threshold
    return alerts, total


def seven_day_change_pct(cw, endpoint: str, today: float) -> float | None:
    """% change of today's ChurnAlertVolume vs the average of the prior 7 days.

    CloudWatch metric math has no moving average, so the comparison the
    business-layer alarm needs is computed here from the metric's own history.
    Returns None when there is no prior history (first run) - nothing is
    published and the alarm treats missing data as not breaching.
    """
    now = dt.datetime.now(dt.timezone.utc)
    resp = cw.get_metric_statistics(
        Namespace=NAMESPACE, MetricName="ChurnAlertVolume",
        Dimensions=[{"Name": "EndpointName", "Value": endpoint}],
        StartTime=now - dt.timedelta(days=8), EndTime=now - dt.timedelta(days=1),
        Period=86400, Statistics=["Maximum"])
    prior = [p["Maximum"] for p in resp["Datapoints"]]
    if not prior or sum(prior) == 0:
        return None
    avg = sum(prior) / len(prior)
    return (today - avg) / avg * 100.0


def log_to_mlflow(app_arn: str, job: str, s: dict, report_dir: str) -> None:
    import mlflow
    mlflow.set_tracking_uri(app_arn)
    mlflow.set_experiment("northstar-drift")
    with mlflow.start_run(run_name=f"drift-{job}"):
        mlflow.log_params({"baseline_records": s["baseline_records"],
                           "captured_records": s["captured_records"],
                           "variant": "champion"})
        for feat, d in s["per_feature"].items():
            mlflow.log_metric(f"{d['method']}_{feat}", d["value"])
        mlflow.log_metric("violation_count", s["violation_count"])
        html = os.path.join(report_dir, "drift_report.html")
        if os.path.exists(html):
            mlflow.log_artifact(html)
    print("logged drift run to MLflow experiment northstar-drift")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bucket", required=True)
    ap.add_argument("--endpoint", default="northstar-churn-prod")
    ap.add_argument("--region", default="us-east-1")
    ap.add_argument("--report-prefix", default=None,
                    help="monitoring/reports/<job>/ ; default: newest one")
    ap.add_argument("--out-dir", default="monitoring/reports")
    ap.add_argument("--alert-threshold", type=float, default=0.5,
                    help="Score at/above which a customer counts as a churn alert.")
    ap.add_argument("--window-hours", type=int, default=24)
    ap.add_argument("--mlflow-app-arn", default=None)
    args = ap.parse_args()

    s3 = boto3.client("s3", region_name=args.region)
    cw = boto3.client("cloudwatch", region_name=args.region)

    prefix = args.report_prefix or latest_report_prefix(s3, args.bucket)
    s = download_reports(s3, args.bucket, prefix, args.out_dir)
    if s.get("underpowered_window"):
        print(f"WARNING: underpowered window ({s['captured_records']} records). "
              "Publishing anyway, but do not trust this drift result.")

    alerts, total = churn_alert_volume(s3, args.bucket, args.endpoint,
                                       args.window_hours, args.alert_threshold)

    now = dt.datetime.now(dt.timezone.utc)
    dims = [{"Name": "EndpointName", "Value": args.endpoint}]
    data = [
        {"MetricName": "DriftDetected", "Value": 1.0 if s["drift_detected"] else 0.0},
        {"MetricName": "DriftViolationCount", "Value": float(s["violation_count"])},
        {"MetricName": "ChurnAlertVolume", "Value": float(alerts)},
        {"MetricName": "PredictionVolume", "Value": float(total)},
    ]
    for d in data:
        d.update({"Dimensions": dims, "Timestamp": now, "Unit": "Count"})
    pct = seven_day_change_pct(cw, args.endpoint, float(alerts))
    if pct is None:
        print("ChurnAlertVolumeChangePct: no prior 7-day history yet - not published")
    else:
        data.append({"MetricName": "ChurnAlertVolumeChangePct", "Value": pct,
                     "Dimensions": dims, "Timestamp": now, "Unit": "Percent"})
    cw.put_metric_data(Namespace=NAMESPACE, MetricData=data)

    print(f"\npublished to {NAMESPACE} (EndpointName={args.endpoint}) at {now:%Y-%m-%dT%H:%M:%SZ}")
    for d in data:
        print(f"  {d['MetricName']:<22} {d['Value']:g}")

    if args.mlflow_app_arn:
        job = prefix.rstrip("/").rsplit("/", 1)[-1]
        log_to_mlflow(args.mlflow_app_arn, job, s, args.out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
