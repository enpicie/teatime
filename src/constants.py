import os

#######################################
# Environment Variables              #
#######################################
# All injected by Terraform (terraform/infra/main.tf). See .env.example.
AWS_REGION = os.environ.get("REGION")
BOT_PUBLIC_KEY = os.environ.get("PUBLIC_KEY")
DYNAMODB_TABLE_NAME = os.environ.get("DYNAMODB_TABLE_NAME")
SQS_DEFERRED_WORKER_QUEUE_URL = os.environ.get("DEFERRED_WORKER_QUEUE_URL")
# Who may use the bot is the config item in the table (utils/permissions_helper.py).
# The domain hand-set images are served from (terraform/infra/images.tf): an
# image on it was set by hand; one on images.start.gg came from start.gg.
# MIRROR: jobs/deferred_worker/worker_constants.py IMAGES_HOST — keep in sync.
IMAGES_HOST = os.environ.get("IMAGES_HOST")

########################################
# Discord Data Constants              #
########################################
# Discord expects to see this response to its "ping pong" verification request
PING_PONG_RESPONSE = { "type": 1 }

# Buttons and modals are routed by the part of their custom_id before the first
# separator, e.g. "event-details|<owner_id>|<event_id>".
CUSTOM_ID_SEPARATOR = "|"
