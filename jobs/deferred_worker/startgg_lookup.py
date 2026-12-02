"""The start.gg refresh of one record (docs/events-design.md, section 3.8), and
the save-time job that runs it and edits the "Saving…" reply into the result.

refresh_event finds the tournament a record's link leads to and writes, in one
guarded update, what the record takes from it:
- every record: the tournament's images, and `synced_at`;
- a standalone event: its `start_at` / `end_at`, and a short link becomes the
  tournament's own link;
- a series: `current_start_at` / `current_end_at`, the dates of the edition
  its link leads to now; its link is kept, so a short link keeps leading to
  the newest edition.
A failed lookup writes nothing. `updated_at` is never touched: it is when an
organizer last saved the record; `synced_at` is when start.gg was last read.

The save-time job (handle_startgg_lookup) runs after the bot has saved the
record and checked the caller's access; `details`
(src/commands/event/event_commands.py) names the record, its kind and type,
carries the reply text, and the dates it was saved with. The scheduled job
(startgg_refresh.py) calls refresh_event with no reply. Images never reach a
reply.
"""
import logging
from dataclasses import dataclass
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


# MIRROR: src/database/models/event.py SERIES, STANDALONE — keep in sync.
SERIES = "series"
STANDALONE = "standalone"

# The fields the refresh writes, each only from start.gg.
# MIRROR: src/database/models/event.py Event.Keys ICON_URL, BANNER_URL,
# START_AT, END_AT, CURRENT_START_AT, CURRENT_END_AT, SYNCED_AT — keep in sync.
IMAGE_FIELDS = ("icon_url", "banner_url")
DATE_FIELDS = {STANDALONE: ("start_at", "end_at"), SERIES: ("current_start_at", "current_end_at")}
SYNCED_AT = "synced_at"

# What refresh_event found.
UPDATED = "updated"      # written; `changed` says whether anything but synced_at moved
FAILED = "failed"        # start.gg gave nothing usable; nothing written
CHANGED = "changed"      # the record was removed or its link, kind or type changed; nothing written


@dataclass
class Refresh:
    """What refresh_event did. `tournament` is set when start.gg answered,
    `reason` (a user-facing phrase) when it failed."""
    status: str
    tournament: Optional[startgg_api.Tournament] = None
    reason: Optional[str] = None
    changed: bool = False


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _update(tournament: startgg_api.Tournament, kind: str, tournament_url: Optional[str]) -> tuple[str, dict, tuple]:
    """(UpdateExpression, values, fields written) that set synced_at, set each
    image and date the tournament has and remove each it lacks, and, when
    given, set the event link to the tournament's own."""
    sets, removes, values = [f"{SYNCED_AT} = :now"], [], {}
    found = {"icon_url": tournament.icon_url, "banner_url": tournament.banner_url}
    start_field, end_field = DATE_FIELDS[kind]
    found.update({start_field: tournament.start_at, end_field: tournament.end_at})
    if tournament_url:
        found["event_url"] = tournament_url
    for name, value in found.items():
        if value:
            sets.append(f"{name} = :{name}")
            values[f":{name}"] = value
        else:
            removes.append(name)
    expression = "SET " + ", ".join(sets)
    if removes:
        expression += " REMOVE " + ", ".join(removes)
    return expression, values, tuple(found)


def refresh_event(table, owner_id: str, event_id: str, kind: str, event_type: Optional[str], event_url: str,
                  slug: Optional[str], short_name: Optional[str]) -> Refresh:
    """Reads the tournament `event_url` leads to and writes what the record
    takes from it, only if the record still exists with this link, kind and
    type. A standalone event whose tournament has no dates is a failed
    lookup; a series' just loses its current dates."""
    try:
        tournament = startgg_api.find_tournament(slug, short_name)
        if kind == STANDALONE and tournament.start_at is None:
            raise startgg_api.StartggLookupError(worker_messages.STARTGG_NO_DATES)
    except startgg_api.StartggLookupError as e:
        logger.info(f"[startgg_lookup] lookup failed event={event_id}: {e}")
        return Refresh(FAILED, reason=str(e))

    # A short link on a standalone event becomes the tournament's own link.
    relink = kind == STANDALONE and not slug
    tournament_url = startgg_api.STARTGG_TOURNAMENT_URL.format(slug=tournament.slug) if relink else None
    expression, values, fields = _update(tournament, kind, tournament_url)
    try:
        response = table.update_item(
            Key={"PK": PK_ORG_PREFIX + owner_id, "SK": SK_EVENT_PREFIX + event_id},
            UpdateExpression=expression,
            ConditionExpression="attribute_exists(PK) AND event_url = :url AND #kind = :kind AND #type = :type",
            ExpressionAttributeNames={"#kind": "kind", "#type": "type"},
            ExpressionAttributeValues={**values, ":now": _now(), ":url": event_url, ":kind": kind, ":type": event_type},
            ReturnValues="ALL_OLD",
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
        logger.info(f"[startgg_lookup] event changed or removed event={event_id}")
        return Refresh(CHANGED, tournament=tournament)
    old = response.get("Attributes", {})
    changed = any(old.get(name) != values.get(f":{name}") for name in fields)
    logger.info(f"[startgg_lookup] saved event={event_id} kind={kind} changed={changed}")
    return Refresh(UPDATED, tournament=tournament, changed=changed)


# MIRROR: src/commands/event/event_helper.py join_reply — keep in sync.
def _reply(*parts: Optional[str]) -> str:
    """Reply lines, leaving out empty parts."""
    return "\n".join(part for part in parts if part)


def _failed_lookup_reply(details: dict, dated: bool, reason: str) -> dict:
    """The reply when start.gg gave nothing: the record keeps what it had."""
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
    """The save-time job: refresh_event, then the reply."""
    head, tail, components = details["head"], details["tail"], details["components"]
    if "kind" not in details:
        # Queued by a bot that predates kinds: the record it names may have
        # changed shape since, so nothing is written.
        logger.info(f"[startgg_lookup] job without a kind event={details['event_id']}")
        return {"content": worker_messages.EVENT_CHANGED}
    dated = details["kind"] == STANDALONE
    result = refresh_event(aws_services.dynamodb_table, details["owner_id"], details["event_id"], details["kind"],
                           details.get("event_type"), details["event_url"], details.get("slug"),
                           details.get("short_name"))
    if result.status == FAILED:
        return _failed_lookup_reply(details, dated, result.reason)
    if result.status == CHANGED:
        return {"content": worker_messages.EVENT_CHANGED}

    tournament, note = result.tournament, None
    if dated:
        head += f" · {describe_dates(tournament.start_at, tournament.end_at)}"
        # Only when start.gg's dates differ from the ones the event was saved
        # with: an edit that re-saves the dates the form showed changes nothing.
        sent = (details.get("start_at"), details.get("end_at"))
        if sent[0] and sent != (tournament.start_at, tournament.end_at):
            note = worker_messages.DATES_FROM_STARTGG
    elif tournament.start_at:
        note = worker_messages.CURRENT_EDITION.format(dates=describe_dates(tournament.start_at, tournament.end_at))
    return {"content": _reply(head, note, tail), "components": components}
