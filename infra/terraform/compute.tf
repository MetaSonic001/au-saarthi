# ---- Container registry ----
resource "aws_ecr_repository" "api" {
  name                 = "au-saarthi"
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration { scan_on_push = true }
  encryption_configuration {
    encryption_type = "KMS"
    kms_key         = aws_kms_key.main.arn
  }
}

resource "aws_ecr_lifecycle_policy" "api" {
  repository = aws_ecr_repository.api.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "keep the last 30 images (rollback window)"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 30 }
      action       = { type = "expire" }
    }]
  })
}

locals {
  image             = "${aws_ecr_repository.api.repository_url}:${var.image_tag}"
  db_url_secret_arn = aws_db_instance.main.master_user_secret[0].secret_arn
  common_env = [
    { name = "SAARTHI_ENV", value = var.env },
    { name = "SAARTHI_LLM_PROVIDER", value = var.llm_provider },
    { name = "SAARTHI_LLM_BASE_URL", value = var.llm_base_url },
    { name = "SAARTHI_LLM_MODEL_ANSWER", value = var.llm_model_answer },
    { name = "SAARTHI_LLM_MODEL_FALLBACK", value = var.llm_model_fast },
    { name = "SAARTHI_LLM_MODEL_FAST", value = var.llm_model_fast },
    { name = "SAARTHI_BEDROCK_REGION", value = var.region },
    { name = "SAARTHI_DB_HOST", value = aws_db_instance.main.address },
    { name = "SAARTHI_DB_NAME", value = "saarthi" },
    { name = "SAARTHI_MODEL_CACHE_DIR", value = "/models" },
    { name = "SAARTHI_QDRANT_URL", value = "http://qdrant.${local.name}.local:6333" },
    { name = "SAARTHI_REDIS_URL", value = "rediss://${aws_elasticache_serverless_cache.main.endpoint[0].address}:6379/0" },
    { name = "SAARTHI_BLOB_STORE", value = "s3" },
    { name = "SAARTHI_S3_BUCKET", value = aws_s3_bucket.raw.bucket },
    { name = "SAARTHI_ALLOWED_ORIGINS", value = jsonencode(var.allowed_origins) },
    { name = "SAARTHI_ADMIN_OIDC_ISSUER", value = "https://cognito-idp.${var.region}.amazonaws.com/${aws_cognito_user_pool.admin.id}" },
    { name = "SAARTHI_ADMIN_OIDC_AUDIENCE", value = aws_cognito_user_pool_client.admin.id },
    { name = "SAARTHI_TRUSTED_PROXIES", value = "1" },
    { name = "SAARTHI_LOG_RETENTION_DAYS", value = tostring(var.log_retention_days) },
  ]
  common_secrets = [
    { name = "SAARTHI_LLM_API_KEY", valueFrom = aws_secretsmanager_secret.llm.arn },
    # RDS-managed master secret (rotated by AWS); the app builds its URL from host/name + these fields.
    { name = "SAARTHI_DB_USER", valueFrom = "${local.db_url_secret_arn}:username::" },
    { name = "SAARTHI_DB_PASSWORD", valueFrom = "${local.db_url_secret_arn}:password::" },
  ]
}

# ---- IAM ----
data "aws_iam_policy_document" "ecs_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "execution" {
  name               = "${local.name}-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy_attachment" "execution" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "execution_secrets" {
  role = aws_iam_role.execution.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = [aws_secretsmanager_secret.llm.arn, local.db_url_secret_arn] },
      { Effect = "Allow", Action = ["kms:Decrypt"], Resource = [aws_kms_key.main.arn] },
    ]
  })
}

resource "aws_iam_role" "task" {
  name               = "${local.name}-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy" "task" {
  role = aws_iam_role.task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject", "s3:ListBucket"], Resource = [aws_s3_bucket.raw.arn, "${aws_s3_bucket.raw.arn}/*"] },
      { Effect = "Allow", Action = ["kms:Decrypt", "kms:GenerateDataKey"], Resource = [aws_kms_key.main.arn] },
      # Only used when llm_provider = "bedrock"; scoped to this region.
      { Effect = "Allow", Action = ["bedrock:InvokeModel", "bedrock:Converse"], Resource = ["arn:aws:bedrock:${var.region}::foundation-model/*", "arn:aws:bedrock:${var.region}:${data.aws_caller_identity.me.account_id}:inference-profile/*"] },
      { Effect = "Allow", Action = ["elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite"], Resource = [aws_efs_file_system.qdrant.arn] },
    ]
  })
}

# ---- ECS ----
resource "aws_ecs_cluster" "main" {
  name = local.name
  setting {
    name  = "containerInsights"
    value = "enhanced"
  }
}

resource "aws_ecs_cluster_capacity_providers" "main" {
  cluster_name       = aws_ecs_cluster.main.name
  capacity_providers = ["FARGATE", "FARGATE_SPOT"]
}

resource "aws_cloudwatch_log_group" "app" {
  for_each          = toset(["api", "crawl", "qdrant"])
  name              = "/au-saarthi/${var.env}/${each.key}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.main.arn
}

resource "aws_service_discovery_private_dns_namespace" "main" {
  name = "${local.name}.local"
  vpc  = aws_vpc.main.id
}

resource "aws_service_discovery_service" "qdrant" {
  name = "qdrant"
  dns_config {
    namespace_id = aws_service_discovery_private_dns_namespace.main.id
    dns_records {
      type = "A"
      ttl  = 10
    }
  }
}

# Qdrant: one task, index on encrypted EFS (backed up). The index is rebuildable from S3 + PostgreSQL by
# `saarthi crawl --no-fetch --rebuild`, so a single task with fast restart meets the RTO; see RUNBOOK.md.
resource "aws_ecs_task_definition" "qdrant" {
  family                   = "${local.name}-qdrant"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 2048
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  runtime_platform {
    cpu_architecture        = "ARM64"
    operating_system_family = "LINUX"
  }
  volume {
    name = "storage"
    efs_volume_configuration {
      file_system_id     = aws_efs_file_system.qdrant.id
      transit_encryption = "ENABLED"
      authorization_config {
        access_point_id = aws_efs_access_point.qdrant.id
        iam             = "ENABLED"
      }
    }
  }
  container_definitions = jsonencode([{
    name         = "qdrant"
    image        = "qdrant/qdrant:v1.15.4"
    essential    = true
    portMappings = [{ containerPort = 6333, protocol = "tcp" }]
    mountPoints  = [{ sourceVolume = "storage", containerPath = "/qdrant/storage" }]
    environment  = [{ name = "QDRANT__TELEMETRY_DISABLED", value = "true" }]
    logConfiguration = {
      logDriver = "awslogs"
      options   = { awslogs-group = aws_cloudwatch_log_group.app["qdrant"].name, awslogs-region = var.region, awslogs-stream-prefix = "qdrant" }
    }
  }])
}

resource "aws_ecs_service" "qdrant" {
  name                   = "qdrant"
  cluster                = aws_ecs_cluster.main.id
  task_definition        = aws_ecs_task_definition.qdrant.arn
  desired_count          = 1
  launch_type            = "FARGATE"
  enable_execute_command = false
  # One writer on the EFS volume: stop the old task before starting the new one.
  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100
  network_configuration {
    subnets         = aws_subnet.private[*].id
    security_groups = [aws_security_group.data.id, aws_security_group.api.id]
  }
  service_registries { registry_arn = aws_service_discovery_service.qdrant.arn }
  depends_on = [aws_efs_mount_target.qdrant]
}

resource "aws_ecs_task_definition" "api" {
  family                   = "${local.name}-api"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.api_cpu
  memory                   = var.api_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  runtime_platform {
    cpu_architecture        = "ARM64"
    operating_system_family = "LINUX"
  }
  container_definitions = jsonencode([{
    name                   = "api"
    image                  = local.image
    essential              = true
    readonlyRootFilesystem = true
    portMappings           = [{ containerPort = 8000, protocol = "tcp" }]
    environment            = concat(local.common_env, [{ name = "SAARTHI_EXPOSE_METRICS", value = "false" }])
    secrets                = local.common_secrets
    mountPoints            = [{ sourceVolume = "tmp", containerPath = "/tmp" }, { sourceVolume = "data", containerPath = "/data" }]
    linuxParameters        = { initProcessEnabled = true, capabilities = { drop = ["ALL"] } }
    healthCheck = {
      command     = ["CMD-SHELL", "python -c \"import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=4).status==200 else 1)\""]
      interval    = 30
      timeout     = 5
      retries     = 3
      startPeriod = 90
    }
    logConfiguration = {
      logDriver = "awslogs"
      options   = { awslogs-group = aws_cloudwatch_log_group.app["api"].name, awslogs-region = var.region, awslogs-stream-prefix = "api" }
    }
  }])
  volume { name = "tmp" }
  volume { name = "data" }
}

resource "aws_ecs_service" "api" {
  name                              = "api"
  cluster                           = aws_ecs_cluster.main.id
  task_definition                   = aws_ecs_task_definition.api.arn
  desired_count                     = var.api_min_tasks
  launch_type                       = "FARGATE"
  health_check_grace_period_seconds = 120
  enable_execute_command            = false
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  network_configuration {
    subnets         = aws_subnet.private[*].id
    security_groups = [aws_security_group.api.id]
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.api.arn
    container_name   = "api"
    container_port   = 8000
  }
  lifecycle { ignore_changes = [desired_count] }
  depends_on = [aws_lb_listener.https]
}

resource "aws_appautoscaling_target" "api" {
  service_namespace  = "ecs"
  resource_id        = "service/${aws_ecs_cluster.main.name}/${aws_ecs_service.api.name}"
  scalable_dimension = "ecs:service:DesiredCount"
  min_capacity       = var.api_min_tasks
  max_capacity       = var.api_max_tasks
}

resource "aws_appautoscaling_policy" "api_cpu" {
  name               = "${local.name}-cpu"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.api.service_namespace
  resource_id        = aws_appautoscaling_target.api.resource_id
  scalable_dimension = aws_appautoscaling_target.api.scalable_dimension
  target_tracking_scaling_policy_configuration {
    target_value       = 55
    scale_in_cooldown  = 300
    scale_out_cooldown = 60
    predefined_metric_specification { predefined_metric_type = "ECSServiceAverageCPUUtilization" }
  }
}

# ---- Nightly crawl: EventBridge Scheduler → ECS RunTask (same image, `saarthi crawl --changed`) ----
resource "aws_ecs_task_definition" "crawl" {
  family                   = "${local.name}-crawl"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 4096
  memory                   = 8192
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  runtime_platform {
    cpu_architecture        = "ARM64"
    operating_system_family = "LINUX"
  }
  container_definitions = jsonencode([{
    name        = "crawl"
    image       = local.image
    essential   = true
    command     = ["saarthi", "crawl", "--changed", "--trigger", "schedule"]
    environment = local.common_env
    secrets     = local.common_secrets
    logConfiguration = {
      logDriver = "awslogs"
      options   = { awslogs-group = aws_cloudwatch_log_group.app["crawl"].name, awslogs-region = var.region, awslogs-stream-prefix = "crawl" }
    }
  }])
  ephemeral_storage { size_in_gib = 30 }
}

resource "aws_iam_role" "scheduler" {
  name = "${local.name}-scheduler"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "scheduler.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy" "scheduler" {
  role = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["ecs:RunTask"], Resource = [trimsuffix(aws_ecs_task_definition.crawl.arn, ":${aws_ecs_task_definition.crawl.revision}")] },
      { Effect = "Allow", Action = ["iam:PassRole"], Resource = [aws_iam_role.execution.arn, aws_iam_role.task.arn] },
    ]
  })
}

resource "aws_scheduler_schedule" "crawl" {
  name                         = "${local.name}-nightly-crawl"
  schedule_expression          = var.crawl_schedule
  schedule_expression_timezone = "Asia/Kolkata"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_ecs_cluster.main.arn
    role_arn = aws_iam_role.scheduler.arn
    ecs_parameters {
      task_definition_arn = trimsuffix(aws_ecs_task_definition.crawl.arn, ":${aws_ecs_task_definition.crawl.revision}")
      launch_type         = "FARGATE"
      network_configuration {
        subnets          = aws_subnet.private[*].id
        security_groups  = [aws_security_group.api.id]
        assign_public_ip = false
      }
    }
    retry_policy {
      maximum_retry_attempts       = 2
      maximum_event_age_in_seconds = 3600
    }
  }
}

# ---- ALB + WAF ----
resource "aws_s3_bucket" "alb_logs" {
  bucket        = "${local.name}-alb-logs-${data.aws_caller_identity.me.account_id}"
  force_destroy = var.env != "prod"
}

resource "aws_s3_bucket_lifecycle_configuration" "alb_logs" {
  bucket = aws_s3_bucket.alb_logs.id
  rule {
    id     = "expire"
    status = "Enabled"
    filter {}
    expiration { days = 90 }
  }
}

resource "aws_s3_bucket_public_access_block" "alb_logs" {
  bucket                  = aws_s3_bucket.alb_logs.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

data "aws_elb_service_account" "main" {}

resource "aws_s3_bucket_policy" "alb_logs" {
  bucket = aws_s3_bucket.alb_logs.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { AWS = data.aws_elb_service_account.main.arn }
      Action    = "s3:PutObject"
      Resource  = "${aws_s3_bucket.alb_logs.arn}/*"
    }]
  })
}

resource "aws_lb" "api" {
  name                       = local.name
  load_balancer_type         = "application"
  internal                   = false
  subnets                    = aws_subnet.public[*].id
  security_groups            = [aws_security_group.alb.id]
  drop_invalid_header_fields = true
  idle_timeout               = 75 # SSE answers stream for a few seconds
  enable_deletion_protection = var.env == "prod"
  access_logs {
    bucket  = aws_s3_bucket.alb_logs.bucket
    enabled = true
  }
}

resource "aws_lb_target_group" "api" {
  name                 = "${local.name}-api"
  port                 = 8000
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = aws_vpc.main.id
  deregistration_delay = 30
  health_check {
    path                = "/readyz"
    matcher             = "200"
    interval            = 15
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
}

resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.api.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.api_certificate_arn
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }
}

# /metrics is internal only.
resource "aws_lb_listener_rule" "deny_metrics" {
  listener_arn = aws_lb_listener.https.arn
  priority     = 10
  condition {
    path_pattern { values = ["/metrics", "/metrics/*"] }
  }
  action {
    type = "fixed-response"
    fixed_response {
      content_type = "text/plain"
      message_body = "not found"
      status_code  = "404"
    }
  }
}

resource "aws_wafv2_web_acl" "api" {
  name  = local.name
  scope = "REGIONAL"
  default_action {
    allow {}
  }
  visibility_config {
    cloudwatch_metrics_enabled = true
    metric_name                = local.name
    sampled_requests_enabled   = true
  }

  dynamic "rule" {
    for_each = { AWSManagedRulesCommonRuleSet = 10, AWSManagedRulesKnownBadInputsRuleSet = 20, AWSManagedRulesAmazonIpReputationList = 30, AWSManagedRulesAnonymousIpList = 40 }
    content {
      name     = rule.key
      priority = rule.value
      override_action {
        none {}
      }
      statement {
        managed_rule_group_statement {
          name        = rule.key
          vendor_name = "AWS"
          # Voice uploads are multipart bodies larger than the common rule set's 8 KB body check.
          dynamic "rule_action_override" {
            for_each = rule.key == "AWSManagedRulesCommonRuleSet" ? ["SizeRestrictions_BODY"] : []
            content {
              name = rule_action_override.value
              action_to_use {
                count {}
              }
            }
          }
        }
      }
      visibility_config {
        cloudwatch_metrics_enabled = true
        metric_name                = rule.key
        sampled_requests_enabled   = true
      }
    }
  }

  # Per-IP rate limit in front of the app's own per-session limit.
  rule {
    name     = "rate-per-ip"
    priority = 50
    action {
      block {}
    }
    statement {
      rate_based_statement {
        limit              = 300
        aggregate_key_type = "IP"
      }
    }
    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "rate-per-ip"
      sampled_requests_enabled   = true
    }
  }

  # One program asking from many addresses: counted together by its TLS fingerprint and network. Real customers on one
  # phone network share both, so the limit is far above a busy hour and it only counts until an attack is seen
  # (waf_fingerprint_block = true).
  rule {
    name     = "rate-per-client-kind"
    priority = 55
    action {
      dynamic "count" {
        for_each = var.waf_fingerprint_block ? [] : [1]
        content {}
      }
      dynamic "block" {
        for_each = var.waf_fingerprint_block ? [1] : []
        content {}
      }
    }
    statement {
      rate_based_statement {
        limit              = 3000
        aggregate_key_type = "CUSTOM_KEYS"
        custom_key {
          ja4_fingerprint { fallback_behavior = "NO_MATCH" } # no fingerprint: left to the other rules
        }
        custom_key {
          asn {}
        }
        scope_down_statement {
          byte_match_statement {
            search_string         = "/v1/chat"
            positional_constraint = "STARTS_WITH"
            field_to_match {
              uri_path {}
            }
            text_transformation {
              priority = 0
              type     = "NONE"
            }
          }
        }
      }
    }
    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "rate-per-client-kind"
      sampled_requests_enabled   = true
    }
  }

  # Admin API only from allowed networks is enforced by OIDC; additionally geo-restrict it to India.
  rule {
    name     = "admin-india-only"
    priority = 60
    action {
      block {}
    }
    statement {
      and_statement {
        statement {
          byte_match_statement {
            search_string         = "/v1/admin"
            positional_constraint = "STARTS_WITH"
            field_to_match {
              uri_path {}
            }
            text_transformation {
              priority = 0
              type     = "NONE"
            }
          }
        }
        statement {
          not_statement {
            statement {
              geo_match_statement { country_codes = ["IN"] }
            }
          }
        }
      }
    }
    visibility_config {
      cloudwatch_metrics_enabled = true
      metric_name                = "admin-india-only"
      sampled_requests_enabled   = true
    }
  }
}

resource "aws_wafv2_web_acl_association" "api" {
  resource_arn = aws_lb.api.arn
  web_acl_arn  = aws_wafv2_web_acl.api.arn
}
