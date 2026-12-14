# ---- Nightly quality job: LLM-as-judge on a sample of yesterday's answers → admin "Fix suggestions" ----
resource "aws_ecs_task_definition" "judge" {
  family                   = "${local.name}-judge"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 512
  memory                   = 1024
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  runtime_platform {
    cpu_architecture        = "ARM64"
    operating_system_family = "LINUX"
  }
  container_definitions = jsonencode([{
    name        = "judge"
    image       = local.image
    essential   = true
    command     = ["saarthi", "judge", "--days", "1", "--sample", tostring(var.judge_sample)]
    environment = concat(local.common_env, [{ name = "SAARTHI_LLM_MODEL_JUDGE", value = var.llm_model_judge }])
    secrets     = local.common_secrets
    logConfiguration = {
      logDriver = "awslogs"
      options   = { awslogs-group = aws_cloudwatch_log_group.app["crawl"].name, awslogs-region = var.region, awslogs-stream-prefix = "judge" }
    }
  }])
}

resource "aws_iam_role_policy" "scheduler_judge" {
  role = aws_iam_role.scheduler.id
  name = "judge"
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = ["ecs:RunTask"], Resource = [trimsuffix(aws_ecs_task_definition.judge.arn, ":${aws_ecs_task_definition.judge.revision}")] }]
  })
}

resource "aws_scheduler_schedule" "judge" {
  name                         = "${local.name}-nightly-judge"
  schedule_expression          = "cron(30 4 * * ? *)" # after the crawl, before business hours (IST)
  schedule_expression_timezone = "Asia/Kolkata"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_ecs_cluster.main.arn
    role_arn = aws_iam_role.scheduler.arn
    ecs_parameters {
      task_definition_arn = trimsuffix(aws_ecs_task_definition.judge.arn, ":${aws_ecs_task_definition.judge.revision}")
      launch_type         = "FARGATE"
      network_configuration {
        subnets          = aws_subnet.private[*].id
        security_groups  = [aws_security_group.api.id]
        assign_public_ip = false
      }
    }
  }
}

# Log retention (DPDP / storage limitation): purge masked interaction logs older than log_retention_days.
resource "aws_ecs_task_definition" "purge" {
  family                   = "${local.name}-purge"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn
  runtime_platform {
    cpu_architecture        = "ARM64"
    operating_system_family = "LINUX"
  }
  container_definitions = jsonencode([{
    name        = "purge"
    image       = local.image
    essential   = true
    command     = ["saarthi", "purge"]
    environment = local.common_env
    secrets     = local.common_secrets
    logConfiguration = {
      logDriver = "awslogs"
      options   = { awslogs-group = aws_cloudwatch_log_group.app["crawl"].name, awslogs-region = var.region, awslogs-stream-prefix = "purge" }
    }
  }])
}

resource "aws_iam_role_policy" "scheduler_purge" {
  role = aws_iam_role.scheduler.id
  name = "purge"
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = ["ecs:RunTask"], Resource = [trimsuffix(aws_ecs_task_definition.purge.arn, ":${aws_ecs_task_definition.purge.revision}")] }]
  })
}

resource "aws_scheduler_schedule" "purge" {
  name                         = "${local.name}-daily-purge"
  schedule_expression          = "cron(0 5 * * ? *)"
  schedule_expression_timezone = "Asia/Kolkata"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_ecs_cluster.main.arn
    role_arn = aws_iam_role.scheduler.arn
    ecs_parameters {
      task_definition_arn = trimsuffix(aws_ecs_task_definition.purge.arn, ":${aws_ecs_task_definition.purge.revision}")
      launch_type         = "FARGATE"
      network_configuration {
        subnets          = aws_subnet.private[*].id
        security_groups  = [aws_security_group.api.id]
        assign_public_ip = false
      }
    }
  }
}
