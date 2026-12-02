import json
import logging
import time

import worker_aws_client as aws_client
import worker_messages
import discord_followup
import startgg_lookup

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Every job whose work cannot finish inside Discord's 3-second interaction
# deadline. The bot Lambda answers with a placeholder and enqueues here
# (src/utils/deferred_dispatch.py); the key is the command_name it dispatched.
# MIRROR: src/commands/event/event_commands.py STARTGG_LOOKUP_JOB and
# src/commands/image/image_helper.py IMAGE_SET_JOB, IMAGE_REMOVE_JOB,
# IMAGE_CLEANUP_JOB — keep in sync.
def _image_job(name: str):
    """An image job, importing event_images (and through it Pillow) only when
    one runs: a missing or broken Pillow then fails image jobs alone, never the
    start.gg lookup. Unavailable, the job answers and writes nothing."""
    def run(details: dict, aws_services):
        try:
            import event_images
        except Exception as e:
            logger.error(f"[deferred_worker] image jobs unavailable: {type(e).__name__}: {e}")
            # image-cleanup has no reply: the removed event's files stay as orphans.
            return None if name == "handle_image_cleanup" else {"content": worker_messages.IMAGES_UNAVAILABLE}
        return getattr(event_images, name)(details, aws_services)
    return run


_COMMAND_HANDLERS = {
    "startgg-lookup": startgg_lookup.handle_startgg_lookup,
    "image-set": _image_job("handle_image_set"),
    "image-remove": _image_job("handle_image_remove"),
    "image-cleanup": _image_job("handle_image_cleanup"),
}


def _process_record(payload: dict) -> None:
    command_name = payload["command_name"]
    event_body = payload["event_body"]
    application_id = event_body["application_id"]
    interaction_token = event_body["token"]

    enqueued_at = payload.get("enqueued_at")
    queue_age = f"{time.time() - enqueued_at:.1f}s" if enqueued_at else "unknown"
    logger.info(f"[deferred_worker] processing command={command_name!r} queue_age={queue_age}")

    handler_fn = _COMMAND_HANDLERS.get(command_name)
    if handler_fn is None:
        logger.warning(f"[deferred_worker] unknown command={command_name!r}")
        discord_followup.edit_original(application_id, interaction_token, worker_messages.GENERAL_ERROR)
        return

    try:
        result = handler_fn(payload.get("details") or {}, aws_client.get_aws_services())
    except Exception as e:
        # Answer the user rather than letting SQS redeliver: a retry would run the
        # job again and could answer twice.
        logger.exception(f"[deferred_worker] unhandled error in {command_name!r}: {type(e).__name__}: {e}")
        result = {"content": worker_messages.GENERAL_ERROR}

    if result is None:
        # A job with nothing to say (image-cleanup): the reply stays as it is.
        logger.info(f"[deferred_worker] {command_name!r} done, no reply")
        return
    discord_followup.edit_original(application_id, interaction_token, **result)


def handler(event, context):
    """SQS-triggered Lambda: dispatches queued interaction payloads to their
    handlers and edits the placeholder reply into the result."""
    for record in event["Records"]:
        payload = json.loads(record["body"])
        _process_record(payload)
