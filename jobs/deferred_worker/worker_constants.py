import os


# All injected by Terraform (terraform/infra/deferred_worker.tf). See .env.example.
AWS_REGION = os.environ.get("REGION")
DYNAMODB_TABLE_NAME = os.environ.get("DYNAMODB_TABLE_NAME")
STARTGG_SECRET_NAME = os.environ.get("STARTGG_SECRET_NAME")
# Hand-set images (terraform/infra/images.tf): the CloudFront distribution's
# domain, which marks an image as hand-set, and the bucket the worker stores to.
# MIRROR: src/constants.py IMAGES_HOST — keep in sync.
IMAGES_HOST = os.environ.get("IMAGES_HOST")
IMAGES_BUCKET = os.environ.get("IMAGES_BUCKET")
