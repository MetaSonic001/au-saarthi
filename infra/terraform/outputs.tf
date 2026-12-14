output "api_url" {
  value = "https://${var.api_domain}"
}
output "alb_dns_name" {
  description = "Point api_domain (CNAME / alias) here"
  value       = aws_lb.api.dns_name
}
output "widget_cdn_domain" {
  value = var.cdn_domain != "" ? var.cdn_domain : aws_cloudfront_distribution.widget.domain_name
}
output "widget_bucket" {
  value = aws_s3_bucket.widget.bucket
}
output "embed_snippet" {
  description = "What AU adds to its pages"
  value       = "<script src=\"https://${var.cdn_domain != "" ? var.cdn_domain : aws_cloudfront_distribution.widget.domain_name}/loader.js\" data-api=\"https://${var.api_domain}\" defer></script>"
}
output "csp_additions" {
  description = "AU's Content-Security-Policy must allow these"
  value = {
    "script-src"  = "https://${var.cdn_domain != "" ? var.cdn_domain : aws_cloudfront_distribution.widget.domain_name}"
    "connect-src" = "https://${var.api_domain}"
  }
}
output "ecr_repository" {
  value = aws_ecr_repository.api.repository_url
}
output "llm_secret_arn" {
  description = "Put the GPT Luna (or other) API key here once: aws secretsmanager put-secret-value"
  value       = aws_secretsmanager_secret.llm.arn
}
output "admin_cognito" {
  value = {
    issuer    = "https://cognito-idp.${var.region}.amazonaws.com/${aws_cognito_user_pool.admin.id}"
    client_id = aws_cognito_user_pool_client.admin.id
    domain    = "https://${aws_cognito_user_pool_domain.admin.domain}.auth.${var.region}.amazoncognito.com"
  }
}
output "alerts_topic" {
  value = aws_sns_topic.alerts.arn
}
output "crawler_egress_ips" {
  description = "Fixed public IPs the nightly crawler uses (NAT). AU's Cloudflare allow-lists these + the crawler user agent."
  value       = aws_eip.nat[*].public_ip
}
