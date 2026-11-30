"""Worker half of saving a major or regional: read its dates from start.gg and
write them to the event, then edit the "Saving…" reply into the result.

The bot has already saved the event (without dates) and checked the caller's
access; `details` (src/commands/event/event_commands.py) names the event and
carries the reply text around the dates.
"""
import logging
from datetime import date, datetime, timezone
from typing import Optional

from botocore.exceptions import ClientError

import worker_messages
import worker_startgg_api as startgg_api
from worker_aws_services import AWSServices

logger = logging.getLogger()

# MIRROR: src/database/dynamodb_utils.py build_event_key — keep in sync.
PK_ORG_PREFIX = "ORG#"
SK_EVENT_PREFIX = "EVENT#"


# MIRROR: src/commands/event/event_helper.py describe_dates — keep in sync.
def describe_dates(start_date: str, end_date: Optional[str]) -> str:
    """"Sat 12 Dec 2026", or "Sat 12 Dec 2026 to Sun 13 Dec 2026"."""
    def day(value: str) -> str:
        d = date.fromisoformat(value)
        return f"{d:%a} {d.day} {d:%b} {d.year}"
    if end_date and end_date != start_date:
        return f"{day(start_date)} to {day(end_date)}"
    return day(start_date)


def handle_startgg_dates(details: dict, aws_services: AWSServices) -> dict:
    head, tail, components = details["head"], details["tail"], details["components"]
    try:
        start_date, end_date = startgg_api.get_tournament_dates(details["slug"])
    except startgg_api.StartggLookupError as e:
        logger.info(f"[startgg_dates] no dates event={details['event_id']}: {e}")
        no_dates = worker_messages.NO_DATES.format(reason=e)
        return {"content": f"{head}\n{no_dates}\n{tail}", "components": components}

    try:
        aws_services.dynamodb_table.update_item(
            Key={"PK": PK_ORG_PREFIX + details["organizer_id"], "SK": SK_EVENT_PREFIX + details["event_id"]},
            UpdateExpression="SET start_date = :start, end_date = :end, updated_at = :now",
            # Only the event this lookup was for: still there, still on this link.
            ConditionExpression="attribute_exists(PK) AND event_url = :url",
            ExpressionAttributeValues={
                ":start": start_date,
                ":end": end_date,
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
    return {"content": f"{head} · {describe_dates(start_date, end_date)}\n{tail}", "components": components}
