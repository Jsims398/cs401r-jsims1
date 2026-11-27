# ── NorthStar Lab 6 Task 3: alert architecture ──────────────────────────────
#
# Standalone stack (local state, gitignored). Apply while the endpoint is live,
# destroy BEFORE scripts/teardown-lab6.sh:
#
#   cd monitoring/alerts && terraform init && terraform apply
#   cd monitoring/alerts && terraform destroy
#
# The teardown script deletes "northstar" metric alarms but not the SNS topics
# or the EventBridge rule below, so `terraform destroy` is the teardown for
# this directory.
#
# UNITS - read before changing a threshold:
#   ModelLatency      MICROSECONDS. 200 ms = 200000, 500 ms = 500000.
#   CPUUtilization    per-core SUM. 0-200% on the 2-vCPU ml.t2.medium/ml.m5.large.
#                     "CPU > 80%" is read here as 80% of the WHOLE machine = 160.
#   First datapoints after a deploy are junk (CPU read 1,101%; latency ~24,000 us
#   cold start), so no CPU or latency alarm here evaluates over a single period.
#
# Severity tiers -> SNS topic -> escalation (see alert-spec.md):
#   P1  northstar-alerts-p1   wake on-call + page engineering manager
#   P2  northstar-alerts-p2   page on-call
#   P3  northstar-alerts-p3   Slack #northstar-ml-alerts + Jira ticket
#   P4  northstar-alerts-p4   Jira ticket only (next business day)
# Subscriptions (PagerDuty, Slack via Chatbot, Jira) are attached outside
# this lab; topics are created empty so no personal contact data is committed.

terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
  default_tags {
    tags = {
      Project   = "northstar"
      Lab       = "lab6"
      ManagedBy = "terraform"
    }
  }
}

variable "aws_region" {
  description = "Region the endpoint and Glue jobs run in"
  type        = string
  default     = "us-east-1"
}

variable "endpoint_name" {
  description = "SageMaker endpoint under monitoring"
  type        = string
  default     = "northstar-churn-prod"
}

variable "variant_name" {
  description = "Production variant the infrastructure/application alarms watch"
  type        = string
  default     = "champion"
}

variable "glue_job_names" {
  description = "Lab 2 Glue jobs whose failures raise a P3"
  type        = list(string)
  default     = ["northstar-dev-transform", "northstar-dev-feature-engineer"]
}

locals {
  ns_custom = "NorthStar/ChurnModel"
  endpoint_dims = {
    EndpointName = var.endpoint_name
    VariantName  = var.variant_name
  }
  tiers = ["p1", "p2", "p3", "p4"]
}

# ── Escalation channels, one per tier ───────────────────────────────────────
resource "aws_sns_topic" "tier" {
  for_each = toset(local.tiers)
  name     = "northstar-alerts-${each.key}"
}

# ═════════════════════════════ P1 ════════════════════════════════════════════

# Application layer: the endpoint is failing requests (availability SLO).
resource "aws_cloudwatch_metric_alarm" "endpoint_5xx" {
  alarm_name          = "northstar-p1-endpoint-5xx-errors"
  alarm_description   = "P1 | Application | champion returning 5XX: > 5 errors/min for 3 consecutive minutes. Availability SLO burn. Runbook: docs/lab6-runbook.md"
  namespace           = "AWS/SageMaker"
  metric_name         = "Invocation5XXErrors"
  dimensions          = local.endpoint_dims
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 3
  threshold           = 5
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p1"].arn]
  ok_actions          = [aws_sns_topic.tier["p1"].arn]
}

# Application layer: Runbook B. p95 > 500 ms for > 5 minutes.
resource "aws_cloudwatch_metric_alarm" "latency_p95_critical" {
  alarm_name          = "northstar-p1-latency-p95-critical"
  alarm_description   = "P1 | Application | champion p95 ModelLatency > 500 ms (500000 us) for 5 consecutive minutes. Runbook B: docs/lab6-runbook.md"
  namespace           = "AWS/SageMaker"
  metric_name         = "ModelLatency"
  dimensions          = local.endpoint_dims
  extended_statistic  = "p95"
  period              = 60
  evaluation_periods  = 5
  threshold           = 500000 # MICROSECONDS = 500 ms
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p1"].arn]
  ok_actions          = [aws_sns_topic.tier["p1"].arn]
}

# ═════════════════════════════ P2 ════════════════════════════════════════════

# Application layer: Task 1 latency threshold. p95 > 200 ms over 3 x 5 min.
resource "aws_cloudwatch_metric_alarm" "latency_p95_high" {
  alarm_name          = "northstar-p2-latency-p95-high"
  alarm_description   = "P2 | Application | champion p95 ModelLatency > 200 ms (200000 us) for 3 consecutive 5-minute periods. Suppressed during deploy windows (see alert-spec.md)."
  namespace           = "AWS/SageMaker"
  metric_name         = "ModelLatency"
  dimensions          = local.endpoint_dims
  extended_statistic  = "p95"
  period              = 300
  evaluation_periods  = 3
  threshold           = 200000 # MICROSECONDS = 200 ms
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p2"].arn]
}

# Business layer: daily churn-alert volume fell > 30% vs its 7-day average.
# monitoring/publish_metrics.py computes ChurnAlertVolumeChangePct from the
# ChurnAlertVolume history (CloudWatch metric math has no moving average).
resource "aws_cloudwatch_metric_alarm" "churn_volume_drop" {
  alarm_name          = "northstar-p2-churn-alert-volume-drop"
  alarm_description   = "P2 | Business | ChurnAlertVolume dropped > 30% vs 7-day average. Retention campaigns are under-targeting. Suppressed during retraining window."
  namespace           = local.ns_custom
  metric_name         = "ChurnAlertVolumeChangePct"
  dimensions          = { EndpointName = var.endpoint_name }
  statistic           = "Minimum"
  period              = 3600
  evaluation_periods  = 1
  threshold           = -30
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p2"].arn]
}

# ═════════════════════════════ P3 ════════════════════════════════════════════

# Model layer: any monitored feature drifted (PSI > 0.2 / KS p < 0.05).
resource "aws_cloudwatch_metric_alarm" "drift_detected" {
  alarm_name          = "northstar-p3-drift-detected"
  alarm_description   = "P3 | Model | Evidently drift job reported >= 1 drifted feature (DriftDetected = 1). Runbook A: docs/lab6-runbook.md. Suppressed during retraining window."
  namespace           = local.ns_custom
  metric_name         = "DriftDetected"
  dimensions          = { EndpointName = var.endpoint_name }
  statistic           = "Maximum"
  period              = 3600
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p3"].arn]
}

# Infrastructure layer: CPU > 80% of the 2-vCPU machine (160 summed), 3 x 5 min.
resource "aws_cloudwatch_metric_alarm" "cpu_high" {
  alarm_name          = "northstar-p3-endpoint-cpu-high"
  alarm_description   = "P3 | Infrastructure | champion CPUUtilization > 160 (80% of 2 vCPUs, per-core sum) for 3 consecutive 5-minute periods."
  namespace           = "/aws/sagemaker/Endpoints"
  metric_name         = "CPUUtilization"
  dimensions          = local.endpoint_dims
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 3
  threshold           = 160
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p3"].arn]
}

# Pipeline layer: Glue job FAILED / ERROR / TIMEOUT. Alarm on the job
# state-change EVENT, not on numFailedTasks: a driver failure (e.g. S3
# AccessDenied) reports numFailedTasks = 0 (trap 14).
resource "aws_cloudwatch_event_rule" "glue_failed" {
  name        = "northstar-glue-job-failed"
  description = "Lab 6 P3: NorthStar Glue job ended in FAILED, ERROR or TIMEOUT"
  event_pattern = jsonencode({
    source      = ["aws.glue"]
    detail-type = ["Glue Job State Change"]
    detail = {
      jobName = var.glue_job_names
      state   = ["FAILED", "ERROR", "TIMEOUT"]
    }
  })
}

resource "aws_cloudwatch_event_target" "glue_failed_p3" {
  rule      = aws_cloudwatch_event_rule.glue_failed.name
  target_id = "northstar-alerts-p3"
  arn       = aws_sns_topic.tier["p3"].arn
}

resource "aws_sns_topic_policy" "p3_allow_events" {
  arn = aws_sns_topic.tier["p3"].arn
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "AllowEventBridgePublish"
      Effect    = "Allow"
      Principal = { Service = "events.amazonaws.com" }
      Action    = "sns:Publish"
      Resource  = aws_sns_topic.tier["p3"].arn
      Condition = { ArnEquals = { "aws:SourceArn" = aws_cloudwatch_event_rule.glue_failed.arn } }
    }]
  })
}

# Same signal as a CloudWatch alarm, so it shows in describe-alarms and on the
# dashboard: TriggeredRules counts matches of the rule above.
resource "aws_cloudwatch_metric_alarm" "glue_failed" {
  alarm_name          = "northstar-p3-glue-job-failed"
  alarm_description   = "P3 | Pipeline | A NorthStar Glue job ended FAILED/ERROR/TIMEOUT (EventBridge Glue Job State Change). Any failure alerts."
  namespace           = "AWS/Events"
  metric_name         = "TriggeredRules"
  dimensions          = { RuleName = aws_cloudwatch_event_rule.glue_failed.name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p3"].arn]
}

# ═════════════════════════════ P4 ════════════════════════════════════════════

# Infrastructure layer: memory creeping up. Capacity planning, not an outage.
resource "aws_cloudwatch_metric_alarm" "memory_high" {
  alarm_name          = "northstar-p4-endpoint-memory-high"
  alarm_description   = "P4 | Infrastructure | champion MemoryUtilization > 85% for 3 consecutive 5-minute periods. Capacity ticket."
  namespace           = "/aws/sagemaker/Endpoints"
  metric_name         = "MemoryUtilization"
  dimensions          = local.endpoint_dims
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 3
  threshold           = 85
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p4"].arn]
}

# Application layer: clients sending malformed payloads (schema change upstream).
resource "aws_cloudwatch_metric_alarm" "endpoint_4xx" {
  alarm_name          = "northstar-p4-endpoint-4xx-errors"
  alarm_description   = "P4 | Application | champion Invocation4XXErrors > 10 per 5 minutes for 2 periods. Caller-side payload problem; ticket the owning team."
  namespace           = "AWS/SageMaker"
  metric_name         = "Invocation4XXErrors"
  dimensions          = local.endpoint_dims
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 2
  threshold           = 10
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.tier["p4"].arn]
}

output "alarm_names" {
  description = "Every alarm this stack owns (all contain 'northstar')"
  value = [
    aws_cloudwatch_metric_alarm.endpoint_5xx.alarm_name,
    aws_cloudwatch_metric_alarm.latency_p95_critical.alarm_name,
    aws_cloudwatch_metric_alarm.latency_p95_high.alarm_name,
    aws_cloudwatch_metric_alarm.churn_volume_drop.alarm_name,
    aws_cloudwatch_metric_alarm.drift_detected.alarm_name,
    aws_cloudwatch_metric_alarm.cpu_high.alarm_name,
    aws_cloudwatch_metric_alarm.glue_failed.alarm_name,
    aws_cloudwatch_metric_alarm.memory_high.alarm_name,
    aws_cloudwatch_metric_alarm.endpoint_4xx.alarm_name,
  ]
}

output "tier_topic_arns" {
  description = "SNS topic per severity tier"
  value       = { for k, t in aws_sns_topic.tier : k => t.arn }
}
