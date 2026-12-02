output "lambda_function_name" {
  description = "Name of the main bot Lambda function"
  value       = aws_lambda_function.bot_lambda.function_name
}

output "interactions_endpoint_url" {
  description = "Paste into Discord Developer Portal > General Information > Interactions Endpoint URL"
  value       = "${aws_apigatewayv2_stage.env_stage.invoke_url}/${var.app_name}"
}

output "dynamodb_table_name" {
  description = "Name of the bot's DynamoDB table"
  value       = aws_dynamodb_table.bot_table.name
}

output "dynamodb_stream_arn" {
  description = "ARN of the table's KEYS_ONLY stream, for sites that read the table to consume"
  value       = aws_dynamodb_table.bot_table.stream_arn
}

output "deferred_worker_queue_url" {
  description = "URL of the SQS queue feeding the deferred worker"
  value       = aws_sqs_queue.deferred_worker.url
}

output "deferred_worker_dlq_url" {
  description = "URL of the deferred worker's dead-letter queue"
  value       = aws_sqs_queue.deferred_worker_dlq.url
}

output "images_bucket_name" {
  description = "The private bucket hand-set event images are stored in"
  value       = aws_s3_bucket.images.bucket
}

output "images_base_url" {
  description = "Where hand-set event images are served from: a reader allows this host alongside images.start.gg"
  value       = "https://${aws_cloudfront_distribution.images.domain_name}"
}
