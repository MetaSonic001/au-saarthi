# ---- KMS key for everything this stack stores ----
resource "aws_kms_key" "main" {
  description         = "${local.name} data"
  enable_key_rotation = true
}

resource "aws_kms_alias" "main" {
  name          = "alias/${local.name}"
  target_key_id = aws_kms_key.main.key_id
}

# ---- PostgreSQL: pages, crawl runs, facts, conflicts, masked interactions, config versions, audit ----
resource "aws_db_subnet_group" "main" {
  name       = local.name
  subnet_ids = aws_subnet.private[*].id
}

resource "aws_db_instance" "main" {
  identifier                      = local.name
  engine                          = "postgres"
  engine_version                  = "17"
  instance_class                  = var.db_instance_class
  allocated_storage               = 20
  max_allocated_storage           = 100
  storage_encrypted               = true
  kms_key_id                      = aws_kms_key.main.arn
  db_name                         = "saarthi"
  username                        = "saarthi"
  manage_master_user_password     = true
  master_user_secret_kms_key_id   = aws_kms_key.main.arn
  db_subnet_group_name            = aws_db_subnet_group.main.name
  vpc_security_group_ids          = [aws_security_group.data.id]
  multi_az                        = var.db_multi_az
  backup_retention_period         = var.env == "prod" ? 14 : 3
  deletion_protection             = var.env == "prod"
  skip_final_snapshot             = var.env != "prod"
  final_snapshot_identifier       = var.env == "prod" ? "${local.name}-final" : null
  performance_insights_enabled    = true
  performance_insights_kms_key_id = aws_kms_key.main.arn
  auto_minor_version_upgrade      = true
  enabled_cloudwatch_logs_exports = ["postgresql"]
  copy_tags_to_snapshot           = true
}

# ---- Valkey (serverless): sessions, answer cache, rate limits ----
resource "aws_elasticache_serverless_cache" "main" {
  engine               = "valkey"
  name                 = local.name
  major_engine_version = "8"
  kms_key_id           = aws_kms_key.main.arn
  security_group_ids   = [aws_security_group.data.id]
  subnet_ids           = aws_subnet.private[*].id
  cache_usage_limits {
    data_storage {
      maximum = 1
      unit    = "GB"
    }
    ecpu_per_second {
      maximum = 5000
    }
  }
}

# ---- S3: raw page snapshots (audit trail of what the assistant read), versioned ----
resource "aws_s3_bucket" "raw" {
  bucket = "${local.name}-raw-${data.aws_caller_identity.me.account_id}"
}

resource "aws_s3_bucket_versioning" "raw" {
  bucket = aws_s3_bucket.raw.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "raw" {
  bucket = aws_s3_bucket.raw.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.main.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "raw" {
  bucket                  = aws_s3_bucket.raw.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "raw" {
  bucket = aws_s3_bucket.raw.id
  rule {
    id     = "old-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_transition {
      noncurrent_days = 30
      storage_class   = "STANDARD_IA"
    }
    noncurrent_version_expiration { noncurrent_days = 400 }
  }
}

# ---- Secrets: LLM key and admin settings live here, never in task definitions ----
resource "aws_secretsmanager_secret" "llm" {
  name       = "${local.name}/llm-api-key"
  kms_key_id = aws_kms_key.main.arn
}

# ---- EFS for Qdrant's storage (the vector index), backed up by AWS Backup ----
resource "aws_efs_file_system" "qdrant" {
  encrypted        = true
  kms_key_id       = aws_kms_key.main.arn
  performance_mode = "generalPurpose"
  throughput_mode  = "elastic"
  tags             = { Name = "${local.name}-qdrant" }
}

resource "aws_efs_mount_target" "qdrant" {
  count           = 2
  file_system_id  = aws_efs_file_system.qdrant.id
  subnet_id       = aws_subnet.private[count.index].id
  security_groups = [aws_security_group.data.id]
}

resource "aws_efs_access_point" "qdrant" {
  file_system_id = aws_efs_file_system.qdrant.id
  posix_user {
    uid = 1000
    gid = 1000
  }
  root_directory {
    path = "/qdrant"
    creation_info {
      owner_uid   = 1000
      owner_gid   = 1000
      permissions = "750"
    }
  }
}

resource "aws_efs_backup_policy" "qdrant" {
  file_system_id = aws_efs_file_system.qdrant.id
  backup_policy { status = "ENABLED" }
}
