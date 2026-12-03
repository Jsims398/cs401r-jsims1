# NorthStar Churn Model — Monitoring, SLOs & Runbooks (Lab 6)

## Task 1 notes — What the drift job compares

- **Baseline:** `monitoring/baseline/baseline.csv`, made by `monitoring/build_baseline.py`.The same customers the model was trained on in Lab 2 with the same cleaning and feature logic as the Glue. The 11,161 customers and the 11 features the endpoint actually receives. 
- **What we compare it against:** it uses the requests the best model received, one customer per request. `monitoring/send_traffic.py` sent customers with features of 2026-06-30, three months after training ended, to mimic real production traffic.
- **Why champion and not canary:** champion gets 90% of the traffic, so gets to 500+ records quickly. At 10% traffic, a canary would need about 5,000 requests that many. The Canary's health will be checked by the rollback latency alarm instead.
- **Duplicate requests are removed.** The deploy script sends the same `sample.csv` row 200 times to check the traffic split. Those copies would look like fake drift, so `load_capture` drops identical messages before comparing.
- **Model artifact note:** the approved model pointed to a file in the S3 bucket that was deleted after Lab 2. I restored it from my local Lab 3 model (`model/model.tar.gz`, same 11 features, Recall@10% = 0.32). I re-saved it with XGBoost 1.7 and named it `xgboost-model` so the SageMaker could use it.
- **What it found:** 727 records, `underpowered_window: false`. Drift was flagged on `total_spend_90d` and `category_diversity_score` (both KS tests). The three PSI features did not drift.

---

## Task 2 — Drift Detection

### 2.1 Drift types most likely for NorthStar

Most to least likely for the churn model:

1. **Data drift: most likely, time series data.** Based on shopping behavior over the last 30, 90 or 180 days. So anything that changes how people shop changes the model's inputs right away:
   - **Deals or increased purchase days:** `purchase_frequency_30d` goes up and `avg_order_value` goes down (cheaper discounted baskets) for 4–6 weeks. Then in January, `days_since_last_purchase` jumps for everyone who only came for the holiday sale. The model was trained on a whole year, but each prediction only looks at a short window.
   - **Catalog changes:** adding or removing product categories changes `category_diversity_score`. A new category lets active customers score higher even though they aren't any more loyal.
   - **Shopping channel changes:** online deals or closing stores changes `online_to_store_ratio`.
   - **The economy:** `avg_order_value` and `total_spend_90d` drop for all customers at once. That's everyone spending less, not a sign that people are leaving. 
2. **Concept drift: likely, but slow** New competitor nearby could pull away even frequent shoppers. Holiday shoppers are a good example: they buy a lot in December, so they look loyal, but many of them never come back in Q1. 
3. **Model degradation or something breaks.** For example, an old model left running past when it should be retrained. This is less likely because Lab 4's CI tests check the feature logic, but it would do the most damage, so the 4xx and input alarms watch for it.

### 2.2 Statistical tests per feature

**Baseline:** the Lab 2 training data. It fixed for each model version and gets rebuilt when a new model is promoted.
**Comparison:** the last 24 hours of champion requests, with at least 500 unique records. With fewer than that, the job marks the result `underpowered_window: true` and we don't alert on it, because small samples create fake drift.
**How often:** one job per day (`ml.t3.medium`, about 2 minutes, about $0.002).

This table is exactly what `DRIFT_PLAN` in [monitoring/evidently_drift.py](../monitoring/evidently_drift.py) uses.

| Feature | Test | Threshold | Drift when | Why this test |
|---|---|---|---|---|
| `days_since_last_purchase` | **PSI** | **0.2** | value **> 0.2** | The model's strongest signal. Values range 0–365 and most customers bought recently. PSI compares the data in buckets, so it clearly shows the January "everyone stopped buying" shift. 0.2 is the standard PSI cutoff for real drift. |
| `purchase_frequency_30d` | **PSI** | **0.2** | value **> 0.2** | A small count (usually 0–3) with lots of repeated values. KS doesn't work well on data like that, but PSI handles counts fine. This is the feature promotions affect most. |
| `avg_order_value` | **PSI** | **0.2** | value **> 0.2** | Dollar amounts with a few huge orders. PSI isn't thrown off by a few big orders but still catches everyone's basket getting smaller (sales, bad economy). |
| `total_spend_90d` | **KS** | **0.05** | p-value **< 0.05** | Continuous dollar amounts. KS compares the whole shape of the distribution, so it catches changes in the middle that PSI's buckets might miss. |
| `category_diversity_score` | **KS** | **0.05** | p-value **< 0.05** | Only takes values like 1/8, 2/8, and so on. I picked KS as a sensitive early warning for catalog changes. *Known limitation:* with an 11k-row baseline, KS is so sensitive it flags tiny changes that don't matter. If it keeps firing while the PSI features stay quiet, the plan is to switch it to PSI 0.2 (or JSD 0.1). |

**The two tests point opposite ways.** PSI is a distance, so a bigger number means more drift. KS (in Evidently) gives a p-value, so a *smaller* number means more drift. `drift_direction()` uses `>` for PSI and `<` for KS, and throws an error for any unknown test instead of guessing. I checked it against the handout's example table: no shift gives no drift on both tests, and a big shift gives drift on both.

**What happens when drift is found:** any drifted feature sets `DriftDetected = 1`, which fires `northstar-p3-drift-detected` (P3). If 3 or more of the 5 features drift two days in a row, it gets bumped to P2: page the on-call engineer and start Runbook A.

### 2.3 Concept drift detection without labels

We only find out if a customer actually churned 90 days after the prediction. So in the meantime we watch faster signals that hint at concept drift:

| Proxy | What it measures | Lag | Alert rule |
|---|---|---|---|
| **1. Top 10% early repurchase rate** (main one) | Of the customers the model ranked as the top 10% most likely to churn, what share buy **anything within 30 days**? Compare that to the same rate during training. | **30 days** | Rate is more than 1.5× the training rate for 2 weeks in a row → P3 + review prediction quality. |
| **2. Retention offer redemption rate** | Share of top-10% customers who use the retention offer we sent them. | **7–14 days** | Drops more than 30% vs. the last 8-week average → P3. |
| **3. Prediction score distribution** | PSI on the model's output scores vs. the scores on the training validation set. | **~0 (same day)** | PSI > 0.2 → P3 (early warning only). |

**Why these work:**
- **Proxy 1** is the closest thing to the real label. If the model is right about who's leaving, the people it's most sure about should rarely come back and buy. If more and more of them do buy, the model's idea of "about to churn" is off, and that's concept drift. We see it after about 30 days instead of 90.
- **Proxy 2** is faster, but it also depends on how good the offer is, which marketing changes on their own. So it's a supporting signal, not something to act on by itself.
- **Proxy 3** is instant, but scores can shift just because the inputs shifted. The useful case is when scores shift **but** the input features in 2.2 don't. That points to a model problem, not just different customers.
- When the 90-day labels finally come in, the weekly Recall@10% check (Prediction Quality SLO) confirms or clears what the proxies suggested.

---

## Task 4 — SLO Design

Measured over a **rolling 30 days** (43,200 minutes). For the request-based budgets I assume about **1,000,000 predictions a month** (around 33k a day: rescoring active customers daily, plus real-time scoring at checkout and in the app).

| SLO | Target | SLI (Good Events / Total Events) | Error Budget | Deployment Freeze Trigger |
|---|---|---|---|---|
| **Availability** | 99.5% | Successful predictions (non-5XX) / total requests | **0.5% = 216 min/month** of full downtime, or **5,000 failed requests/month** at 1M requests | Stop all non-emergency deploys if **50% or more of the budget (108 min or 2,500 failures) is used before day 15**, or if **75% (162 min / 3,750 failures) is used at any point**. The freeze ends when the rolling 30-day usage drops below 50%. |
| **Latency (p95)** | **< 20 ms** (`ModelLatency` ≤ `20000` µs) | Requests finishing in < 20 ms (`20000` µs) / total requests | **5% of requests = 50,000 slow requests/month** (p95 means 5% are allowed to be over 20 ms). Every deploy's cold start uses some of this (~24,000 µs on its first requests). | Freeze when **75% or more of the budget (37,500 slow requests) is used**, or when **2 deploys in a row each use more than 10% of the budget (5,000 slow requests) in their first hour**. The freeze covers model and infrastructure deploys; config-only changes are still OK. |
| **Prediction Quality** | Recall@10% ≥ 0.25 on weekly sample | Weekly samples with Recall@10% ≥ 0.25 / total weekly samples (using customers whose 90-day window ended that week) | **1 failing week per rolling 4 weeks** (75% of weeks must pass; about 1 week a month) | **Any single week below 0.25** → no new model promotions (Lab 4 gate locked) until a retrained model passes. **2 failing weeks in any 4** (budget used up) → also freeze feature pipeline changes and open a retraining incident. |
| **Fairness** | Recall gap across loyalty tiers ≤ 10pp | Weeks where (best tier's recall − worst tier's recall) ≤ 10pp / total weeks | **1 bad week per rolling 13 weeks** (about 0.3 weeks a month; 92% of weeks must pass) | **Any week with a gap over 10pp** → no model promotions and open a fairness review. **A gap over 15pp in any week, or 2 bad weeks in 13** → freeze all model deploys and roll back to the last model version that met the fairness SLO. |

**Why the latency SLO is 20 ms but the alerts are 200 ms / 500 ms.** They do different jobs. The SLO is a monthly promise that we "spend" over time. An alert is the point where we wake someone up. Normal p95 is about 4.15 ms (we measured 4.6 ms in this lab), so 20 ms gives about 5× room. A cold start after each deploy (~24 ms) *does* go over 20 ms, so our own deploys use up the budget, which is why the freeze trigger counts deploys. A 200 ms SLO would basically never be broken, so it wouldn't control anything.

**Why Recall@10% only needs to be 0.25.** About 22% of customers churn, so even a perfect model can only reach about 0.45 recall when it's limited to the top 10%. The reference model gets 0.31 and Lab 4's promotion gate is 0.25. If the SLO were higher than the gate, a model could pass the gate and still break the SLO on its first day.

---

## Task 5 — Runbooks

## Runbook: Data Drift Detected (PSI > 0.2 on `days_since_last_purchase`)

### Detection
- **Alert:** `northstar-p3-drift-detected` (**P3**) fires when `NorthStar/ChurnModel DriftDetected` ≥ 1 in a 1-hour period. Use this runbook when `monitoring/reports/<job>/drift_violations.json` lists `days_since_last_purchase` with `method: psi` and `value > 0.2`. It **becomes a P2** if 3 or more of the 5 features drift two days in a row.
- **Other signs that confirm it:**
  - `drift_violations.json` shows `underpowered_window: false` and `captured_records ≥ 500`. If not, the result is probably noise (see Triage step 1).
  - `purchase_frequency_30d` PSI is also high, since recency and frequency usually move together.
  - Model scores have shifted (concept proxy 3): the average churn score is up and `ChurnAlertVolume` is up.
  - Something happened on the calendar in the last 30–60 days (holiday sale ended, stores closed, app outage).

### Triage (< 5 minutes)
- **Step 1: Make sure it's real.** Open the latest `drift_violations.json` and check `captured_records ≥ 500` and `underpowered_window: false`. Check the `dropped N duplicate payload(s)` line in the job log (`aws logs tail /aws/sagemaker/ProcessingJobs --log-stream-name-prefix <job>`). If the window is too small or mostly test traffic, **stop here**: note it on the ticket and re-run after more traffic comes in.
- **Step 2: Check our pipeline before blaming customers.** Run `aws glue get-job-runs --job-name northstar-dev-feature-engineer --query 'JobRuns[:3].[StartedOn,JobRunState]'`. Did the feature job run, and did `FEATURE_CUTOFF` move? If the job failed or got stuck, `days_since_last_purchase` grows by one every day for every customer. That's our bug, not real drift, so treat it as a pipeline issue.
- **Step 3: See which way it moved.** In `drift_report.html`, compare the baseline and current histograms for `days_since_last_purchase`. Shifted **right** means customers are going longer without buying (after-sale slump or a real churn wave). Shifted **left** means a promotion is bringing people back.
- **Step 4: Check business impact.** Look at `ChurnAlertVolume` on the `NorthStar-AI-Platform` dashboard. Has the number of customers flagged as high-risk changed by more than 30%?

### Containment Options
- **Option A: Accept it and make a note (expected seasonal drift).** Use this when the shift matches a known event, only recency/frequency features drifted, and `ChurnAlertVolume` is within ±30% of its 7-day average. Note the event on the dashboard, keep the current model running, and mute repeat P3 notifications for this feature for 7 days (`disable-alarm-actions`, with a re-enable date on the ticket). Check again every day.
- **Option B: Graceful degradation (limit the damage while the model is off).** Use this when drift is severe (PSI > 0.5) or `ChurnAlertVolume` changed by more than 30%. That means the model is flagging too many or too few people and the retention budget is being wasted. The endpoint keeps running (no outage), but the **retention campaign stops trusting the raw scores**:
  - Cap daily retention offers at the 7-day average (top N by score), so a drifted model can't blow through the budget.
  - For customers whose `days_since_last_purchase` is way outside what the model was trained on (past the 99th percentile), use the simple **Lab 3 recency rule `churn_risk_score`** instead of the model score. It's easy to understand and doesn't guess outside its range.
  - Keep this in place until a retrained model passes the Lab 4 gate.
- **Option C: Retrain on recent data.** Use this when drift lasts 7 days or more, or concept proxy 1 is also moving. Run `northstar-churn-pipeline` with features cut off at the latest month. Suppression rule S1 applies while it runs. The new model goes through the normal canary (`canary_deploy_realtime.py`, 90/10 split, rollback alarm on).

### Escalation
- **When to escalate past on-call:** (a) 3 or more of 5 features drift two runs in a row, **or** (b) `northstar-p2-churn-alert-volume-drop` fires at the same time, **or** (c) the weekly Recall@10% check comes back under 0.25 while drift is going on.
- **Who is paged:** ML Platform on-call engineer (P2), then the **ML Engineering Manager** and the **Retention Marketing product owner** (they decide whether to pause or cap campaigns).
- **SLA for response:** P3: acknowledge by the next business day. Once it's a P2: acknowledge within **30 minutes** and pick a containment option within **4 hours**.

### Resolution Verification
- The next daily drift job (`nsc-evidently-*`, status `Completed`) shows `days_since_last_purchase` **PSI ≤ 0.2** with `underpowered_window: false`, on **2 days in a row**.
- `northstar-p3-drift-detected` is back to **`OK`** (`aws cloudwatch describe-alarms --alarm-names northstar-p3-drift-detected --query 'MetricAlarms[].StateValue'`).
- `ChurnAlertVolume` is within ±30% of its 7-day average (`ChurnAlertVolumeChangePct` between −30 and +30), and `northstar-p2-churn-alert-volume-drop` is `OK`.
- If we used Option C: the new model has Recall@10% ≥ 0.25 on the Lab 4 gate, and the canary rollback alarm stayed `OK` the whole canary window.

### Post-Incident Actions
- **Within 24 hours:** save the drift run's `drift_report.html` and metrics to the MLflow experiment `northstar-drift`, next to the current model's training run. Turn back on any alarm actions muted under Option A. If the drift was seasonal, add the event to the suppression calendar (rule S1) so next year it's expected.
- **Postmortem required:** **Yes** if we used Option B or C, if it escalated to P2, or if retention money was misspent for more than 1 day. **No** for Option A seasonal drift that went away on its own (a ticket note is enough).

---

## Runbook: Inference Latency Spike (p95 > 500 ms for > 5 minutes)

### Detection
- **Alert:** `northstar-p1-latency-p95-critical` (**P1**) fires when champion `ModelLatency` p95 > **`500000` µs (500 ms)** for **5 one-minute periods in a row**. Usually `northstar-p2-latency-p95-high` (p95 > `200000` µs over 3 × 5 min) fires first.
- **Other signs that confirm it:**
  - `AWS/SageMaker OverheadLatency` is normal but `ModelLatency` is high: the problem is inside the model container. Both high: the problem is the host or network.
  - Champion `/aws/sagemaker/Endpoints CPUUtilization` > 160 or `MemoryUtilization` > 85% (`northstar-p3-endpoint-cpu-high`, `northstar-p4-endpoint-memory-high`).
  - `AWS/SageMaker Invocations` per minute spiking (too much load) or `Invocation5XXErrors` going up (timeouts).
  - A recent `UpdateEndpoint` (deploy) in CloudTrail. A normal cold start is only about 24 ms, which is about 20× under this threshold, so a deploy by itself doesn't explain a spike this big.

### Triage (< 5 minutes)
- **Step 1: Confirm it and see how big it is.** Pull the last 15 minutes of p50/p95/p99 for **both** variants:
  `aws cloudwatch get-metric-statistics --namespace AWS/SageMaker --metric-name ModelLatency --dimensions Name=EndpointName,Value=northstar-churn-prod Name=VariantName,Value=champion --start-time <now-15m> --end-time <now> --period 60 --extended-statistics p50 p95 p99`
  (run again with `canary`). If only **canary** is slow, the rollback alarm should already be firing. Go to Option A.
- **Step 2: Too much traffic, or something wrong with the model?** Compare `Invocations` per minute to the normal amount for this hour over the last 7 days, and check CPU/memory on the slow variant. High traffic + high CPU = load. Normal traffic + high CPU/memory = a model or container problem.
- **Step 3: Did something just change?** Run `aws sagemaker describe-endpoint --endpoint-name northstar-churn-prod --query '{Config:EndpointConfigName,Variants:ProductionVariants[].{N:VariantName,W:CurrentWeight},Modified:LastModifiedTime}'`. A config change in the last hour is the first suspect.
- **Step 4: Check for errors.** Is `Invocation5XXErrors` going up? If so, `northstar-p1-endpoint-5xx-errors` will fire too. Handle both as one incident (suppression rule S3) and check the availability SLO budget too.

### Containment Options
- **Option A: Roll back / move traffic.** Use this when there was a deploy in the last 24 hours or only one variant is slow. Send 100% of traffic to the healthy variant:
  `aws sagemaker update-endpoint-weights-and-capacities --endpoint-name northstar-churn-prod --desired-weights-and-capacities VariantName=champion,DesiredWeight=1 VariantName=canary,DesiredWeight=0`
  (swap the names if champion is the slow one), or redeploy the old config with `canary_deploy_realtime.py --rollback`. Works within seconds to minutes with no downtime.
- **Option B: Add more instances.** Use this when the cause is too much traffic (Triage step 2). Raise champion's instance count (`update-endpoint-weights-and-capacities ... DesiredInstanceCount=2`) or let the Lab 5 auto-scaling policy do it. `ml.t2.medium` can't auto-scale, so on that instance type increase the count by hand or move to `ml.m5.large`.
- **Option C: Graceful degradation (keep working without the live model).** Use this when A and B don't get p95 under 500 ms within 15 minutes. Callers switch to **fallback mode**:
  - **Real-time callers** (checkout and the app) use a **150 ms timeout**. If the model doesn't answer in time, they use the customer's **last batch churn score** from the daily run (no more than 24 hours old), or the **`churn_risk_score` recency rule** if there's no batch score. Customers never wait on the model.
  - **Batch retention scoring** is paused and run again after the fix. A few hours' delay on retention offers doesn't matter.
  - The only cost is slightly older scores for a few hours. Nothing breaks for customers.

### Escalation
- **When to escalate past on-call:** p95 is still > `500000` µs **30 minutes** after containment started, **or** `Invocation5XXErrors` is over 1% of requests (availability budget burning), **or** this incident has used more than 25% of the monthly availability budget (54 min).
- **Who is paged:** the alert already pages the **ML Platform on-call** and the **Engineering Manager** (P1). If it escalates, also page the **Cloud Infrastructure on-call** (instance, quota or region problems) and the **Checkout/App service owner**, who decides whether to keep fallback mode on.
- **SLA for response:** P1: acknowledge within **5 minutes**, start containment within **15 minutes**, and update stakeholders every **30 minutes** until it's fixed.

### Resolution Verification
- `northstar-p1-latency-p95-critical` **and** `northstar-p2-latency-p95-high` are both back to **`OK`**:
  `aws cloudwatch describe-alarms --alarm-names northstar-p1-latency-p95-critical northstar-p2-latency-p95-high --query 'MetricAlarms[].[AlarmName,StateValue]' --output text`
- Champion `ModelLatency` **p95 < `200000` µs for 3 five-minute periods in a row** at normal traffic, and heading back toward the normal ~4,150 µs.
- `Invocation5XXErrors` = 0 over the last 15 minutes, and CPU (< 160) and memory (< 85%) are back under their alarm thresholds.
- If we used Option C: callers are off fallback mode (their fallback counter is back at 0) and the paused batch scoring run has finished.

### Post-Incident Actions
- **Within 24 hours:** count how many minutes p95 was over 20 ms and how many requests failed, and subtract them from the **Latency** and **Availability** SLO budgets. Check whether either freeze trigger is now hit. Save the timeline (`aws cloudwatch describe-alarm-history --alarm-name northstar-p1-latency-p95-critical`). If a deploy caused it, mark that model version as blocked in the registry.
- **Postmortem required:** **Yes, always**, because it's a P1. A blameless postmortem is due within 5 business days. It covers the root cause, how long it took to notice, which containment option worked, and one change to prevent it next time (for example, a load test in the Lab 4 CI gate, or a minimum instance count).
