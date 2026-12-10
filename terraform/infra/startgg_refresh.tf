# ── Feature: scheduled start.gg refresh ───────────────────────────────────────
# docs/events-design.md, "The weekly refresh" and "The hourly pass". Two EventBridge
# rules run a second Lambda from the deferred worker's zip and layer (no pipeline
# change): once a week it re-reads start.gg for every linked record and stamps
# synced_at; every hour, with the input {"pass": "hourly"}, it looks up only the
# online records whose current start has passed and writes only what changed.
#
# Releasing this file needs the deploy role (AWS_ROLE_ARN_LAMBDA_APIGW_DDB_SQS,
# tf-apigw-ddb-lambda-sqs) to have EventBridgeFullAccess first ("Where it lives").
# The rule/target/permission pattern follows tf-module-eventbridge-scheduled-lambda.

locals {
  startgg_refresh_name = "${var.app_name}-startgg-refresh"
}

# Its own role: Scan and UpdateItem on the table and the start.gg token. The
# worker's role also consumes the queue and puts and deletes items, which this
# job never needs. The LambdaExecutionRole- prefix is the only one the deploy
# role may create and pass.
resource "aws_iam_role" "startgg_refresh_role" {
  name = "LambdaExecutionRole-${local.startgg_refresh_name}-${var.deployment_env}"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "startgg_refresh_basic_execution" {
  role       = aws_iam_role.startgg_refresh_role.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "startgg_refresh_policy" {
  name = "LambdaRefreshPolicy-${local.startgg_refresh_name}-${var.deployment_env}"
  role = aws_iam_role.startgg_refresh_role.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadAndRefreshEvents"
        Effect   = "Allow"
        Action   = ["dynamodb:Scan", "dynamodb:UpdateItem"]
        Resource = aws_dynamodb_table.bot_table.arn
      },
      {
        Sid      = "GetStartggApiToken"
        Effect   = "Allow"
        Action   = "secretsmanager:GetSecretValue"
        Resource = aws_secretsmanager_secret.startgg_api_token.arn
      }
    ]
  })
}

resource "aws_lambda_function" "startgg_refresh" {
  function_name = "${local.startgg_refresh_name}-${var.deployment_env}"
  description   = "Weekly start.gg refresh of every linked event, and the hourly pass"
  s3_bucket     = data.aws_s3_bucket.lambda_bucket.id
  s3_key        = data.aws_s3_object.deferred_worker_zip_latest.key
  handler       = "startgg_refresh.handler"
  runtime       = "python${var.python_runtime}"
  architectures = [var.architecture]
  role          = aws_iam_role.startgg_refresh_role.arn
  # One record every 1.6 s plus start.gg's answers: a few dozen records take
  # minutes at most; 900 s is Lambda's ceiling. Kept under 30 minutes, the gap
  # between the weekly run's start (:00) and the hourly pass's (:30), so a run
  # that starts on time is over before the other starts.
  timeout     = 900
  memory_size = 256

  layers = [
    aws_lambda_layer_version.deferred_worker_layer.arn
  ]

  environment {
    variables = {
      REGION              = var.aws_region
      DYNAMODB_TABLE_NAME = aws_dynamodb_table.bot_table.name
      STARTGG_SECRET_NAME = aws_secretsmanager_secret.startgg_api_token.name
      IMAGES_HOST         = aws_cloudfront_distribution.images.domain_name
    }
  }

  source_code_hash = data.aws_s3_object.deferred_worker_zip_latest.etag
}

# Sundays at 10:00 UTC, which is 4am Central in winter and 5am in summer: a
# rule's cron is UTC only (docs/events-design.md, "The weekly refresh"). Cron format:
# https://docs.aws.amazon.com/eventbridge/latest/userguide/eb-scheduled-rule-pattern.html
resource "aws_cloudwatch_event_rule" "startgg_refresh_schedule" {
  name                = "${local.startgg_refresh_name}-schedule-${var.deployment_env}"
  description         = "Runs the weekly start.gg refresh"
  schedule_expression = "cron(0 10 ? * SUN *)"
}

resource "aws_cloudwatch_event_target" "startgg_refresh" {
  rule      = aws_cloudwatch_event_rule.startgg_refresh_schedule.name
  target_id = "${local.startgg_refresh_name}-target"
  arn       = aws_lambda_function.startgg_refresh.arn
}

resource "aws_lambda_permission" "startgg_refresh_eventbridge" {
  statement_id  = "AllowExecutionFromEventBridge"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.startgg_refresh.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.startgg_refresh_schedule.arn
}

# Every hour at minute 30, off the weekly run's start (docs/events-design.md,
# "The hourly pass"). Its input names the pass; the weekly rule sends none.
resource "aws_cloudwatch_event_rule" "startgg_refresh_hourly" {
  name                = "${local.startgg_refresh_name}-hourly-${var.deployment_env}"
  description         = "Runs the hourly pass of the start.gg refresh"
  schedule_expression = "cron(30 * * * ? *)"
}

resource "aws_cloudwatch_event_target" "startgg_refresh_hourly" {
  rule      = aws_cloudwatch_event_rule.startgg_refresh_hourly.name
  target_id = "${local.startgg_refresh_name}-hourly-target"
  arn       = aws_lambda_function.startgg_refresh.arn
  input     = jsonencode({ pass = "hourly" })
}

resource "aws_lambda_permission" "startgg_refresh_hourly_eventbridge" {
  statement_id  = "AllowExecutionFromEventBridgeHourly"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.startgg_refresh.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.startgg_refresh_hourly.arn
}

# An EventBridge rule invokes the Lambda asynchronously, and Lambda retries a
# failed asynchronous invocation twice by default; a run that timed out with
# start.gg down would run three times. The next run (week or hour) is the retry.
# https://docs.aws.amazon.com/lambda/latest/api/API_PutFunctionEventInvokeConfig.html
resource "aws_lambda_function_event_invoke_config" "startgg_refresh" {
  function_name          = aws_lambda_function.startgg_refresh.function_name
  maximum_retry_attempts = 0
}

output "startgg_refresh_function_name" {
  description = "The scheduled start.gg refresh Lambda; run it by hand with aws lambda invoke"
  value       = aws_lambda_function.startgg_refresh.function_name
}
