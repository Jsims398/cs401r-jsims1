# NorthStar Churn Model — Alert Architecture (Lab 6 Task 3)

Implemented as code in [alarms.tf](alarms.tf). Every alarm name contains `northstar` so the evidence capture and `scripts/teardown-lab6.sh` can find it.

## Severity tiers and escalation

| Tier | Meaning | Escalation action | Channel (SNS topic) | Ack SLA |
|---|---|---|---|---|
| **P1** | Customers or downstream systems are affected now; SLO budget burning fast | **Wake on-call ML engineer + page the engineering manager** | `northstar-alerts-p1` → PagerDuty high-urgency (on-call + manager escalation policy) | 5 min |
| **P2** | Serious degradation or business impact building; not yet an outage | **Page on-call ML engineer** (business hours and after hours) | `northstar-alerts-p2` → PagerDuty low-urgency (on-call only) | 30 min |
| **P3** | Needs attention this business day; system is still serving correctly | **Post to Slack `#northstar-ml-alerts` + open Jira ticket** | `northstar-alerts-p3` → AWS Chatbot (Slack) + Jira automation | Next business day |
| **P4** | Trend or hygiene issue; no user impact | **Open Jira ticket only** | `northstar-alerts-p4` → Jira automation | Next sprint planning |

SNS topics are created empty in this lab. Subscriptions (PagerDuty, Chatbot, Jira) are attached in the production account, so no personal contact data lives in the repo.

## Alerts

`ModelLatency` thresholds are in **microseconds**. `CPUUtilization` is a per-core sum (0–200% on the 2-vCPU instances), so "CPU > 80%" is read as **80% of the whole machine = `160`**. Nothing on CPU or latency evaluates over a single period: the first CPU datapoint after `InService` read 1,101%, and a cold start runs about 24,000 µs, so a 1-period alarm would fire on our own deploys.

| # | Alarm | Layer | Signal | Threshold (raw units) | Window | Tier |
|---|---|---|---|---|---|---|
| 1 | `northstar-p1-endpoint-5xx-errors` | Application | `AWS/SageMaker Invocation5XXErrors` (champion), Sum | > 5 / min | 3 × 1 min | **P1** |
| 2 | `northstar-p1-latency-p95-critical` | Application | `AWS/SageMaker ModelLatency` p95 (champion) | > `500000` µs (500 ms) | 5 × 1 min | **P1** |
| 3 | `northstar-p2-latency-p95-high` | Application | `AWS/SageMaker ModelLatency` p95 (champion) | > `200000` µs (200 ms) | 3 × 5 min | **P2** |
| 4 | `northstar-p2-churn-alert-volume-drop` | Business | `NorthStar/ChurnModel ChurnAlertVolumeChangePct` | < −30% vs 7-day avg | 1 × 1 h | **P2** |
| 5 | `northstar-p3-drift-detected` | Model | `NorthStar/ChurnModel DriftDetected` (Evidently PSI/KS) | ≥ 1 | 1 × 1 h | **P3** |
| 6 | `northstar-p3-endpoint-cpu-high` | Infrastructure | `/aws/sagemaker/Endpoints CPUUtilization` (champion) | > `160` (80% of 2 vCPU) | 3 × 5 min | **P3** |
| 7 | `northstar-p3-glue-job-failed` | Pipeline | EventBridge `Glue Job State Change` → `FAILED`/`ERROR`/`TIMEOUT`, alarmed via `AWS/Events TriggeredRules` | ≥ 1 | 1 × 5 min | **P3** |
| 8 | `northstar-p4-endpoint-memory-high` | Infrastructure | `/aws/sagemaker/Endpoints MemoryUtilization` (champion) | > 85% | 3 × 5 min | **P4** |
| 9 | `northstar-p4-endpoint-4xx-errors` | Application | `AWS/SageMaker Invocation4XXErrors` (champion), Sum | > 10 / 5 min | 2 × 5 min | **P4** |
| — | `northstar-churn-rollback-latency` | Application | canary p95 `ModelLatency` | > `200000` µs | 2 × 1 min | P2 (auto-rollback trigger; created by `canary_deploy_realtime.py`) |

Distribution: 2 × P1, 2 × P2 (+ rollback), 3 × P3, 2 × P4. Paging alerts (P1/P2) are reserved for customer-visible failures and business impact. Model-quality and pipeline signals are P3 because a 90-day churn label means drift is never a minutes-scale emergency.

**Design notes**
- **Glue failures alarm on the state-change event, not `numFailedTasks`.** A driver-side failure, such as an S3 `AccessDenied`, reports `numFailedTasks = 0`.
- **Drift is a metric we publish from a laptop, not from the job.** The Evidently container upgrades `urllib3` past what its `botocore` supports. `monitoring/publish_metrics.py` reads `drift_violations.json` and calls `put_metric_data`.
- **The volume-drop comparison is computed in the publisher.** CloudWatch metric math has no 7-day moving average, so the publisher computes `ChurnAlertVolumeChangePct` from the metric's own history.
- **Observer vs executor identity.** `northstar-dev-ModelMonitor` is the *observer*: read-only, used by humans and automation that watch these alarms. `northstar-dev-ModelMonitorExecution` is the *executor*: the drift job runs as it, and it is the only identity that can write `monitoring/` reports or pull the processing image. The drift job is never given the observer role, and the observer never gets write access.
- `treat_missing_data = notBreaching` everywhere. The lab endpoint is not always live, and a deleted endpoint should not page anyone. In production, the P1 5xx alarm would pair with an `Invocations` heartbeat alarm (missing = breaching) to catch total silence.

## Suppression rules

### S1 — Scheduled retraining window (alert storm: drift + volume)
- **Condition:** the weekly retraining/backfill window, **Sunday 02:00–06:00 UTC**, or any time the SageMaker Pipeline `northstar-churn-pipeline` is `Executing`. Glue backfills re-run feature jobs and the endpoint is re-scored on a new model, so drift and churn-volume metrics swing by design.
- **Suppresses:** `northstar-p3-drift-detected`, `northstar-p2-churn-alert-volume-drop`.
- **Does not suppress:** P1 alarms and `northstar-p3-glue-job-failed`. A failed retraining job is exactly what must still alert.
- **Mechanism:** the pipeline's first step disables alarm actions and its final step (or a 6 h EventBridge Scheduler fallback) re-enables them:
  ```bash
  aws cloudwatch disable-alarm-actions --alarm-names northstar-p3-drift-detected northstar-p2-churn-alert-volume-drop
  aws cloudwatch enable-alarm-actions  --alarm-names northstar-p3-drift-detected northstar-p2-churn-alert-volume-drop
  ```
  The alarms still change state during the window (visible on the dashboard). Only notifications are held.

### S2 — Deployment window (cold-start storm)
- **Condition:** the 15 minutes after any `UpdateEndpoint` on `northstar-churn-prod`. Cold-start latency is about 24,000 µs, the first CPU datapoint is junk, and the canary's split-check traffic arrives in a burst.
- **Suppresses:** `northstar-p2-latency-p95-high`, `northstar-p3-endpoint-cpu-high`, `northstar-p4-endpoint-memory-high`.
- **Does not suppress:** `northstar-p1-latency-p95-critical`, `northstar-p1-endpoint-5xx-errors`, `northstar-churn-rollback-latency`. A bad deploy must still page and still roll back.

### S3 — Upstream outage dedup
- **Condition:** `northstar-p1-endpoint-5xx-errors` is in `ALARM`.
- **Suppresses notifications from:** `northstar-p2-latency-p95-high`, `northstar-p2-churn-alert-volume-drop`, `northstar-p4-endpoint-4xx-errors`. These are symptoms of the same outage, and the P1 page already has the on-call engaged.
- **Mechanism (production):** CloudWatch composite alarm with `ActionsSuppressor = northstar-p1-endpoint-5xx-errors`. This is not deployed in the lab because a composite alarm blocks deleting its child alarms and would break `teardown-lab6.sh`.
