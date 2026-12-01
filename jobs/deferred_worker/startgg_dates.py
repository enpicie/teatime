"""Worker half of saving a major or regional: read its dates from start.gg and
write them to the event, then edit the "Saving…" reply into the result.

The bot has already saved the event (without dates) and checked the caller's
access; `details` (src/commands/event/event_commands.py) names the event and
carries the reply text around the dates.
"""
import logging
from datetime import datetime, timezone
from typing import Optional

from botocore.exceptions import ClientError

import worker_messages
import worker_startgg_api as startgg_api
from worker_aws_services import AWSServices

logger = logging.getLogger()

# MIRROR: src/database/dynamodb_utils.py build_event_key — keep in sync.
PK_ORG_PREFIX = "ORG#"
SK_EVENT_PREFIX = "EVENT#"


# MIRROR: src/commands/event/event_helper.py TIMESTAMP_STYLE — keep in sync.
# https://docs.discord.com/developers/reference (Message Formatting, Timestamp Styles)
TIMESTAMP_STYLE = "f"


# MIRROR: src/utils/message_helper.py get_discord_timestamp — keep in sync.
def _discord_timestamp(utc_iso: str, style: str) -> Optional[str]:
    """<t:UNIX:style>, which Discord shows in each reader's own time zone, or
    None for a value that isn't a time with an offset."""
    try:
        dt = datetime.fromisoformat(utc_iso.replace("Z", "+00:00"))
    except (ValueError, AttributeError, TypeError):
        return None
    if dt.tzinfo is None:
        return None
    return f"<t:{int(dt.timestamp())}:{style}>"


# MIRROR: src/commands/event/event_helper.py describe_dates — keep in sync.
def describe_dates(start_at: str, end_at: Optional[str]) -> str:
    """The start, or "<start> to <end>", as Discord timestamps. A stored value
    that isn't a UTC time shows as stored."""
    def when(value: str) -> str:
        return _discord_timestamp(value, TIMESTAMP_STYLE) or value
    if end_at and end_at != start_at:
        return f"{when(start_at)} to {when(end_at)}"
    return when(start_at)


def handle_startgg_dates(details: dict, aws_services: AWSServices) -> dict:
    head, tail, components = details["head"], details["tail"], details["components"]
    try:
        start_at, end_at = startgg_api.get_tournament_dates(details["slug"])
    except startgg_api.StartggLookupError as e:
        logger.info(f"[startgg_dates] no dates event={details['event_id']}: {e}")
        no_dates = worker_messages.NO_DATES.format(reason=e)
        return {"content": f"{head}\n{no_dates}\n{tail}", "components": components}

    try:
        aws_services.dynamodb_table.update_item(
            Key={"PK": PK_ORG_PREFIX + details["organizer_id"], "SK": SK_EVENT_PREFIX + details["event_id"]},
            UpdateExpression="SET start_at = :start, end_at = :end, updated_at = :now",
            # Only the event this lookup was for: still there, still on this link.
            ConditionExpression="attribute_exists(PK) AND event_url = :url",
            ExpressionAttributeValues={
                ":start": start_at,
                ":end": end_at,
                ":now": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                ":url": details["event_url"],
            },
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
        logger.info(f"[startgg_dates] event changed or removed event={details['event_id']}")
        return {"content": worker_messages.EVENT_CHANGED}

    logger.info(f"[startgg_dates] saved dates event={details['event_id']}")
    return {"content": f"{head} · {describe_dates(start_at, end_at)}\n{tail}", "components": components}
