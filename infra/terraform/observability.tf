# ---- Alarms, budget, dashboard ----
resource "aws_sns_topic" "alerts" {
  name              = "${local.name}-alerts"
  kms_master_key_id = aws_kms_key.main.id
}

resource "aws_sns_topic_subscription" "email" {
  count     = var.alarm_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

locals {
  alb_dim = { LoadBalancer = aws_lb.api.arn_suffix, TargetGroup = aws_lb_target_group.api.arn_suffix }
}

resource "aws_cloudwatch_metric_alarm" "api_5xx" {
  alarm_name          = "${local.name}-api-5xx"
  alarm_description   = "API errors above 2% for 10 minutes"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  threshold           = 2
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
  treat_missing_data  = "notBreaching"
  metric_query {
    id          = "rate"
    expression  = "100 * errors / MAX([errors, requests])"
    label       = "5xx %"
    return_data = true
  }
  metric_query {
    id = "errors"
    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "HTTPCode_Target_5XX_Count"
      period      = 300
      stat        = "Sum"
      dimensions  = local.alb_dim
    }
  }
  metric_query {
    id = "requests"
    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "RequestCount"
      period      = 300
      stat        = "Sum"
      dimensions  = local.alb_dim
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "api_latency" {
  alarm_name          = "${local.name}-api-p95-latency"
  alarm_description   = "p95 response time above 8 s (answers stream; first status arrives sooner)"
  namespace           = "AWS/ApplicationELB"
  metric_name         = "TargetResponseTime"
  extended_statistic  = "p95"
  dimensions          = local.alb_dim
  period              = 300
  evaluation_periods  = 3
  threshold           = 8
  comparison_operator = "GreaterThanThreshold"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  treat_missing_data  = "notBreaching"
}

resource "aws_cloudwatch_metric_alarm" "no_healthy_tasks" {
  alarm_name          = "${local.name}-api-unhealthy"
  namespace           = "AWS/ApplicationELB"
  metric_name         = "HealthyHostCount"
  dimensions          = local.alb_dim
  statistic           = "Minimum"
  period              = 60
  evaluation_periods  = 3
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

# The nightly crawl logs "crawl.done ... status=failed" or never finishes: both alert.
resource "aws_cloudwatch_log_metric_filter" "crawl_failed" {
  name           = "${local.name}-crawl-failed"
  log_group_name = aws_cloudwatch_log_group.app["crawl"].name
  pattern        = "?\"crawl.failed\" ?\"status=failed\""
  metric_transformation {
    name      = "CrawlFailed"
    namespace = "AUSaarthi/${var.env}"
    value     = "1"
  }
}

resource "aws_cloudwatch_log_metric_filter" "crawl_done" {
  name           = "${local.name}-crawl-done"
  log_group_name = aws_cloudwatch_log_group.app["crawl"].name
  pattern        = "\"crawl.done\""
  metric_transformation {
    name      = "CrawlDone"
    namespace = "AUSaarthi/${var.env}"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "crawl_failed" {
  alarm_name          = "${local.name}-crawl-failed"
  namespace           = "AUSaarthi/${var.env}"
  metric_name         = "CrawlFailed"
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "crawl_missing" {
  alarm_name          = "${local.name}-crawl-missed-24h"
  alarm_description   = "No successful crawl in 26 hours (PS: refresh at least every 24 h)"
  namespace           = "AUSaarthi/${var.env}"
  metric_name         = "CrawlDone"
  statistic           = "Sum"
  period              = 86400 # CloudWatch max for a single period; fires if no crawl finished in the last day
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

resource "aws_budgets_budget" "monthly" {
  name         = "${local.name}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"
  cost_filter {
    name   = "TagKeyValue"
    values = [format("user:Environment$%s", var.env)]
  }
  dynamic "notification" {
    for_each = var.alarm_email == "" ? [] : [80, 100]
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      notification_type          = notification.value == 100 ? "FORECASTED" : "ACTUAL"
      subscriber_email_addresses = [var.alarm_email]
    }
  }
}

resource "aws_cloudwatch_dashboard" "main" {
  dashboard_name = local.name
  dashboard_body = jsonencode({
    widgets = [
      { type = "metric", x = 0, y = 0, width = 12, height = 6, properties = { title = "Requests & 5xx", region = var.region, stat = "Sum", period = 300, metrics = [["AWS/ApplicationELB", "RequestCount", "LoadBalancer", aws_lb.api.arn_suffix], [".", "HTTPCode_Target_5XX_Count", ".", "."]] } },
      { type = "metric", x = 12, y = 0, width = 12, height = 6, properties = { title = "p50 / p95 latency (s)", region = var.region, period = 300, metrics = [["AWS/ApplicationELB", "TargetResponseTime", "LoadBalancer", aws_lb.api.arn_suffix, { stat = "p50" }], ["...", { stat = "p95" }]] } },
      { type = "metric", x = 0, y = 6, width = 12, height = 6, properties = { title = "API CPU / memory %", region = var.region, period = 300, stat = "Average", metrics = [["AWS/ECS", "CPUUtilization", "ClusterName", aws_ecs_cluster.main.name, "ServiceName", "api"], [".", "MemoryUtilization", ".", ".", ".", "."]] } },
      { type = "metric", x = 12, y = 6, width = 12, height = 6, properties = { title = "WAF blocked", region = var.region, period = 300, stat = "Sum", metrics = [["AWS/WAFV2", "BlockedRequests", "WebACL", local.name, "Rule", "ALL", "Region", var.region]] } },
    ]
  })
}
