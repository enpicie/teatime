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
