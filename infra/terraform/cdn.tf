# ---- Widget CDN: private S3 + CloudFront (Origin Access Control). AU's pages load loader.js / saarthi.js from here. ----
resource "aws_s3_bucket" "widget" {
  bucket        = "${local.name}-widget-${data.aws_caller_identity.me.account_id}"
  force_destroy = var.env != "prod"
}

resource "aws_s3_bucket_versioning" "widget" {
  bucket = aws_s3_bucket.widget.id
  versioning_configuration { status = "Enabled" } # rollback = restore the previous object versions
}

resource "aws_s3_bucket_public_access_block" "widget" {
  bucket                  = aws_s3_bucket.widget.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "widget" {
  bucket = aws_s3_bucket.widget.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" } # CloudFront OAC + SSE-S3: no KMS grant needed
  }
}

resource "aws_cloudfront_origin_access_control" "widget" {
  name                              = "${local.name}-widget"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

resource "aws_cloudfront_response_headers_policy" "widget" {
  name = "${local.name}-widget"
  cors_config {
    access_control_allow_credentials = false
    access_control_allow_headers { items = ["*"] }
    access_control_allow_methods { items = ["GET", "HEAD"] }
    access_control_allow_origins { items = var.allowed_origins }
    origin_override = true
  }
  security_headers_config {
    content_type_options { override = true }
    strict_transport_security {
      access_control_max_age_sec = 31536000
      include_subdomains         = true
      override                   = true
    }
    referrer_policy {
      referrer_policy = "strict-origin-when-cross-origin"
      override        = true
    }
  }
}

data "aws_cloudfront_cache_policy" "optimized" { name = "Managed-CachingOptimized" }

resource "aws_cloudfront_distribution" "widget" {
  enabled         = true
  is_ipv6_enabled = true
  comment         = "AU Saarthi widget (${var.env})"
  aliases         = var.cdn_domain == "" ? [] : [var.cdn_domain]
  price_class     = "PriceClass_200" # includes India edge locations
  http_version    = "http2and3"

  origin {
    domain_name              = aws_s3_bucket.widget.bucket_regional_domain_name
    origin_id                = "widget"
    origin_access_control_id = aws_cloudfront_origin_access_control.widget.id
  }

  default_cache_behavior {
    target_origin_id           = "widget"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD", "OPTIONS"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.optimized.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.widget.id
  }

  restrictions {
    geo_restriction { restriction_type = "none" }
  }

  viewer_certificate {
    cloudfront_default_certificate = var.cdn_domain == ""
    acm_certificate_arn            = var.cdn_domain == "" ? null : var.cdn_certificate_arn
    ssl_support_method             = var.cdn_domain == "" ? null : "sni-only"
    minimum_protocol_version       = var.cdn_domain == "" ? "TLSv1" : "TLSv1.2_2021"
  }
}

resource "aws_s3_bucket_policy" "widget" {
  bucket = aws_s3_bucket.widget.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "cloudfront.amazonaws.com" }
      Action    = "s3:GetObject"
      Resource  = "${aws_s3_bucket.widget.arn}/*"
      Condition = { StringEquals = { "AWS:SourceArn" = aws_cloudfront_distribution.widget.arn } }
    }]
  })
}
