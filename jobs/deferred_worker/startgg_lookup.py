"""The start.gg refresh of one record (docs/events-design.md, section 3.8), and
the save-time job that runs it and edits the "Saving…" reply into the result.

refresh_event finds the tournament a record's link leads to and writes, in one
guarded update, what the record takes from it:
- every record: the tournament's images, and `synced_at`;
- a standalone event: its `start_at` / `end_at`, and a short link becomes the
  tournament's own link;
- a series: `current_start_at`, when the edition its link leads to now starts;
  its link is kept, so a short link keeps leading to the newest edition.
An online record (a series or an Online event) takes the start of the
tournament's soonest upcoming event for its game(s); a Major or Regional the
tournament's own dates (record_dates).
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

# MIRROR: src/database/models/event.py ONLINE — keep in sync.
ONLINE = "online"

# The fields the refresh writes, each only from start.gg.
# MIRROR: src/database/models/event.py Event.Keys ICON_URL, BANNER_URL,
# START_AT, END_AT, CURRENT_START_AT, SYNCED_AT — keep in sync.
IMAGE_FIELDS = ("icon_url", "banner_url")
DATE_FIELDS = {STANDALONE: ("start_at", "end_at"), SERIES: ("current_start_at",)}
SYNCED_AT = "synced_at"
# Removed from every series the refresh writes: 1.2.0 stored a series' current
# end, which no longer exists (docs/events-design.md, Appendix A.4). Once no
# record has it, this removes nothing.
LEGACY_SERIES_FIELDS = ("current_end_at",)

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
    # The dates written, by field (record_dates).
    dates: Optional[dict] = None


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def game_start(tournament: startgg_api.Tournament, games, now: str) -> Optional[str]:
    """The start of the tournament's soonest event for any of `games` that is
    still ahead of `now`; when every such event has started, the most recent;
    None when the tournament has none for those games (an event with no start
    doesn't count). A start.gg event has a start and no end."""
    ids = {startgg_api.STARTGG_VIDEOGAME_IDS[g] for g in games or () if g in startgg_api.STARTGG_VIDEOGAME_IDS}
    starts = sorted(start for videogame_id, start in tournament.events if videogame_id in ids and start)
    upcoming = [start for start in starts if start >= now]
    if upcoming:
        return upcoming[0]
    return starts[-1] if starts else None


def record_dates(tournament: startgg_api.Tournament, kind: str, event_type: Optional[str], games,
                 now: str) -> dict:
    """{field: value or None} of the dates a record takes from its tournament
    (docs/events-design.md, section 3.8):
    - a series: current_start_at, its game's event start, else the tournament's;
    - an Online event: start_at the same way; end_at the tournament's end when
      that is on or after the start, else the start; with no event for its
      game, the tournament's own start and end;
    - a Major or Regional: the tournament's own start and end."""
    online_start = game_start(tournament, games, now) if event_type == ONLINE else None
    if kind == SERIES:
        return {"current_start_at": online_start or tournament.start_at}
    if not online_start:
        return {"start_at": tournament.start_at, "end_at": tournament.end_at}
    end = tournament.end_at if tournament.end_at and tournament.end_at >= online_start else online_start
    return {"start_at": online_start, "end_at": end}


def _update(tournament: startgg_api.Tournament, kind: str, dates: dict,
            tournament_url: Optional[str]) -> tuple[str, dict, tuple]:
    """(UpdateExpression, values, fields written) that set synced_at, set each
    image and date there is and remove each there isn't, and, when given, set
    the event link to the tournament's own."""
    sets, removes, values = [f"{SYNCED_AT} = :now"], [], {}
    found = {"icon_url": tournament.icon_url, "banner_url": tournament.banner_url, **dates}
    if kind == SERIES:
        found.update(dict.fromkeys(LEGACY_SERIES_FIELDS))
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


def refresh_event(table, owner_id: str, event_id: str, kind: str, event_type: Optional[str], games,
                  event_url: str, slug: Optional[str], short_name: Optional[str]) -> Refresh:
    """Reads the tournament `event_url` leads to and writes what the record
    takes from it, only if the record still exists with this link, kind and
    type. A standalone event that would get no dates is a failed lookup; a
    series' just loses its current start."""
    try:
        tournament = startgg_api.find_tournament(slug, short_name)
        dates = record_dates(tournament, kind, event_type, games, _now())
        if kind == STANDALONE and dates["start_at"] is None:
            raise startgg_api.StartggLookupError(worker_messages.STARTGG_NO_DATES)
    except startgg_api.StartggLookupError as e:
        logger.info(f"[startgg_lookup] lookup failed event={event_id}: {e}")
        return Refresh(FAILED, reason=str(e))

    # A short link on a standalone event becomes the tournament's own link.
    relink = kind == STANDALONE and not slug
    tournament_url = startgg_api.STARTGG_TOURNAMENT_URL.format(slug=tournament.slug) if relink else None
    expression, values, fields = _update(tournament, kind, dates, tournament_url)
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
        return Refresh(CHANGED, tournament=tournament, dates=dates)
    old = response.get("Attributes", {})
    changed = any(old.get(name) != values.get(f":{name}") for name in fields)
    logger.info(f"[startgg_lookup] saved event={event_id} kind={kind} changed={changed}")
    return Refresh(UPDATED, tournament=tournament, changed=changed, dates=dates)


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
    # A job queued without games (by 1.2.0) gets the tournament's dates.
    result = refresh_event(aws_services.dynamodb_table, details["owner_id"], details["event_id"], details["kind"],
                           details.get("event_type"), details.get("games") or (), details["event_url"],
                           details.get("slug"), details.get("short_name"))
    if result.status == FAILED:
        return _failed_lookup_reply(details, dated, result.reason)
    if result.status == CHANGED:
        return {"content": worker_messages.EVENT_CHANGED}

    dates, note = result.dates, None
    if dated:
        head += f" · {describe_dates(dates['start_at'], dates['end_at'])}"
        # Only when start.gg's dates differ from the ones the event was saved
        # with: an edit that re-saves the dates the form showed changes nothing.
        sent = (details.get("start_at"), details.get("end_at"))
        if sent[0] and sent != (dates["start_at"], dates["end_at"]):
            note = worker_messages.DATES_FROM_STARTGG
    elif dates["current_start_at"]:
        note = worker_messages.CURRENT_EDITION.format(dates=describe_dates(dates["current_start_at"], None))
    return {"content": _reply(head, note, tail), "components": components}
