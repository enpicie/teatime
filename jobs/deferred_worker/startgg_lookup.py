"""Worker half of saving an event with a start.gg link: find the tournament the
link leads to, write what the event takes from it, then edit the "Saving…"
reply into the result.

Every start.gg link takes the same path, whatever the event's kind; only what
is written differs (docs/events-design.md, section 3.5). Any event gets the
tournament's images. A standalone event also gets its dates, and a short link
on one becomes the tournament's own link. A series keeps its link, so its short
link keeps leading to its newest edition, and has no dates.

The bot has already saved the event and checked the caller's access; `details`
(src/commands/event/event_commands.py) names the event, its kind and type,
carries the reply text around the dates, and the dates the event was saved
with, if any. Images never reach the reply.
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


# MIRROR: src/database/models/event.py STANDALONE — keep in sync.
STANDALONE = "standalone"

# The image fields the lookup writes, each from its start.gg image.
# MIRROR: src/database/models/event.py Event.Keys ICON_URL, BANNER_URL — keep in sync.
IMAGE_FIELDS = ("icon_url", "banner_url")


def _update(tournament: startgg_api.Tournament, dated: bool, tournament_url: Optional[str]) -> tuple[str, dict]:
    """(UpdateExpression, values) that set each image the tournament has and
    remove each it lacks; for a standalone event, set the dates; and, when given,
    set the event link to the tournament's own."""
    sets, removes, values = ["updated_at = :now"], [], {}
    if dated:
        sets += ["start_at = :start", "end_at = :end"]
        values.update({":start": tournament.start_at, ":end": tournament.end_at})
    if tournament_url:
        sets.append("event_url = :tournament_url")
        values[":tournament_url"] = tournament_url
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


# MIRROR: src/commands/event/event_helper.py join_reply — keep in sync.
def _reply(*parts: Optional[str]) -> str:
    """Reply lines, leaving out empty parts."""
    return "\n".join(part for part in parts if part)


def _failed_lookup_reply(details: dict, dated: bool, reason: str) -> dict:
    """The reply when start.gg gave nothing: the event keeps what it had."""
    head, tail, components = details["head"], details["tail"], details["components"]
    if not dated:
        note = worker_messages.NO_IMAGES.format(reason=reason)
        return {"content": _reply(head, note, tail), "components": components}
    if details.get("start_at"):
        kept = describe_dates(details["start_at"], details.get("end_at"))
        note = worker_messages.DATES_KEPT.format(reason=reason)
        return {"content": _reply(f"{head} · {kept}", note, tail), "components": components}
    no_dates = worker_messages.NO_DATES.format(reason=reason)
    return {"content": _reply(head, no_dates, tail), "components": components}


def handle_startgg_lookup(details: dict, aws_services: AWSServices) -> dict:
    head, tail, components = details["head"], details["tail"], details["components"]
    if "kind" not in details:
        # Queued by a bot that predates kinds: the event it names may have
        # changed shape since, so nothing is written.
        logger.info(f"[startgg_lookup] job without a kind event={details['event_id']}")
        return {"content": worker_messages.EVENT_CHANGED}
    dated = details["kind"] == STANDALONE
    try:
        tournament = startgg_api.find_tournament(details.get("slug"), details.get("short_name"))
        if dated and tournament.start_at is None:
            raise startgg_api.StartggLookupError(worker_messages.STARTGG_NO_DATES)
    except startgg_api.StartggLookupError as e:
        logger.info(f"[startgg_lookup] lookup failed event={details['event_id']}: {e}")
        return _failed_lookup_reply(details, dated, str(e))

    # A short link on a standalone event becomes the tournament's own link.
    relink = dated and not details.get("slug")
    tournament_url = startgg_api.STARTGG_TOURNAMENT_URL.format(slug=tournament.slug) if relink else None
    expression, values = _update(tournament, dated, tournament_url)
    try:
        aws_services.dynamodb_table.update_item(
            Key={"PK": PK_ORG_PREFIX + details["owner_id"], "SK": SK_EVENT_PREFIX + details["event_id"]},
            UpdateExpression=expression,
            # Only the event this lookup was for: still there, on this link,
            # and still of this kind and type.
            ConditionExpression="attribute_exists(PK) AND event_url = :url AND #kind = :kind AND #type = :type",
            ExpressionAttributeNames={"#kind": "kind", "#type": "type"},
            ExpressionAttributeValues={
                **values,
                ":now": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                ":url": details["event_url"],
                ":kind": details["kind"],
                ":type": details.get("event_type"),
            },
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
        logger.info(f"[startgg_lookup] event changed or removed event={details['event_id']}")
        return {"content": worker_messages.EVENT_CHANGED}

    logger.info(f"[startgg_lookup] saved event={details['event_id']} dated={dated}")
    note = None
    if dated:
        head += f" · {describe_dates(tournament.start_at, tournament.end_at)}"
        # Only when start.gg's dates differ from the ones the event was saved
        # with: an edit that re-saves the dates the form showed changes nothing.
        sent = (details.get("start_at"), details.get("end_at"))
        if sent[0] and sent != (tournament.start_at, tournament.end_at):
            note = worker_messages.DATES_FROM_STARTGG
    return {"content": _reply(head, note, tail), "components": components}
