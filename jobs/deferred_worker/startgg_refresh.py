"""The scheduled start.gg refresh, two passes of one Lambda run by two EventBridge
rules (docs/events-design.md, "The weekly refresh", "The hourly pass").

- The weekly run (no input, or anything but the hourly's) scans every record
  and runs refresh_event on each one that the bot could have written (the record
  invariant, "The record invariant") and whose link is a start.gg tournament or
  short link: every series, and every standalone event that hasn't ended. It
  writes `synced_at` on every successful check.
- The hourly pass (input {"pass": "hourly"}) looks up only the online records
  among those whose current start has passed or that have none, and writes only
  when the lookup changes something, so an unchanged hour sends nothing down
  the table's stream.

No Discord reply. Each pass is paced under start.gg's limit, never stops for
one record, and logs one summary line naming the pass plus a line per record
that failed or changed mid-run, by id only. Packaged in the deferred worker's
zip; a separate Lambda runs it.
"""
import logging
import re
import time
from datetime import datetime, timezone

import startgg_lookup
import worker_aws_client as aws_client

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# MIRROR: src/commands/event/event_helper.py TYPE_LABELS keys — keep in sync.
KIND_TYPE_PAIRS = (("series", "online"), ("standalone", "online"), ("standalone", "major"), ("standalone", "regional"))
# MIRROR: src/commands/event/event_helper.py GAME_CHOICES games — keep in sync.
GAME_LISTS = ({"aacc"}, {"lumina"}, {"aacc", "lumina"})
# MIRROR: src/commands/event/event_helper.py REGIONS keys — keep in sync.
REGIONS = ("north-america", "latam-north", "south-america", "emea", "asia", "oce")
# MIRROR: src/commands/event/event_helper.py TIMEZONES keys — keep in sync.
TIMEZONES = (
    "America/Los_Angeles", "America/Denver", "America/Chicago", "America/New_York", "America/Mexico_City",
    "America/Bogota", "America/Lima", "America/Santiago", "America/Sao_Paulo", "America/Argentina/Buenos_Aires",
    "UTC", "Europe/London", "Europe/Paris", "Europe/Helsinki", "Asia/Dubai", "Asia/Kolkata", "Asia/Singapore",
    "Asia/Shanghai", "Asia/Tokyo", "Asia/Seoul", "Australia/Sydney",
)

# The links the bot stores (src/commands/event/event_helper.py normalize_event_url).
# MIRROR: src/commands/event/event_helper.py STARTGG_TOURNAMENT_URL, STARTGG_SHORT_URL,
# _STARTGG_SLUG_PATTERN, _STARTGG_SHORT_NAME_PATTERN — keep in sync.
_TOURNAMENT_LINK = re.compile(r"^https://www\.start\.gg/tournament/([a-z0-9][a-z0-9-]*)$")
_SHORT_LINK = re.compile(r"^https://www\.start\.gg/([a-z0-9][a-z0-9_-]{0,99})$")

SKIPPED = "skipped"

# The passes; the hourly rule's input names its pass (terraform/infra/startgg_refresh.tf).
WEEKLY = "weekly"
HOURLY = "hourly"

# start.gg allows an average of 80 API requests a minute
# (https://developer.start.gg/docs/rate-limits/). A refresh makes at most two
# (a short name the API doesn't know, then the redirect's slug), so one record
# every 1.6 seconds stays at or under 75 a minute.
PACE_SECONDS = 1.6
_wait = time.sleep


def is_complete(item: dict) -> bool:
    """MIRROR: src/commands/event/event_helper.py is_complete — keep in sync.
    Whether a stored record carries what every record the bot writes carries."""
    pair = (item.get("kind"), item.get("type"))
    games = item.get("games")
    online_event = pair == ("standalone", "online")
    return (pair in KIND_TYPE_PAIRS
            and isinstance(games, list) and bool(games) and set(games) in GAME_LISTS
            and item.get("region") in REGIONS
            and bool(item.get("organizer_discord_id")) and bool(item.get("organizer_name"))
            and (item.get("timezone") in TIMEZONES if online_event else "timezone" not in item))


def startgg_link(event_url) -> tuple:
    """(slug, short name) of a stored start.gg link; (None, None) for any other."""
    if not isinstance(event_url, str):
        return None, None
    tournament = _TOURNAMENT_LINK.match(event_url)
    if tournament:
        return tournament.group(1), None
    short = _SHORT_LINK.match(event_url)
    if short and short.group(1) != "tournament":
        return None, short.group(1)
    return None, None


def is_due(item: dict, now: str) -> bool:
    """Every complete series with a start.gg link; a complete standalone event
    with one that hasn't ended (no dates, or end_at still ahead)."""
    if not is_complete(item) or startgg_link(item.get("event_url")) == (None, None):
        return False
    if item["kind"] == startgg_lookup.STANDALONE and isinstance(item.get("end_at"), str):
        return item["end_at"] > now
    return True


def _has_current_start(current_dates, games, now: str) -> bool:
    """Whether every entry of a stored `current_dates`, and one for each of the
    record's games, has a start still ahead of `now`. An absent or unreadable
    map, a game without an entry, and an entry without a start all read as no
    current start."""
    if not isinstance(current_dates, dict) or not current_dates:
        return False
    for game in [*games, *current_dates]:
        entry = current_dates.get(game)
        start = entry.get("start_at") if isinstance(entry, dict) else None
        if not isinstance(start, str) or start <= now:
            return False
    return True


def is_due_hourly(item: dict, now: str) -> bool:
    """A record due for the weekly run that is online (a series, or an Online
    event that hasn't ended) and has no `current_dates` or an entry whose start
    is now or past."""
    if not is_due(item, now) or item["type"] != startgg_lookup.ONLINE:
        return False
    return not _has_current_start(item.get("current_dates"), item["games"], now)


def _scan(table) -> list:
    kwargs = {}
    items = []
    while True:
        page = table.scan(**kwargs)
        items.extend(i for i in page.get("Items", []) if str(i.get("SK", "")).startswith(startgg_lookup.SK_EVENT_PREFIX))
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def run(table, pass_name: str = WEEKLY) -> dict:
    """Refreshes every record due for the pass. Returns the counts it logs."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    hourly = pass_name == HOURLY
    due = is_due_hourly if hourly else is_due
    counts = {"refreshed": 0, "unchanged": 0, "failed": 0, "changed": 0, SKIPPED: 0}
    first = True
    for item in _scan(table):
        event_id = item.get("event_id", "?")
        if not due(item, now):
            counts[SKIPPED] += 1
            continue
        if not first:
            _wait(PACE_SECONDS)
        first = False
        slug, short_name = startgg_link(item["event_url"])
        try:
            result = startgg_lookup.refresh_event(
                table, str(item["PK"]).removeprefix(startgg_lookup.PK_ORG_PREFIX), event_id, item["kind"],
                item["type"], item["games"], item["region"], item["event_url"], slug, short_name,
                startgg_lookup.hand_set_fields(item), compare_to=item if hourly else None)
        except Exception as e:
            logger.warning(f"[startgg_refresh] failed event={event_id}: {type(e).__name__}")
            counts["failed"] += 1
            continue
        if result.status == startgg_lookup.UPDATED:
            counts["refreshed" if result.changed else "unchanged"] += 1
        elif result.status == startgg_lookup.FAILED:
            logger.info(f"[startgg_refresh] failed event={event_id}: {result.reason}")
            counts["failed"] += 1
        else:
            logger.info(f"[startgg_refresh] changed mid-run event={event_id}")
            counts["changed"] += 1
    logger.info(f"[startgg_refresh] done pass={pass_name} " + " ".join(f"{k}={v}" for k, v in counts.items()))
    return counts


def pass_of(event) -> str:
    """The pass an invocation asks for: hourly only for the hourly rule's
    input, {"pass": "hourly"}; anything else (the weekly rule sends EventBridge's
    own scheduled event) is the weekly run."""
    return HOURLY if isinstance(event, dict) and event.get("pass") == HOURLY else WEEKLY


def handler(event, context):
    """EventBridge-triggered Lambda: one pass over the table."""
    return run(aws_client.get_aws_services().dynamodb_table, pass_of(event))
