import os


# All injected by Terraform (terraform/infra/deferred_worker.tf). See .env.example.
AWS_REGION = os.environ.get("REGION")
DYNAMODB_TABLE_NAME = os.environ.get("DYNAMODB_TABLE_NAME")
STARTGG_SECRET_NAME = os.environ.get("STARTGG_SECRET_NAME")
