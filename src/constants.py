import os

#######################################
# Environment Variables              #
#######################################
# All injected by Terraform (terraform/infra/main.tf). See .env.example.
AWS_REGION = os.environ.get("REGION")
BOT_PUBLIC_KEY = os.environ.get("PUBLIC_KEY")
DYNAMODB_TABLE_NAME = os.environ.get("DYNAMODB_TABLE_NAME")
SQS_DEFERRED_WORKER_QUEUE_URL = os.environ.get("DEFERRED_WORKER_QUEUE_URL")

########################################
# Discord Data Constants              #
########################################
# Discord expects to see this response to its "ping pong" verification request
PING_PONG_RESPONSE = { "type": 1 }

# Buttons and modals are routed by the part of their custom_id before the first
# separator, e.g. "event-details|<organizer_id>|<event_id>".
CUSTOM_ID_SEPARATOR = "|"

########################################
# Site                                 #
########################################
# The events page every save reply links to. One constant: replace <site> with
# the site's address once it has one.
EVENTS_PAGE_URL = "https://<site>/events/"
