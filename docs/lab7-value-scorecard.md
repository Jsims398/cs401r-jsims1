# Lab 7 — NorthStar Metrics, Unit Economics & Business Value

## 1. Metric Pyramid

**Second system:** Track B (offer generation, RAG on Bedrock). Built and evaluated in Lab 3; not deployed as a production service.

**Model numbers.** I use my own Lab 3 run (`docs/lab3-evidence/evaluation_metrics.json`), not the reference v4:

| Metric | Mine | Reference v4 |
|---|---|---|
| AUC | 0.7773 | 0.7696 |
| Precision@10% | 0.7133 | 0.6833 |
| Recall@10% | 0.3242 | 0.3106 |

p95 latency is about 4,600 µs (Lab 6).

**Owners** come from the stakeholder table: Maya Chen (CDO), David Park (VP Marketing), Robert Hess (CFO), Sarah Okafor (CPO), James Wu (VP Technology). **All outcome windows are 90 days**, matching the label.

### 1.1 Churn Prediction

| Layer | Metric | Calculation | Owner | Frequency | Decision (threshold → action) |
|---|---|---|---|---|---|
| Model / System | Recall@10% | Share of 90-day churners ranked in top 10% (now 0.3242; ceiling ~0.45) | Maya Chen | Weekly, matured cohort | < 0.25 → lock promotions and retrain |
| Model / System | p95 latency | CloudWatch `ModelLatency` p95, in µs | James Wu | Continuous | > 20,000 µs burns error budget; > 500,000 µs for 5 min → P1 page and rollback |
| Model / System | Tier recall gap | Best tier Recall@10% − worst tier Recall@10% | Sarah Okafor | Weekly | > 10 pp → block promotions and run a fairness review |
| Model Output | Weekly alert volume | Customers above the top-10% cutoff (~210,000) | David Park | Weekly | ±30% vs 7-day average → hold the campaign send |
| Model Output | Alert precision | Share of the top-10% list that churns within 90 days (0.7133) | David Park | Weekly, 90-day lag | < 0.50 → cut offer depth and retrain |
| Model Output | Score drift (PSI) | This week's score distribution vs the training baseline | James Wu | Weekly | PSI > 0.2 → retrain (Lab 6 runbook) |
| User Experience | Offer redemption rate | Redeemed within 90 days ÷ delivered (baseline 6%) | David Park | Weekly | < 6% → switch to Track B offer; ≥ 12% → widen contact |
| User Experience | Email open rate | Opens ÷ delivered | David Park | Weekly | −25% vs 4-week average → check deliverability and fatigue |
| Business Outcome | 90-day retention lift | Retention of contacted − retention of random holdout | Maya Chen | Monthly | ≤ 0 for 2 cohorts → pause and redesign |
| Business Outcome | Prevented churn value | Incremental saves × $340 − offer cost | Robert Hess | Quarterly | < platform cost for 2 quarters → Hold or Decommission |

| Link | Label | Validating experiment |
|---|---|---|
| Recall@10% → Alert precision | **Validated**: same pipeline, same 3,000 validation rows, same 90-day label | — |
| Alert volume/precision → Redemption rate | **Assumed**: redemptions aren't joined to the flagged list | Join loyalty redemptions to scored `customer_id` for 4 campaigns, and mail the same offer to a random 2% of deciles 2–10 for comparison |
| Redemption rate → 90-day retention lift | **Assumed**: redeemers may have stayed anyway | Withhold offers from a random 10% of the top 10% for 90 days |

### 1.2 Offer Generation (Track B)

| Layer | Metric | Calculation | Owner | Frequency | Decision (threshold → action) |
|---|---|---|---|---|---|
| Model / System | Faithfulness (RAGAS) | Share of offer claims supported by retrieved policy (Lab 3 mean 0.279) | Sarah Okafor | Per release | < 0.25 → block release |
| Model / System | Context recall (RAGAS) | Share of reference facts that were retrieved (0.633) | James Wu | Per release | < 0.60 → re-tune retrieval |
| Model / System | p95 generation latency | Bedrock end-to-end p95 | James Wu | Continuous | > 2 s → fall back to the generic offer |
| Model Output | Hard-rule compliance | Share of offers passing all 5 template rules (Lab 3: 5/5) | Sarah Okafor | Weekly, 200 offers | < 99% → human review of all offers |
| Model Output | Discount depth | Mean discount for the top-LTV band | Robert Hess | Weekly | > 20% → tighten the caps |
| User Experience | Redemption rate | Redeemed ÷ delivered (target 6% → 12%) | David Park | Weekly | < 6% after 4 campaigns → redesign |
| User Experience | Click-through rate | Clicks ÷ delivered | David Park | Weekly | Below generic for 2 weeks → review copy |
| Business Outcome | Incremental revenue per offer | (90-day revenue, personalized − generic) ÷ offers sent | Robert Hess | Monthly | ≤ cost per offer → Hold |
| Business Outcome | Offer margin | (Revenue − discount − COGS) ÷ revenue | Robert Hess | Monthly | Below generic → cap discounts |

| Link | Label | Validating experiment |
|---|---|---|
| Faithfulness/recall → Compliance | **Validated (small n)**: same Lab 3 harness, same offers | (Grow the eval set to ≥ 200 offers) |
| Compliance → Redemption | **Assumed**: never sent to customers | 50/50 A/B test, generic vs personalized offer, 4 campaigns |
| Redemption → Incremental revenue | **Assumed**: may just be cheaper offers or buyers who'd have bought anyway | Same A/B test plus a no-offer arm; measure 90-day revenue and margin |

## 2. Unit Economics

Every dollar figure here is **usage × published rate**. Cost Explorer `UnblendedCost` is $0.00 on every line (free tier), so I used its `UsageQuantity` only as a cross-check ([`cost-explorer-usage-by-type.json`](lab7-evidence/cost-explorer-usage-by-type.json)). All line items are in [`lab7-cost-model.csv`](lab7-cost-model.csv).

### 2a. Rate Card

**Pulled 2026-12-02** (local date; 2026-12-03T02:54Z UTC) from the AWS Price List API. Raw responses are in [`lab7-evidence/pricing/`](lab7-evidence/pricing/).

All commands use the same pattern; full list in `commands.sh`:

```bash
aws pricing get-products --service-code <CODE> --region us-east-1 --output json \
  --filters 'Type=TERM_MATCH,Field=regionCode,Value=us-east-1' [<extra filter>]
```
The `--region` flag picks the pricing API endpoint. The `regionCode` filter picks what gets priced.

| Resource | Service code + extra filter | usagetype | Price | `description` (verbatim) |
|---|---|---|---|---|
| Hosting ml.m5.large | `AmazonSageMaker`, `instanceName=ml.m5.large` | `USE1-Host:ml.m5.large` | $0.115/hr | "$0.115 per Hosting ml.m5.large hour in US East (N. Virginia)" |
| Batch Transform ml.m5.large | (same query) | `USE1-Tsform:ml.m5.large` | $0.115/hr | "$0.115 per BatchTransform Job ml.m5.large hour in US East (N. Virginia)" |
| Feature Store reads | `AmazonSageMaker`, `productFamily=FeatureStore PayPerRequestThroughput` | `USE1-FeatureStore:ReadRequestUnits` | $0.25/M | "$0.25 per million SageMaker Feature Store read request units in US East (N. Virginia)" |
| Glue ETL (4.0) | `AWSGlue` | `USE1-ETL-DPU-Hour` | $0.44/DPU-hr | "$0.44 per Data Processing Unit-Hour for AWS Glue ETL job" |
| Glue ETL (6.0+) | `AWSGlue` | `USE1-ETL-DPU-Hour-Gen2` | $0.308/DPU-hr | "$0.308 per Data Processing Unit-Hour for AWS Glue ETL Job Run Glue 6.0+" |
| CloudWatch metric | `AmazonCloudWatch` | `CW:MetricMonitorUsage` (0–10k tier) | $0.30/metric-mo | "$0.30 per metric-month for the first 10,000 metrics" |
| NAT Gateway | `AmazonEC2`, `productFamily=NAT Gateway` | `NatGateway-Hours` | $0.045/hr | "$0.045 per NAT Gateway Hour" |

**Notes**
- **CloudWatch tier.** The API also returns $0.02 for the over-1M-metrics tier. I publish about 15 metrics, so $0.30 is my rate.
- **Glue version.** My jobs run Glue 4.0, so I use $0.44.
- **Bedrock.** The API has no Claude Haiku 4.5 row and no output-token prices at all, so Bedrock rates come from the pricing page (see 2c).

### 2b. Cost per 1,000 Predictions — Churn

**Result: $0.019 per 1,000 predictions.**

Volume: 2.1M customers scored daily × 365/12 = **63,875,000 predictions/month**. A month is 730 hours.

| Component | Arithmetic | Monthly | Per 1,000 |
|---|---|---|---|
| Inference (1 × ml.m5.large, 24×7) | 730 × $0.115 | $83.95 | $0.00131 |
| Amortized training | 1 hr × $0.115, monthly retrain | $0.12 | ≈ $0.000 |
| Feature Store reads | 63.875M × $0.25/M | $15.97 | $0.00025 |
| Pipeline (churn's ⅓ share) | see below | $1,086.76 | $0.01701 |
| **Total** | | **$1,186.80** | **$0.019** |

**Why training ≈ 0.** I trained locally, and Cost Explorer shows no `Train:ml.*` instance-hours. The cost didn't disappear: it moved to engineer time, which is in the 2c labor row.

**Pipeline scale factor**
- Blended average order value = 0.72 × $87 + 0.28 × $112 = $94.
- Transactions per year = $3.2B ÷ $94 = 34.0M.
- Scale factor = 34.0M ÷ 19,500 lab rows = **1,745.8×**.
- This assumes a nightly recompute over 12 months of transactions.

**Pipeline cost**
```
502 DPU-s/pass ÷ 3600 × $0.44 = $0.06136 → × 1,745.8 = $107.11/pass → × 30.42 nights = $3,258.01
+ crawler 0.1693 DPU-hr × $0.44 × 30.42 = $2.27  →  $3,260.28/month ÷ 3 models = $1,086.76
```

**Run-to-run variance.** Measured Glue passes ranged from 380 to 502 DPU-s on identical data. I price the high end. At the low end, churn's cost per 1,000 is 22% lower. The conclusion holds either way: about 2¢ per 1,000, roughly 90% of it pipeline.

### 2c. Total Platform Cost (all three systems)

| Category | Monthly ($) | Stated Assumption |
|---|---|---|
| Compute (training) | 0.12 | Churn retrained monthly at 1 hr × ml.m5.large. Tracks B and C are prompted, not trained. |
| Compute (inference) | 206.59 | Churn endpoint $83.95. Offer orchestrator: 1 × ml.t2.medium, $40.88. Agent: 2 × ml.t2.medium for 99.5% uptime, $81.76. |
| Data pipeline, storage and transfer | 3,392.03 | **Glue is counted here, once**, at $3,260.28. Feature Store reads, writes and storage $96.85, S3 $2.05, NAT $32.85. |
| Third-party APIs (Bedrock) | 5,513.64 | Claude Haiku 4.5 at $1.10/$5.50 per M tokens. Offers: 70,972/mo × (2,400 in + 250 out), $284.93. Agent: 264,017 conversations × 4 turns × (3,000 in + 300 out), $5,227.53. Eval judge and embeddings, $1.18. |
| Human labor ($80/hr) | 9,200.00 | 80 hr ML/platform engineering + 15 hr compliance review + 20 hr agent QA. |
| Platform and tooling | 10.31 | 27 alarms, 15 custom metrics, CodeBuild, weekly drift job. MLflow App is $0. |
| **Total** | **18,322.69** | **21.6% of the $85,000 budget** |

**Bedrock rate assumption.** I used Anthropic's list price for Claude Haiku 4.5 ($1 / $5 per million tokens; [pricing page](https://platform.claude.com/docs/en/about-claude/pricing), read 2026-12-02). I added the 10% premium that page documents for Bedrock US regional endpoints, which my `us.` inference profile uses.

**Token volumes**
- **Offer tokens are measured** from my Lab 3 prompts and responses, at about 4 characters per token.
- **Agent tokens are assumed**, because Track C wasn't built.

**Finding.** The platform uses about one fifth of the budget, and AWS compute is only 1%. Labor (50%) and LLM tokens (30%) drive cost. The agent's token assumption is the most important unmeasured cost input.

**CSV reconciliation**
- The 32 as-built rows sum to **$18,322.69**.
- Two `2d_` rows apply the optimization (−$83.95, +$9.91).
- The full file therefore sums to **$18,248.65**.

### 2d. Optimization — Daily Batch Transform instead of a 24×7 Endpoint

Churn is a once-a-day batch workload, but Labs 5–6 serve it from an always-on endpoint. SageMaker Batch Transform runs the same model and bills only while the job runs.

```
Job length (upper bound): 2.1M × 4.6 ms measured latency = 2.683 hr + 0.15 hr startup = 2.833 hr/day
Before: 730 hr × $0.115            = $83.95/month
After:  2.833 × 30.42 = 86.18 hr × $0.115 = $9.91/month
Saving: $74.04/month = 88.2%
```
The bigger lever is moving Glue 4.0 → 6.0, which saves about 30% of ETL ($977/month). Serving was only about 7% of churn's cost.

| Lab 6 SLO | Survives? | Replacement |
|---|---|---|
| Availability 99.5% | **No** (no requests to measure) | Job finishes by 6 AM ET on ≥ 29 of 30 days |
| Latency p95 < 20 ms | **No** (no per-request latency) | Job finishes within 3 hr of the Glue pipeline |
| Recall@10% ≥ 0.25 | **Yes** | — |
| Fairness gap ≤ 10 pp | **Yes** | — |

**Tradeoffs I accept**
- **Stale scores.** Scores can be up to 24 hours old. That's fine against a 90-day label.
- **No retry window.** A failed job can't be rerun before 6 AM, so the fallback is yesterday's scores.
- **No canary.** The Lab 5 canary is replaced by shadow scoring.
- **Alarms.** 5 of the 9 Lab 6 alarms go dark.

## 3. Executive Value Scorecard

## NorthStar AI Platform — Q4 2026 Value Scorecard

### Platform Summary
NorthStar loses about 378,000 of its 2.1M customers a year (18%). At $340 each, that's a $128.5M problem. The platform flags the customers most likely to leave and writes each one a personalized retention offer. It costs about **$219,000 a year**, roughly a fifth of the AI budget.

### Systems in Production

| System | Business Metric | Current Performance | vs. Target | Status |
|---|---|---|---|---|
| Churn Prediction | Annual churn rate | No measured change yet. Its top-10% list contains **about 1 in 3** of the customers who will leave. | Target 14%; **projected 17.1–17.6%** | **Action Required** |
| Offer Generation | Offer redemption rate | Not yet sent to customers. Follows all 5 business rules, but only **about 1 in 4** of its statements trace directly to policy. | Target 12%; today 6% | **Watch** |

### Can We Hit the Stated Target?

**No, not as designed. The platform is still worth funding.**

| Step | Result |
|---|---|
| Customers to keep for 18% → 14% | 2.1M × 4% = **84,000** |
| Customers contacted (top 10%) | **210,000** |
| Leavers on that list | 378,000 × 32.4% ≈ **122,500** |
| Share of them the offer must keep | 84,000 ÷ 122,500 ≈ **69%** |

**Bridging assumption.** The "1 in 3" figure comes from a 90-day test sample. I assume it holds for the full customer base over a year.

**Benchmarks**
- **NorthStar's own data:** today's offer is redeemed by **6%** of recipients. Personalization targets 12%.
- **Published retail win-back programs:** **12–20%** ([Eightx](https://eightx.co/blog/average-win-back-reactivation-rate-benchmarks)). Those figures include customers who would have returned anyway ([The Neural Base](https://theneuralbase.com/ai-for-customer-support/learn/intermediate/retention-saves/)).
- **Even reaching every leaver** would require keeping 22% of them.

69% is not achievable.

| Scenario | Customers kept | Churn after 1 yr | Value kept |
|---|---|---|---|
| Today's offer (6%) | ≈ 7,350 | 17.6% | ≈ $2.5M |
| Published average (15%) | ≈ 18,400 | 17.1% | ≈ $6.2M |
| 12% offer + best possible targeting | ≈ 20,400 | 17.0% | ≈ $6.9M |
| **Stated target** | **84,000** | **14.0%** | **$28.6M** |

**What would have to change.** Hitting 14% needs more contacts, better targeting **and** far better offers, all beyond published results. **A realistic year-one target is 17%**: about 21,000 customers kept and $7.1M of value.

**Why still fund it.** It breaks even at about 645 customers kept a year, a 0.5% win-back rate.

### Attribution
- **Method: randomized holdout.** Each week a random 10% of flagged customers get no offer. Offer generation adds a three-way split: personalized vs generic vs no offer.
- **Counterfactual:** without the system, the team sends today's generic 20% discount to customers who haven't bought recently. The no-offer group shows what happens with no outreach at all.
- **Timing:** results count only after **90 days**. Early redemptions are labeled as signals, not results.
- **Confidence: Low today** (no comparison group has run yet). It becomes **Medium** after two quarterly readouts.

### Investment Recommendation

| System | Recommendation | Rationale |
|---|---|---|
| Churn Prediction | **Expand** | About $1,100/month. Pays back at a 0.5% win-back rate. Run the holdout test, reset the target to 17%, and switch to once-a-day processing. |
| Offer Generation | **Hold** | Cheap (about 4¢ per offer) but untested on customers, and policy accuracy needs work before launch. Fund the three-way test first. |

### Open Questions
1. **How many at-risk customers does an offer actually keep?** The holdout test answers this about 90 days after launch.
2. **Does the "1 in 3" catch rate hold for the real customer base?** Check it quarterly against who actually leaves.
3. **Are redemptions linked to flagged customers?** Not today. A data link would take about 2–3 weeks.
4. **What do the discounts themselves cost?** The three-way test measures margin.
5. **The customer-service assistant is unbuilt but is the largest projected cost** (about $8,000/month). Pilot it to measure real conversation length first.

## 4. Value Methodology Note

## Value Methodology Note: Churn Prediction → Weekly Retention Campaign

| Field | Value |
|---|---|
| 1. System name | NorthStar Churn Prediction (Lab 3 XGBoost, scored daily via Batch Transform) feeding the weekly retention campaign. |
| 2. Business objective | Keep at-risk customers by contacting the riskiest 10% with an offer. The stated target is 18% → 14% annual churn; the proposed year-one target is 18% → 17%. |
| 3. Value dimension | **Revenue**: $340 of lifetime value per customer kept because of the contact. |
| 4. Primary metric | **Incremental 90-day retention**: holdout 90-day churn rate − contacted 90-day churn rate, per weekly cohort. |
| 5. Guardrail metrics (≥2) | (a) Discount cost per incremental save ≤ $68 (20% of LTV). (b) Unsubscribes and complaints ≤ 1.5× the holdout's rate. (c) Tier recall gap ≤ 10 pp (Lab 6 SLO). |
| 6. Attribution method | Randomized holdout: 10% of flagged customers get no contact, stratified by tier, with assignment persistent per customer for 90 days. A challenger split sends half of the contacts by model ranking and half by recency rule, to measure the model's value over the existing rule. |
| 7. Counterfactual | Today the team targets lapsed customers by days since last purchase and sends everyone a 20% discount (**6%** redeem). Measured on my raw 2025–26 sample with the same 90-day label (`lab7-evidence/counterfactual_recency_rule.py`): **"> 60 days" flags 27% of customers and catches 57% of churners.** Ranked by recency and capped at 10% of customers, it catches **31.4%**, against a 33.2% ceiling. The model catches 32.4% on the training data, but that's a different population (22% vs 30% churn), so the two can't be subtracted directly. The model's measured edge is the AUC lift: +0.054, with a 95% CI excluding 0. Expect a modest targeting gain; most of the value comes from contacting at-risk customers at all, with a better offer. |
| 8. Measurement window | Weekly cohorts, each counted only after its own 90-day window closes, pooled into a 13-week rolling readout. |
| 9. Time to observe outcome | **90 days** (the label). Before a cohort reaches 90 days, only leading signals are reported (14- and 30-day redemption), labeled "provisional", with no dollar value. The first real readout comes about 14 weeks after launch. 30-day features are inputs, not outcomes. |
| 10. Confidence level | **Low** now, because no holdout has run. **Medium** after two quarterly readouts, about 270,000 holdout customers. It doesn't reach High until results hold across seasons. |
| 11. Known confounders | Seasonality (holiday shoppers lapse in Q1). Site-wide promos reaching the holdout. Tier-downgrade emails. Store closures. The same customer being flagged repeatedly. Retraining mid-test. A non-random training sample. |
| 12. Financial conversion logic | Net value = lift × contacted customers × $340 × persistence − offer cost − churn platform cost ($1,112.76/month). Persistence is assumed to be 1.0 until cohorts are tracked for 12 months, so dollar results are an **upper bound**. Customers kept ÷ 2.1M = the reduction in the annual churn rate. |
| 13. Metric owner and review cadence | **David Park** owns the metric; Sarah Okafor owns fairness; Maya Chen is accountable for the target; Robert Hess signs off the dollars. Reviews: weekly (provisional), monthly (matured cohorts), quarterly (exec readout). |

## 5. Measurement Reflection

**Weak link 1 — Churn: redemption rate → 90-day retention lift.** Redemption isn't retention, because redeemers may have stayed anyway.
- **Experiment:** randomized 90/10 holdout of top-10% flagged customers, stratified by tier.
- **Metric:** 90-day churn, holdout − treated.
- **Sample size:** detecting 2 pp at a 60% churn rate needs n = 7.85 × 2(0.6)(0.4) ÷ 0.02² ≈ **9,420 per arm**. That's 5 weekly cohorts.
- **Duration:** about 18 weeks.
- **Success:** lift ≥ 2 pp with a CI excluding 0. Otherwise the link is falsified.

**Weak link 2 — Track B: compliant personalized offer → redemption rate.** The 6% → 12% figure is a target, not a measurement.
- **Experiment:** 50/50 A/B test, generic vs personalized offer, on top-10% customers.
- **Metric:** 90-day redemption.
- **Sample size:** detecting 6% → 8% needs n = 7.85 × (0.06·0.94 + 0.08·0.92) ÷ 0.02² ≈ **2,550 per arm**.
- **Duration:** 4 weekly cohorts + 90 days.
- **Success:** at least 2 pp better with a CI excluding 0, **and** ≥ 99% rule compliance.

**Least observed layer: User Experience.** Redemptions, opens and clicks are never joined to the flagged customers.
- **Fix:**
  1. Land loyalty redemptions and email events in S3.
  2. Add `campaign_id` and `offer_id` to the scoring and offer outputs.
  3. Join them nightly in Glue.
  4. Publish `OfferRedemptionRate` to CloudWatch.
- **Estimate:** about 2–3 weeks.
