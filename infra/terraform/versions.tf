terraform {
  required_version = ">= 1.9"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
  # Remote state per environment: terraform init -backend-config=envs/<env>.backend.hcl
  backend "s3" {}
}

provider "aws" {
  region = var.region
  default_tags {
    tags = {
      Project     = "au-saarthi"
      Environment = var.env
      ManagedBy   = "terraform"
      DataClass   = "public-content-and-masked-logs"
    }
  }
}

# CloudFront WAF and certificates must live in us-east-1.
provider "aws" {
  alias  = "us_east_1"
  region = "us-east-1"
}

data "aws_caller_identity" "me" {}
data "aws_availability_zones" "az" { state = "available" }
