"""Fill Teatime's table from one JSON file: the CONFIG record and starting events.

Noah runs it on his machine, with his AWS login, after the first deploy (README,
Setup). It is a dry run unless given --apply: it prints every record it would
write and every problem it found, and writes nothing.

Every event goes through the bot's own rules (commands/event/event_helper.py),
and a major's or regional's dates come from start.gg through the deferred
worker's own lookup (jobs/deferred_worker/worker_startgg_api.py). Each event is
written under its owner's key, ORG#d<owner_discord_id>, so that organizer can
edit and remove it in Discord like one they posted. Safe to run twice: an event
with the same owner and name is updated in place. A refused record never stops
the others.

    python scripts/seed_events.py seed/events.json            # dry run
    python scripts/seed_events.py seed/events.json --apply    # write
"""
import argparse
import json
import os
import sys
import zoneinfo
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Set

import boto3
from botocore.exceptions import BotoCoreError, ClientError

ROOT_DIR = Path(__file__).resolve().parent.parent
for _path in (ROOT_DIR / "src", ROOT_DIR / "jobs" / "deferred_worker"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import commands.event.event_helper as event_helper  # noqa: E402 — imported after sys.path bootstrap
import database.dynamodb_utils as db_helper  # noqa: E402
import worker_constants  # noqa: E402
import worker_startgg_api as startgg_api  # noqa: E402
from database.models.bot_config import BotConfig  # noqa: E402
from database.models.event import ONLINE, Event  # noqa: E402

# What the first deploy creates (config.env, terraform/infra).
AWS_REGION = "us-east-2"
TABLE_NAME = "teatime-data-prod"
STARTGG_SECRET_NAME = "teatime-startgg-api-token-prod"
# If set, the start.gg token is read from here instead of the secret.
STARTGG_TOKEN_ENV = "STARTGG_API_TOKEN"

# The PROFILE name is for Noah's reference only (events design 3.1).
PROFILE_NAME = "seeded by scripts/seed_events.py"
NEW_EVENT_SK = Event.Keys.SK_EVENT_PREFIX + "<new>"
TEXT_KEYS = ("name", "host_name", "frequency", "description", "event_url", "community_url")


class Refused(Exception):
    """A record the script won't write. The message says why."""


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def _discord_id(value, key: str) -> str:
    try:
        return event_helper.check_discord_id(value)
    except event_helper.EventInputError:
        raise Refused(f"`{key}` must be a Discord id: digits, in quotes (got {value!r})") from None

def _choice(check, value, key: str, allowed: dict) -> str:
    try:
        return check(value)
    except event_helper.EventInputError:
        raise Refused(f"`{key}` must be one of {', '.join(allowed)} (got {value!r})") from None

def _print_record(verb: str, item: dict) -> None:
    print(f"{verb} {item[db_helper.PK_ATTR]} / {item[db_helper.SK_ATTR]}")
    print(f"    {json.dumps(item, sort_keys=True)}")


##########################################
# CONFIG                                 #
##########################################
def check_config(config) -> BotConfig:
    """The file's config block, held to the same id rule as the bot's checks."""
    if not isinstance(config, dict):
        raise Refused("`config` must be an object")
    role_id = _discord_id(config.get(BotConfig.Keys.ORGANIZER_ROLE_ID), BotConfig.Keys.ORGANIZER_ROLE_ID)
    admins = config.get(BotConfig.Keys.ADMIN_DISCORD_IDS)
    if not isinstance(admins, list) or not admins:
        raise Refused(f"`{BotConfig.Keys.ADMIN_DISCORD_IDS}` must be a list of at least one Discord user id")
    admin_ids = [_discord_id(a, BotConfig.Keys.ADMIN_DISCORD_IDS) for a in admins]
    return BotConfig(organizer_role_id=role_id, admin_discord_ids=admin_ids)

def seed_config(config: BotConfig, table, apply: bool) -> None:
    item = {
        db_helper.PK_ATTR: BotConfig.Keys.PK_CONFIG,
        db_helper.SK_ATTR: BotConfig.Keys.SK_CONFIG,
        BotConfig.Keys.ORGANIZER_ROLE_ID: config.organizer_role_id,
        BotConfig.Keys.ADMIN_DISCORD_IDS: config.admin_discord_ids,
    }
    if apply:
        table.put_item(Item=item)
    _print_record("wrote" if apply else "would write", item)


##########################################
# Events                                 #
##########################################
def check_event(entry, default_owner: Optional[str]) -> tuple:
    """(owner Discord id, the Event's checked fields, notes about dropped links).
    The rules are the bot's: event_helper's checks, in the order /event-add and
    its modal apply them."""
    if not isinstance(entry, dict):
        raise Refused("an event must be an object")
    for key in TEXT_KEYS:
        if entry.get(key) is not None and not isinstance(entry[key], str):
            raise Refused(f"`{key}` must be text, in quotes")
    owner = entry.get("owner_discord_id") or default_owner
    if owner is None:
        raise Refused("it has no `owner_discord_id`, and there is no admin id to default to")
    owner = _discord_id(owner, "owner_discord_id")
    event_type = _choice(event_helper.check_type, entry.get("type"), "type", event_helper.TYPES)
    region = _choice(event_helper.check_region, entry.get("region"), "region", event_helper.REGIONS)
    host_id = _discord_id(entry.get("host_discord_id"), "host_discord_id")
    host_name = event_helper.check_host_name(entry.get("host_name"))
    if not host_name:
        raise Refused("`host_name` is required")
    try:
        fields, notes = event_helper.check_text_fields(entry, event_type)
    except event_helper.EventInputError as e:
        raise Refused(str(e)) from None
    fields.update(event_type=event_type, region=region, host_discord_id=host_id, host_name=host_name)
    return owner, fields, notes

def find_existing(organizer_id: str, name: str, table) -> Optional[Event]:
    """The organizer's event with this name (any case), if there is one."""
    matches = [e for e in db_helper.get_events_for_organizer(organizer_id, table)
               if (e.name or "").casefold() == name.casefold()]
    if len(matches) > 1:
        raise Refused(f"{organizer_id} already has {len(matches)} events named {name!r}, "
                      "so I can't tell which to update; remove the extras in Discord first")
    return matches[0] if matches else None

def get_dates(fields: dict, existing: Optional[Event], problems: List[str]) -> tuple:
    """(start_date, end_date) from start.gg for a major or regional. If the
    lookup fails, saved dates on the same link are kept, as an edit in Discord
    keeps them; otherwise the event has none and the page leaves it off."""
    if fields["event_type"] == ONLINE:
        return None, None
    slug = event_helper.startgg_slug(fields[event_helper.EVENT_URL])
    if slug is None:
        problems.append("no dates: the event link isn't a start.gg tournament, so the events page leaves it off")
        return None, None
    try:
        return startgg_api.get_tournament_dates(slug)
    except startgg_api.StartggLookupError as e:
        if existing and existing.start_date and existing.event_url == fields[event_helper.EVENT_URL]:
            problems.append(f"dates not refreshed: {e}; keeping the saved ones")
            return existing.start_date, existing.end_date
        problems.append(f"no dates: {e}; the events page leaves it off until it has them")
        return None, None

def seed_event(owner: str, fields: dict, problems: List[str], table, apply: bool, profiled: Set[str]) -> None:
    organizer_id = db_helper.build_discord_organizer_id(owner)
    existing = find_existing(organizer_id, fields[event_helper.NAME], table)
    start_date, end_date = get_dates(fields, existing, problems)
    now = _timestamp()
    event = Event(
        event_id=existing.event_id if existing else event_helper.new_event_id(),
        organizer_id=organizer_id,
        start_date=start_date,
        end_date=end_date,
        created_at=existing.created_at if existing else now,
        updated_at=now,
        **fields,
    )

    if organizer_id not in profiled:
        profiled.add(organizer_id)
        profile_key = {db_helper.PK_ATTR: db_helper.build_org_pk(organizer_id), db_helper.SK_ATTR: db_helper.SK_PROFILE}
        if "Item" not in table.get_item(Key=profile_key):
            if apply:
                db_helper.put_profile_if_missing(organizer_id, PROFILE_NAME, owner, table)
            _print_record("created" if apply else "would create", {
                **profile_key, db_helper.PROFILE_ORGANIZER_ID: organizer_id,
                db_helper.PROFILE_NAME: PROFILE_NAME, db_helper.PROFILE_DISCORD_USER_ID: owner,
            })

    item = {**db_helper.build_event_key(organizer_id, event.event_id), **event.to_dynamodb()}
    if apply:
        if existing:
            if not db_helper.put_existing_event(event, table):
                raise Refused("it was removed while the script ran, so I changed nothing")
        else:
            db_helper.put_new_event(event, table)
        verb = "updated" if existing else "created"
    else:
        verb = "would update" if existing else "would create"
        if not existing:
            item[db_helper.SK_ATTR] = NEW_EVENT_SK
            item.pop(Event.Keys.EVENT_ID)
    _print_record(verb, item)
    for problem in problems:
        print(f"    problem: {problem}")


##########################################
# The run                                #
##########################################
def seed(data: dict, table, apply: bool) -> int:
    """Writes (or, without apply, prints) the file's records. Returns how many were refused."""
    refused = 0

    def refuse(what: str, reason: str) -> None:
        nonlocal refused
        refused += 1
        print(f"REFUSED {what}: {reason}")

    config = None
    if "config" in data:
        try:
            config = check_config(data["config"])
            seed_config(config, table, apply)
        except (Refused, ClientError, BotoCoreError) as e:
            config = None
            refuse("CONFIG", str(e))
    if config is None:
        try:
            saved = db_helper.get_config_or_fail(table)
            config = saved if isinstance(saved, BotConfig) else None
        except (ClientError, BotoCoreError) as e:
            print(f"    problem: couldn't read the saved CONFIG: {e}")
    default_owner = config.admin_discord_ids[0] if config and config.admin_discord_ids else None

    events = data.get("events", [])
    if not isinstance(events, list):
        refuse("events", "`events` must be a list")
        events = []
    profiled: Set[str] = set()
    seen = set()
    for number, entry in enumerate(events, start=1):
        label = f"event {number}"
        try:
            if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                label += f" ({entry['name']!r})"
            owner, fields, notes = check_event(entry, default_owner)
            key = (owner, fields[event_helper.NAME].casefold())
            if key in seen:
                raise Refused("the file already has an event with this owner and name")
            seen.add(key)
            seed_event(owner, fields, list(notes), table, apply, profiled)
        except (Refused, ClientError, BotoCoreError) as e:
            refuse(label, str(e))

    written = "Wrote" if apply else "Dry run: nothing written. Would write"
    print(f"{written} the records above; {refused} refused." + ("" if apply else " Run again with --apply to write."))
    return refused

def use_startgg(token: Optional[str]) -> None:
    """Points the worker's lookup at prod's secret, as Terraform does for the
    worker Lambda, or hands it the token directly."""
    worker_constants.AWS_REGION = AWS_REGION
    worker_constants.STARTGG_SECRET_NAME = STARTGG_SECRET_NAME
    if token:
        # The worker caches the token it reads; filling the cache skips the read.
        startgg_api._startgg_api_token = token

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Fill Teatime's table from a JSON file. Dry run unless --apply.")
    parser.add_argument("file", help="the JSON file, e.g. seed/events.json")
    parser.add_argument("--apply", action="store_true", help="write the records (default: print them only)")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")

    # start.gg dates are read in the tournament's time zone. Without zone data
    # the worker falls back to UTC, which can put a date a day off.
    if not zoneinfo.available_timezones():
        print("No time zone data, so start.gg dates could come out a day off. Set PYTHONTZPATH "
              "to a tzdata zoneinfo folder first (README, Setup). Nothing read or written.")
        return 2
    try:
        data = json.loads(Path(args.file).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        print(f"Couldn't read {args.file}: {e}. Nothing read or written.")
        return 2
    if not isinstance(data, dict):
        print(f"{args.file} must hold one object with `config` and `events`. Nothing read or written.")
        return 2

    use_startgg((os.environ.get(STARTGG_TOKEN_ENV) or "").strip())
    table = boto3.resource("dynamodb", region_name=AWS_REGION).Table(TABLE_NAME)
    print(f"{'Writing to' if args.apply else 'Dry run against'} {TABLE_NAME} ({AWS_REGION})")
    return 1 if seed(data, table, args.apply) else 0


if __name__ == "__main__":
    sys.exit(main())
