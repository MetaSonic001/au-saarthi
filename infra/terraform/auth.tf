# ---- Admin console sign-in: Cognito with mandatory MFA (or federate to the bank's IdP via SAML/OIDC) ----
resource "aws_cognito_user_pool" "admin" {
  name                     = "${local.name}-admin"
  mfa_configuration        = "ON"
  deletion_protection      = var.env == "prod" ? "ACTIVE" : "INACTIVE"
  auto_verified_attributes = ["email"]
  username_attributes      = ["email"]

  software_token_mfa_configuration { enabled = true }

  admin_create_user_config { allow_admin_create_user_only = true } # no self sign-up

  password_policy {
    minimum_length                   = 14
    require_lowercase                = true
    require_uppercase                = true
    require_numbers                  = true
    require_symbols                  = true
    temporary_password_validity_days = 1
  }

  account_recovery_setting {
    recovery_mechanism {
      name     = "admin_only"
      priority = 1
    }
  }

  # Threat protection (compromised-credential / adaptive auth) needs the Cognito Plus tier; enable it in prod
  # if the bank does not federate to its own IdP: user_pool_tier = "PLUS" + user_pool_add_ons { ... }.
}

resource "aws_cognito_user_pool_domain" "admin" {
  domain       = "${local.name}-admin-${substr(data.aws_caller_identity.me.account_id, 0, 6)}"
  user_pool_id = aws_cognito_user_pool.admin.id
}

resource "aws_cognito_user_pool_client" "admin" {
  name                                 = "${local.name}-admin-console"
  user_pool_id                         = aws_cognito_user_pool.admin.id
  generate_secret                      = false # browser app with PKCE
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid", "email"]
  callback_urls                        = length(var.admin_callback_urls) > 0 ? var.admin_callback_urls : ["https://${var.api_domain}/static/admin.html"]
  logout_urls                          = length(var.admin_callback_urls) > 0 ? var.admin_callback_urls : ["https://${var.api_domain}/static/admin.html"]
  supported_identity_providers         = ["COGNITO"]
  id_token_validity                    = 60
  access_token_validity                = 60
  refresh_token_validity               = 8
  token_validity_units {
    id_token      = "minutes"
    access_token  = "minutes"
    refresh_token = "hours"
  }
  prevent_user_existence_errors = "ENABLED"
}

# Only members of this group may use the admin API (checked by the API on every request).
resource "aws_cognito_user_group" "admin" {
  name         = "saarthi-admin"
  user_pool_id = aws_cognito_user_pool.admin.id
  description  = "Can change Saarthi config, kill switch, crawls, fixes and pins"
}
