"""The scheduled start.gg refresh (docs/events-design.md, "The weekly refresh"): an
EventBridge rule runs `handler` once a week. It scans every record and runs
refresh_event on each one that the bot could have written (the record
invariant, "The record invariant") and whose link is a start.gg tournament or short link:
every series, and every standalone event that hasn't ended. No Discord reply.

It is paced under start.gg's limit, never stops for one record, and logs one
summary line plus a line per record that failed or changed mid-run, by id only.
Packaged in the deferred worker's zip; a separate Lambda runs it.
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
REGIONS = ("north-america", "latam-north", "south-america", "emea", "asia")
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


def _scan(table) -> list:
    kwargs = {}
    items = []
    while True:
        page = table.scan(**kwargs)
        items.extend(i for i in page.get("Items", []) if str(i.get("SK", "")).startswith(startgg_lookup.SK_EVENT_PREFIX))
        if "LastEvaluatedKey" not in page:
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def run(table) -> dict:
    """Refreshes every due record. Returns the counts it logs."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    counts = {"refreshed": 0, "unchanged": 0, "failed": 0, "changed": 0, SKIPPED: 0}
    first = True
    for item in _scan(table):
        event_id = item.get("event_id", "?")
        if not is_due(item, now):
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
                startgg_lookup.hand_set_fields(item))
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
    logger.info("[startgg_refresh] done " + " ".join(f"{k}={v}" for k, v in counts.items()))
    return counts


def handler(event, context):
    """EventBridge-triggered Lambda: one run over the table."""
    return run(aws_client.get_aws_services().dynamodb_table)
