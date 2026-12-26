variable "env" {
  description = "dev | test | prod"
  type        = string
  validation {
    condition     = contains(["dev", "test", "prod"], var.env)
    error_message = "env must be dev, test or prod"
  }
}
variable "region" {
  type    = string
  default = "ap-south-1"
}
variable "vpc_cidr" {
  type    = string
  default = "10.40.0.0/16"
}
variable "image_tag" {
  description = "ECR image tag to run (CI sets the git SHA)"
  type        = string
}
variable "api_domain" {
  description = "e.g. saarthi-api.au.bank.in"
  type        = string
}
variable "api_certificate_arn" {
  description = "ACM certificate (ap-south-1) for api_domain"
  type        = string
}
variable "cdn_domain" {
  description = "e.g. saarthi-cdn.au.bank.in (widget script); empty = CloudFront default domain"
  type        = string
  default     = ""
}
variable "cdn_certificate_arn" {
  description = "ACM certificate in us-east-1 for cdn_domain"
  type        = string
  default     = ""
}
variable "allowed_origins" {
  description = "Sites allowed to embed the widget (CORS)"
  type        = list(string)
  default     = ["https://www.au.bank.in"]
}
variable "llm_base_url" {
  description = "OpenAI-compatible endpoint (GPT Luna); leave empty with llm_provider=bedrock"
  type        = string
  default     = "https://api.openai.com/v1"
}
variable "llm_provider" {
  type    = string
  default = "openai_compat"
}
variable "llm_model_answer" {
  type    = string
  default = "gpt-luna"
}
variable "llm_model_fast" {
  type    = string
  default = "gpt-luna-mini"
}
variable "api_cpu" {
  type    = number
  default = 2048
}
variable "api_memory" { # the embedding model needs about 2.2 GB, the name finder 0.3 GB
  type    = number
  default = 6144
}
variable "waf_fingerprint_block" { # false: count and alarm only; true during an attack from many addresses
  type    = bool
  default = false
}
variable "api_min_tasks" {
  type    = number
  default = 1
}
variable "api_max_tasks" {
  type    = number
  default = 4
}
variable "db_instance_class" {
  type    = string
  default = "db.t4g.micro"
}
variable "db_multi_az" {
  type    = bool
  default = false
}
variable "nat_per_az" {
  description = "One NAT gateway per AZ (HA, prod) or one shared (cheaper, dev/test)"
  type        = bool
  default     = false
}
variable "crawl_schedule" {
  description = "EventBridge Scheduler cron, Asia/Kolkata time zone"
  type        = string
  default     = "cron(0 2 * * ? *)"
}
variable "log_retention_days" {
  type    = number
  default = 30
}
variable "alarm_email" {
  type    = string
  default = ""
}
variable "monthly_budget_usd" {
  type    = number
  default = 300
}
variable "admin_callback_urls" {
  type    = list(string)
  default = []
}
variable "llm_model_judge" {
  description = "Offline judge model: a different family from the answer model"
  type        = string
  default     = "gpt-luna-mini"
}
variable "judge_sample" {
  type    = number
  default = 100
}
variable "interface_endpoints" {
  description = "Private VPC endpoints for ECR, logs, Secrets Manager, Bedrock (prod: true)"
  type        = bool
  default     = true
}
