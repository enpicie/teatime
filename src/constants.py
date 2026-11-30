import os

#######################################
# Environment Variables              #
#######################################
# All injected by Terraform (terraform/infra/main.tf). See .env.example.
AWS_REGION = os.environ.get("REGION")
BOT_PUBLIC_KEY = os.environ.get("PUBLIC_KEY")
DYNAMODB_TABLE_NAME = os.environ.get("DYNAMODB_TABLE_NAME")

########################################
# Discord Data Constants              #
########################################
# Discord expects to see this response to its "ping pong" verification request
PING_PONG_RESPONSE = { "type": 1 }
