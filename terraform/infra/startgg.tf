# ── start.gg ────────────────────────────────────────────────────────────────
# The deferred worker reads a major's or regional's dates from start.gg with
# this token. Terraform creates the secret empty; Noah puts the token in by
# hand (README, Setup), so it never passes through GitHub or Terraform state.
# Until it has a value, lookups fail and events save without dates.
resource "aws_secretsmanager_secret" "startgg_api_token" {
  name        = "${var.app_name}-startgg-api-token-${var.deployment_env}"
  description = "start.gg API token for ${var.app_name}"
}

resource "aws_iam_role_policy" "deferred_worker_startgg_secret_policy" {
  name = "LambdaSecretsPolicy-${local.deferred_worker_name}-${var.deployment_env}"
  role = aws_iam_role.deferred_worker_role.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "GetStartggApiToken"
        Effect   = "Allow"
        Action   = "secretsmanager:GetSecretValue"
        Resource = aws_secretsmanager_secret.startgg_api_token.arn
      }
    ]
  })
}
