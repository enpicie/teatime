"""The start.gg refresh of one record (docs/events-design.md, "The start.gg
lookup"), and the save-time job that runs it and edits the "Saving…" reply into
the result.

refresh_event finds the tournament a record's link leads to and writes, in one
guarded update, what the record takes from it:
- every record: the tournament's images, and `synced_at`. An image set by hand
  (on Teatime's own image host) is never written or removed: the lookup manages
  an image only while it is absent or on images.start.gg, and the update is
  conditioned on that;
- an online record (a series or an Online event): `current_dates`, a map with one
  entry per game in its `games`, each that game's next start at the tournament
  and the tournament's end (current_dates_map);
- an Online event also: its overall `start_at` / `end_at` (event_span);
- a Major or Regional: the tournament's own `start_at` / `end_at`;
- a standalone event's short link becomes the tournament's own link; a
  series' link never changes.
A failed lookup writes nothing. `updated_at` is never touched: it is when an
organizer last saved the record; `synced_at` is when start.gg was last read.

The save-time job (handle_startgg_lookup) runs after the bot has saved the
record; `details` (src/commands/event/event_commands.py) names it, its kind,
type and games, the reply text, and the dates it was saved with. The scheduled
job (startgg_refresh.py) calls refresh_event with no reply.
"""
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from botocore.exceptions import ClientError

import worker_constants as constants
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


# MIRROR: src/database/models/event.py SERIES, STANDALONE, ONLINE — keep in sync.
SERIES = "series"
STANDALONE = "standalone"
ONLINE = "online"

# MIRROR: src/commands/event/event_helper.py GAME_LABELS — keep in sync.
GAME_LABELS = {"aacc": "AACC", "lumina": "Type Lumina"}

# The attributes the refresh writes, each only from start.gg.
# MIRROR: src/database/models/event.py Event.Keys — keep in sync.
CURRENT_DATES = "current_dates"   # always named through a placeholder (update_expression)
SYNCED_AT = "synced_at"
# MIRROR: src/database/models/event.py Event.Keys ICON_URL, BANNER_URL — keep in sync.
IMAGE_FIELDS = ("icon_url", "banner_url")
# An image the lookup may replace or remove starts with this.
STARTGG_IMAGE_PREFIX = f"https://{startgg_api.IMAGE_HOST}/"
# 1.2.0 stored a series' current dates as these; the write that sets `current_dates`
# removes them. Once no record has them, this removes nothing.
LEGACY_FIELDS = ("current_start_at", "current_end_at")

# What refresh_event found.
UPDATED = "updated"      # written; `changed` says whether anything but synced_at moved
FAILED = "failed"        # start.gg gave nothing usable; nothing written
CHANGED = "changed"      # the record was removed or its link, kind or type changed; nothing written


@dataclass
class Refresh:
    """What refresh_event did. `values` holds what it wrote (or would have):
    {attribute: value, None to remove}; `reason` (a user-facing phrase) is set
    when it failed."""
    status: str
    reason: Optional[str] = None
    changed: bool = False
    values: Optional[dict] = None


def is_hand_set(url) -> bool:
    """MIRROR: src/commands/image/image_helper.py is_hand_set — keep in sync.
    Whether an image URL is on Teatime's own image host (set by hand)."""
    if not isinstance(url, str) or not constants.IMAGES_HOST:
        return False
    return url.startswith(f"https://{constants.IMAGES_HOST}/")


def hand_set_fields(item: dict) -> list:
    """The image attributes of a stored record that were set by hand."""
    return [field for field in IMAGE_FIELDS if is_hand_set(item.get(field))]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _game_starts(tournament: startgg_api.Tournament, game: str) -> list:
    """The starts of the tournament's events for one game, earliest first; an
    event with no start doesn't count. Ids compare as integers."""
    videogame_id = startgg_api.STARTGG_VIDEOGAME_IDS.get(game)
    return sorted(start for event_videogame, start in tournament.events if event_videogame == videogame_id and start)


def next_start(tournament: startgg_api.Tournament, game: str, now: str) -> Optional[str]:
    """The start of the game's soonest event that hasn't started: one starting
    exactly `now` counts, one already under way doesn't. When all have started,
    the most recent one's start; with none, the tournament's start."""
    starts = _game_starts(tournament, game)
    upcoming = [start for start in starts if start >= now]
    if upcoming:
        return upcoming[0]
    return starts[-1] if starts else tournament.start_at


def _until(start: Optional[str], end: Optional[str]) -> Optional[str]:
    """The tournament's end, when it is on or after `start`; else `start`."""
    return end if end and start and end >= start else start


def current_dates_map(tournament: startgg_api.Tournament, games, now: str) -> Optional[dict]:
    """{game: {"start_at": next_start, "end_at": the tournament's end, or the
    start}} for each of the record's games; None when any game would have no
    start (the tournament has no dates and no event for it)."""
    entries = {}
    for game in games:
        start = next_start(tournament, game, now)
        if not start:
            return None
        entries[game] = {"start_at": start, "end_at": _until(start, tournament.end_at)}
    return entries or None


def event_span(tournament: startgg_api.Tournament, games) -> tuple:
    """An Online event's overall (start_at, end_at): the earliest start among
    its games' events, started or not, so it doesn't move while the event runs;
    else the tournament's start. The end is the tournament's when on or after
    that start, else the start."""
    starts = [start for game in games for start in _game_starts(tournament, game)]
    start = min(starts) if starts else tournament.start_at
    return start, _until(start, tournament.end_at)


def record_values(tournament: startgg_api.Tournament, kind: str, event_type: Optional[str], games,
                  now: str) -> dict:
    """{attribute: value or None (remove)} of what a record takes from its
    tournament, images aside. `games` is None for a job queued by 1.2.0, which
    didn't send them: then `current_dates` and the old attributes are left as they
    are, and an Online event takes the tournament's own dates."""
    online = event_type == ONLINE
    values = {}
    if online and games is not None:
        values[CURRENT_DATES] = current_dates_map(tournament, games, now)
        values.update(dict.fromkeys(LEGACY_FIELDS))
    if kind == STANDALONE:
        if online and games:
            values["start_at"], values["end_at"] = event_span(tournament, games)
        else:
            values["start_at"], values["end_at"] = tournament.start_at, tournament.end_at
    return values


def update_expression(values: dict) -> tuple[str, dict, dict]:
    """(UpdateExpression, ExpressionAttributeNames, ExpressionAttributeValues)
    that set each value and remove each None, plus synced_at. Every attribute
    is named through a placeholder (#a0, #a1, ...), so no attribute name can
    collide with DynamoDB's reserved words (CURRENT is one; current_dates and
    the underscored names aren't:
    https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/ReservedWords.html).
    `current_dates` is set or removed whole, never by a nested path."""
    sets, removes, names, expression_values = [], [], {}, {}
    for i, (attribute, value) in enumerate({**values, SYNCED_AT: _now()}.items()):
        name = f"#a{i}"
        names[name] = attribute
        if value is None:
            removes.append(name)
        else:
            sets.append(f"{name} = :a{i}")
            expression_values[f":a{i}"] = value
    expression = "SET " + ", ".join(sets)
    if removes:
        expression += " REMOVE " + ", ".join(removes)
    return expression, names, expression_values


def refresh_event(table, owner_id: str, event_id: str, kind: str, event_type: Optional[str], games,
                  event_url: str, slug: Optional[str], short_name: Optional[str], hand_set=()) -> Refresh:
    """Reads the tournament `event_url` leads to and writes what the record
    takes from it, only if the record still exists with this link, kind and
    type. A standalone event that would get no start is a failed lookup; an
    online record that would get no `current_dates` has it removed.

    `hand_set` names the image attributes the caller saw set by hand: those are
    left out of the write. Each image written is guarded too (absent, or on
    images.start.gg), so an image set by hand since the caller looked fails the
    write (CHANGED) instead of being replaced."""
    try:
        tournament = startgg_api.find_tournament(slug, short_name)
        values = record_values(tournament, kind, event_type, games, _now())
        if kind == STANDALONE and values["start_at"] is None:
            raise startgg_api.StartggLookupError(worker_messages.STARTGG_NO_DATES)
    except startgg_api.StartggLookupError as e:
        logger.info(f"[startgg_lookup] lookup failed event={event_id}: {e}")
        return Refresh(FAILED, reason=str(e))

    images = {"icon_url": tournament.icon_url, "banner_url": tournament.banner_url}
    managed = [field for field in IMAGE_FIELDS if field not in hand_set]
    values.update({field: images[field] for field in managed})
    # A short link on a standalone event becomes the tournament's own link.
    if kind == STANDALONE and not slug:
        values["event_url"] = startgg_api.STARTGG_TOURNAMENT_URL.format(slug=tournament.slug)
    expression, names, expression_values = update_expression(values)
    condition = "attribute_exists(PK) AND #url = :url AND #kind = :kind AND #type = :type"
    guard_values = {}
    for name, attribute in names.items():
        if attribute in managed:
            condition += f" AND (attribute_not_exists({name}) OR begins_with({name}, :sgg))"
            guard_values[":sgg"] = STARTGG_IMAGE_PREFIX
    try:
        response = table.update_item(
            Key={"PK": PK_ORG_PREFIX + owner_id, "SK": SK_EVENT_PREFIX + event_id},
            UpdateExpression=expression,
            ConditionExpression=condition,
            ExpressionAttributeNames={**names, "#url": "event_url", "#kind": "kind", "#type": "type"},
            ExpressionAttributeValues={**expression_values, **guard_values, ":url": event_url, ":kind": kind,
                                       ":type": event_type},
            ReturnValues="ALL_OLD",
        )
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
        logger.info(f"[startgg_lookup] event changed or removed event={event_id}")
        return Refresh(CHANGED, values=values)
    old = response.get("Attributes", {})
    changed = any(old.get(attribute) != value for attribute, value in values.items())
    logger.info(f"[startgg_lookup] saved event={event_id} kind={kind} changed={changed}")
    return Refresh(UPDATED, changed=changed, values=values)


# MIRROR: src/commands/event/event_helper.py join_reply — keep in sync.
def _reply(*parts: Optional[str]) -> str:
    """Reply lines, leaving out empty parts."""
    return "\n".join(part for part in parts if part)


def describe_current_dates(current_dates: Optional[dict]) -> Optional[str]:
    """"AACC <start>, Type Lumina <start>" for a `current_dates` map, in game order."""
    if not current_dates:
        return None
    return ", ".join(f"{GAME_LABELS.get(game, game)} {describe_dates(entry['start_at'], None)}"
                     for game, entry in current_dates.items())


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
                           details.get("event_type"), details.get("games"), details["event_url"],
                           details.get("slug"), details.get("short_name"), details.get("hand_set") or ())
    if result.status == FAILED:
        return _failed_lookup_reply(details, dated, result.reason)
    if result.status == CHANGED:
        return {"content": worker_messages.EVENT_CHANGED}

    values, note = result.values, None
    if dated:
        head += f" · {describe_dates(values['start_at'], values['end_at'])}"
        # Only when start.gg's dates differ from the ones the event was saved
        # with: an edit that re-saves the dates the form showed changes nothing.
        sent = (details.get("start_at"), details.get("end_at"))
        if sent[0] and sent != (values["start_at"], values["end_at"]):
            note = worker_messages.DATES_FROM_STARTGG
    described = describe_current_dates(values.get(CURRENT_DATES))
    if described:
        note = _reply(note, worker_messages.CURRENT_EDITION.format(dates=described))
    return {"content": _reply(head, note, tail), "components": components}
