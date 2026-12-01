"""Worker half of saving a major or regional: read its dates and images from
start.gg and write them to the event, then edit the "Saving…" reply into the
result.

The bot has already saved the event and checked the caller's access; `details`
(src/commands/event/event_commands.py) names the event, carries the reply text
around the dates, and the dates the event already had, if any. Images never
reach the reply.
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


# The image fields the lookup writes, each from its start.gg image.
# MIRROR: src/database/models/event.py Event.Keys ICON_URL, BANNER_URL — keep in sync.
IMAGE_FIELDS = ("icon_url", "banner_url")


def _update(tournament: startgg_api.Tournament, tournament_url: Optional[str] = None) -> tuple[str, dict]:
    """(UpdateExpression, values) that set the dates and each image the
    tournament has, remove each image it lacks, and, for a short link, set
    the event link to the tournament's own."""
    values = {":start": tournament.start_at, ":end": tournament.end_at}
    sets = ["start_at = :start", "end_at = :end", "updated_at = :now"]
    if tournament_url:
        sets.append("event_url = :tournament_url")
        values[":tournament_url"] = tournament_url
    removes = []
    for name in IMAGE_FIELDS:
        url = getattr(tournament, name)
        if url:
            sets.append(f"{name} = :{name}")
            values[f":{name}"] = url
        else:
            removes.append(name)
    expression = "SET " + ", ".join(sets)
    if removes:
        expression += " REMOVE " + ", ".join(removes)
    return expression, values


def _failed_lookup_reply(details: dict, reason: str) -> dict:
    """The reply when start.gg gave nothing: the event keeps what it had."""
    head, tail, components = details["head"], details["tail"], details["components"]
    if details.get("start_at"):
        kept = describe_dates(details["start_at"], details.get("end_at"))
        note = worker_messages.DATES_KEPT.format(reason=reason)
        return {"content": f"{head} · {kept}\n{note}\n{tail}", "components": components}
    no_dates = worker_messages.NO_DATES.format(reason=reason)
    return {"content": f"{head}\n{no_dates}\n{tail}", "components": components}


def handle_startgg_dates(details: dict, aws_services: AWSServices) -> dict:
    head, tail, components = details["head"], details["tail"], details["components"]
    # A short link becomes the tournament's own link in the same write.
    tournament_url = None
    try:
        slug = details.get("slug")
        if not slug:
            slug = startgg_api.resolve_short_name(details.get("short_name"))
            tournament_url = startgg_api.STARTGG_TOURNAMENT_URL.format(slug=slug)
        tournament = startgg_api.get_tournament(slug)
    except startgg_api.StartggLookupError as e:
        logger.info(f"[startgg_dates] lookup failed event={details['event_id']}: {e}")
        return _failed_lookup_reply(details, str(e))

    expression, values = _update(tournament, tournament_url)
    try:
        aws_services.dynamodb_table.update_item(
            Key={"PK": PK_ORG_PREFIX + details["owner_id"], "SK": SK_EVENT_PREFIX + details["event_id"]},
            UpdateExpression=expression,
            # Only the event this lookup was for: still there, still on this link.
            ConditionExpression="attribute_exists(PK) AND event_url = :url",
            ExpressionAttributeValues={
                **values,
                ":now": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                ":url": details["event_url"],
            },
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
        logger.info(f"[startgg_dates] event changed or removed event={details['event_id']}")
        return {"content": worker_messages.EVENT_CHANGED}

    logger.info(f"[startgg_dates] saved dates and images event={details['event_id']}")
    return {"content": f"{head} · {describe_dates(tournament.start_at, tournament.end_at)}\n{tail}",
            "components": components}
