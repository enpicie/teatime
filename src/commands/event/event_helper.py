"""The rules every save goes through, and the text and payloads the series and
event commands reply with (docs/events-design.md, "The data" and "The bot")."""
import re
import secrets
import string
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import constants
import database.models.event as event_model
import utils.bot_messages as bot_messages
import utils.message_helper as message_helper
from commands.models.modal_response import ModalResponse, SelectField, TextField
from database.models.event import Event

# The six regions, in order: stored value -> label.
# MIRROR: jobs/deferred_worker/startgg_lookup.py REGION_TAGS (keyed by these) — keep in sync.
REGIONS = {
    "north-america": "North America",
    "latam-north": "LATAM North",
    "south-america": "South America",
    "emea": "EMEA",
    "asia": "Asia",
    "oce": "OCE",
}


@dataclass(frozen=True)
class EventType:
    """One choice of /event-add's `type` option: its label and the
    one-character code a form's custom_id carries."""
    label: str
    code: str


# /event-add's `type` choices: stored type -> label and code. A series is
# always online and has its own commands.
EVENT_TYPES = {
    event_model.ONLINE: EventType("Online", "o"),
    event_model.MAJOR: EventType("Major", "m"),
    event_model.REGIONAL: EventType("Regional", "r"),
}

# How replies and pick lists name each kind and type ("Kinds and types").
TYPE_LABELS = {
    (event_model.SERIES, event_model.ONLINE): "Online series",
    (event_model.STANDALONE, event_model.ONLINE): "Online event",
    (event_model.STANDALONE, event_model.MAJOR): "Major",
    (event_model.STANDALONE, event_model.REGIONAL): "Regional",
}


@dataclass(frozen=True)
class GameChoice:
    """One choice of the `game` option: its label, the codes it stores, and
    its one-character code in a form's custom_id."""
    label: str
    games: Tuple[str, ...]
    code: str


# The `game` option's choices ("Games"). "Both" is never stored as such.
GAME_CHOICES = {
    "aacc": GameChoice("Actress Again Current Code", (event_model.AACC,), "a"),
    "lumina": GameChoice("Type Lumina", (event_model.LUMINA,), "l"),
    "both": GameChoice("Both", event_model.GAMES, "b"),
}
# How replies and pick lists name each stored game code.
# MIRROR: jobs/deferred_worker/startgg_lookup.py GAME_LABELS — keep in sync.
GAME_LABELS = {event_model.AACC: "AACC", event_model.LUMINA: "Type Lumina"}

# The Time zone field's choices on an online event's form ("Dates and time zones"):
# IANA name -> label. An online event stores the one chosen.
TIMEZONES = {
    "America/Los_Angeles": "US Pacific",
    "America/Denver": "US Mountain",
    "America/Chicago": "US Central",
    "America/New_York": "US Eastern",
    "America/Mexico_City": "Mexico City",
    "America/Bogota": "Bogotá",
    "America/Lima": "Lima",
    "America/Santiago": "Santiago",
    "America/Sao_Paulo": "São Paulo",
    "America/Argentina/Buenos_Aires": "Buenos Aires",
    "UTC": "UTC",
    "Europe/London": "UK",
    "Europe/Paris": "Central Europe",
    "Europe/Helsinki": "Eastern Europe",
    "Asia/Dubai": "Gulf (Dubai)",
    "Asia/Kolkata": "India",
    "Asia/Singapore": "Singapore",
    "Asia/Shanghai": "China",
    "Asia/Tokyo": "Japan",
    "Asia/Seoul": "Korea",
    "Australia/Sydney": "Sydney",
}
# The zone the Time zone field opens on when an online event is added: the region's.
REGION_ZONES = {
    "north-america": "America/New_York",
    "latam-north": "America/Mexico_City",
    "south-america": "America/Sao_Paulo",
    "emea": "Europe/Paris",
    "asia": "Asia/Tokyo",
    "oce": "Australia/Sydney",
}

# Links must be https and on one of these hosts (or a subdomain, e.g. www.start.gg).
# Noah adds hosts here as organizers need them.
LINK_HOSTS = ("start.gg", "challonge.com", "tonamel.com", "discord.gg", "discord.com", "discordapp.com")
STARTGG_HOSTS = ("start.gg", "www.start.gg")
# MIRROR: jobs/deferred_worker/worker_startgg_api.py STARTGG_TOURNAMENT_URL — keep in sync.
STARTGG_TOURNAMENT_URL = "https://www.start.gg/tournament/{slug}"
STARTGG_SHORT_URL = "https://www.start.gg/{short_name}"

NAME_MAX = 80
FREQUENCY_MAX = 60
DESCRIPTION_MAX = 500
LINK_MAX = 200
ORGANIZER_NAME_MAX = 80
DATE_MAX = 16  # "YYYY-MM-DD HH:MM"

# The form's field keys: the attribute each field fills, or, for the date and
# zone fields, "starts", "ends" and "timezone". A field's custom_id is its key.
FREQUENCY = "frequency"
DESCRIPTION = "description"
EVENT_URL = "event_url"
COMMUNITY_URL = "community_url"
STARTS = "starts"
ENDS = "ends"
TIMEZONE = "timezone"
LINK_LABELS = {EVENT_URL: "event link", COMMUNITY_URL: "community link"}

FREQUENCY_HINT = "How often this event runs (e.g. First Wed. of the month, Biweekly, etc.)"
STARTGG_HINT = "A start.gg tournament link fills in the dates for you"
# Region tags (docs/events-design.md, "Region tags"). Discord limit: 100 characters.
SERIES_LINK_HINT = "If supporting multiple regions in 1 tourney, tag region name in event name (e.g. NA, (NA), or [NA])"
MAJOR_LINK_HINT = "Its start.gg tournament, e.g. https://www.start.gg/tournament/frosty-faustings-xix-2027"
STARTS_HINT = "YYYY-MM-DD HH:MM, 24-hour, in the time zone below. Leave empty with a start.gg link"
ENDS_HINT = "Optional. Same format and time zone"

# custom_id prefixes for the forms and buttons these commands send. A new
# form's id carries the choices and, last, the name; an edit form's id names
# the event (and, for an event, its type, so the form and record still match).
SERIES_NEW = "series-new"
SERIES_SAVE = "series-save"
EVENT_NEW = "event-new"
EVENT_SAVE = "event-save"
EDIT_DETAILS_BUTTON = "event-details"
REMOVE_BUTTON = "event-remove"
CANCEL_BUTTON = "event-cancel"
CUSTOM_ID_MAX = 100  # Discord's limit

_REGION_CODES = {region: str(i) for i, region in enumerate(REGIONS)}

# Owner ids the bot writes: "d" and a Discord user id (17 to 20 digits).
_OWNER_ID_PATTERN = re.compile(r"^d\d{17,20}$")
_EVENT_ID_PATTERN = re.compile(r"^[a-z0-9]{1,20}$")
_DISCORD_ID_PATTERN = re.compile(r"^\d{17,20}$")
# MIRROR: jobs/deferred_worker/worker_startgg_api.py _STARTGG_SLUG_PATTERN — keep in sync.
_STARTGG_SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")
# MIRROR: jobs/deferred_worker/worker_startgg_api.py _STARTGG_SHORT_NAME_PATTERN — keep in sync.
_STARTGG_SHORT_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,99}$")
_LOCAL_TIME_PATTERN = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?$")
_UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_LOCAL_FORMAT = "%Y-%m-%d %H:%M"
_EVENT_ID_ALPHABET = string.ascii_lowercase + string.digits
_EVENT_ID_LENGTH = 6


class EventInputError(ValueError):
    """Input that breaks a rule. bot.py shows the message to the caller as-is
    and nothing is saved."""


##########################################
# Choice rules                           #
##########################################
def check_region(value: Optional[str]) -> str:
    if value not in REGIONS:
        raise EventInputError(bot_messages.PICK_FROM_LIST.format(option="region"))
    return value

def check_event_type(value: Optional[str]) -> str:
    """A type /event-add offers: online, major or regional."""
    if value not in EVENT_TYPES:
        raise EventInputError(bot_messages.PICK_FROM_LIST.format(option="type"))
    return value

def check_game(value: Optional[str]) -> str:
    """A `game` choice value (a key of GAME_CHOICES)."""
    if value not in GAME_CHOICES:
        raise EventInputError(bot_messages.PICK_FROM_LIST.format(option="game"))
    return value

def check_timezone(value: Optional[str]) -> str:
    if value not in TIMEZONES:
        raise EventInputError(bot_messages.PICK_FROM_LIST.format(option="time zone"))
    return value

def game_choice_of(games) -> Optional[str]:
    """The `game` choice a stored games list makes, or None when it isn't one."""
    if not isinstance(games, (list, tuple)) or not games:
        return None
    return next((key for key, g in GAME_CHOICES.items() if set(g.games) == set(games)), None)

def is_online_event(event: Event) -> bool:
    return (event.kind, event.event_type) == (event_model.STANDALONE, event_model.ONLINE)

def is_complete(event: Event) -> bool:
    """Whether a stored record carries what every record the bot writes
    carries ("The record invariant"): a kind and type pair, games, a region, its
    organizer and, on an online event, the zone its dates were typed in. One
    that doesn't (saved before release 1 and not migrated, or edited by hand)
    can be removed through the bot but not edited."""
    return ((event.kind, event.event_type) in TYPE_LABELS
            and game_choice_of(event.games) is not None
            and event.region in REGIONS
            and bool(event.organizer_discord_id) and bool(event.organizer_name)
            and (event.timezone in TIMEZONES if is_online_event(event) else event.timezone is None))


##########################################
# Text and link rules                    #
##########################################
def clean_text(value: Optional[str], keep_newlines: bool = False) -> str:
    """Plain text only: control characters are dropped, and single-line
    fields have their whitespace collapsed."""
    value = "".join(
        c for c in (value or "")
        if (keep_newlines and c == "\n") or not unicodedata.category(c).startswith("C")
    )
    if keep_newlines:
        return value.strip()
    return " ".join(value.split())

def check_name(value: Optional[str]) -> str:
    """The event's name as stored. Discord holds the option to 80 characters,
    so only an edited request is ever too long."""
    name = clean_text(value)
    if not name:
        raise EventInputError(bot_messages.NAME_BLANK)
    if len(name) > NAME_MAX:
        raise EventInputError(f"Event name is longer than {NAME_MAX} characters, so I changed nothing.")
    return name

def organizer_of(discord_user_id: str, display_name: Optional[str]) -> Tuple[str, str]:
    """The organizer a record stores: the person saving it ("Fields").
    Their id must be a Discord user id; their name is plain text, cut to its
    cap, and never empty."""
    if not isinstance(discord_user_id, str) or not _DISCORD_ID_PATTERN.match(discord_user_id):
        raise EventInputError(bot_messages.STALE_INTERACTION)
    name = clean_text(display_name)[:ORGANIZER_NAME_MAX]
    return discord_user_id, name or discord_user_id

def check_link(value: str) -> Tuple[Optional[str], Optional[str]]:
    """Returns (link, None) if the link is allowed, (None, reason) if it isn't,
    and (None, None) if it is empty."""
    if not value:
        return None, None
    if len(value) > LINK_MAX:
        return None, f"it is longer than {LINK_MAX} characters"
    if any(c.isspace() for c in value):
        return None, "it has spaces in it"
    # A browser reads `\` as `/`, so https://evil.com\.start.gg opens evil.com.
    if "\\" in value:
        return None, "it has a backslash in it"
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return None, "it isn't a link I can read"
    if parts.scheme.lower() != "https":
        return None, "it must start with `https://`"
    if parts.username or parts.password or port not in (None, 443):
        return None, "it must be a plain link with no login or port"
    if not any(host == allowed or host.endswith("." + allowed) for allowed in LINK_HOSTS):
        return None, f"`{host or value}` isn't on the list of allowed sites ({', '.join(LINK_HOSTS)})"
    return value, None

def startgg_slug(link: Optional[str]) -> Optional[str]:
    """The tournament slug of an allowed start.gg tournament link, or None."""
    if not link:
        return None
    parts = urlsplit(link)
    segments = [s for s in parts.path.split("/") if s]
    if (parts.hostname or "").lower() not in STARTGG_HOSTS or len(segments) < 2 or segments[0].lower() != "tournament":
        return None
    slug = segments[1].lower()
    return slug if _STARTGG_SLUG_PATTERN.match(slug) else None

def startgg_short_name(link: Optional[str]) -> Optional[str]:
    """The short name of a start.gg short link (https://www.start.gg/house-party,
    with or without /details after it), or None. Only start.gg's own redirect
    says which tournament it leads to, so the worker follows it. A tournament
    link is not a short link, and nor is any other start.gg page with more to
    its path (/league/<name>/details, /user/<id>): those are kept as typed."""
    if not link or startgg_slug(link):
        return None
    parts = urlsplit(link)
    segments = [s.lower() for s in parts.path.split("/") if s]
    if (parts.hostname or "").lower() not in STARTGG_HOSTS or len(segments) not in (1, 2) or segments[0] == "tournament":
        return None
    if len(segments) == 2 and segments[1] != "details":
        return None
    short_name = segments[0].lower()
    return short_name if _STARTGG_SHORT_NAME_PATTERN.match(short_name) else None

def has_startgg_link(link: Optional[str]) -> bool:
    """A start.gg tournament or short link: the lookup runs for it."""
    return bool(startgg_slug(link) or startgg_short_name(link))

def normalize_event_url(link: Optional[str]) -> Optional[str]:
    """A start.gg tournament link becomes https://www.start.gg/tournament/<slug>
    and a short link https://www.start.gg/<short name>, silently dropping any
    page after it. Other links are kept as they are."""
    slug = startgg_slug(link)
    if slug:
        return STARTGG_TOURNAMENT_URL.format(slug=slug)
    short_name = startgg_short_name(link)
    return STARTGG_SHORT_URL.format(short_name=short_name) if short_name else link

def check_text_fields(typed: Dict[str, str], kind: str, event_type: str) -> Tuple[dict, List[str]]:
    """Checks a form's text fields for this kind and type ("Forms").
    Returns (attributes to save, notes about dropped links). A missing
    required field or one over its cap raises: Discord enforces both in the
    form, so only an edited request gets here. An online event has no
    community link; a series no dates."""
    series = kind == event_model.SERIES
    dated = kind == event_model.STANDALONE and event_type != event_model.ONLINE
    fields = {DESCRIPTION: clean_text(typed.get(DESCRIPTION), keep_newlines=True)}
    checks = [(DESCRIPTION, "Description", DESCRIPTION_MAX, False)]
    if series:
        fields[FREQUENCY] = clean_text(typed.get(FREQUENCY))
        checks.append((FREQUENCY, "Frequency", FREQUENCY_MAX, True))
    for key, label, cap, required in checks:
        if len(fields[key]) > cap:
            raise EventInputError(f"{label} is longer than {cap} characters, so I saved nothing.")
        if required and not fields[key]:
            raise EventInputError(f"{label} is required, so I saved nothing.")
    event_url = clean_text(typed.get(EVENT_URL))
    if dated and not event_url:
        raise EventInputError("Event link is required, so I saved nothing.")

    notes = []
    link_keys = (EVENT_URL,) if kind == event_model.STANDALONE and event_type == event_model.ONLINE \
        else (EVENT_URL, COMMUNITY_URL)
    fields[COMMUNITY_URL] = None
    for key in link_keys:
        link, reason = check_link(clean_text(typed.get(key)))
        fields[key] = link
        if reason:
            notes.append(f"I left out the {LINK_LABELS[key]}: {reason}.")
    fields[EVENT_URL] = normalize_event_url(fields[EVENT_URL])
    fields[DESCRIPTION] = fields[DESCRIPTION] or None
    return fields, notes


##########################################
# Dates                                  #
##########################################
def parse_local_time(value: str, zone: str, is_end: bool) -> Optional[str]:
    """A typed time (YYYY-MM-DD HH:MM, or a date alone: 00:00 for a start,
    23:59 for an end) in `zone`, as UTC (2027-02-14T15:00:00Z); None when it
    isn't one. A time in a daylight-saving gap or overlap takes zoneinfo's
    default (fold=0)."""
    match = _LOCAL_TIME_PATTERN.match(value)
    if not match:
        return None
    year, month, day, hour, minute = match.groups()
    if hour is None:
        hour, minute = ("23", "59") if is_end else ("00", "00")
    try:
        local = datetime(int(year), int(month), int(day), int(hour), int(minute), tzinfo=ZoneInfo(zone))
        # A time at the very start or end of the calendar can't be moved to UTC.
        return local.astimezone(timezone.utc).strftime(_UTC_FORMAT)
    except (ValueError, OverflowError):
        return None

def format_local_time(utc_iso: Optional[str], zone: str) -> str:
    """A stored UTC time as the form shows it in `zone`, or "" for none or a
    stored value that isn't a UTC time."""
    try:
        moment = datetime.strptime(utc_iso or "", _UTC_FORMAT).replace(tzinfo=timezone.utc)
        return moment.astimezone(ZoneInfo(zone)).strftime(_LOCAL_FORMAT)
    except (ValueError, OverflowError):
        return ""

def check_dates(typed: Dict[str, str], zone: str, startgg_link: bool,
                now: Optional[datetime] = None) -> Tuple[Optional[str], Optional[str], List[str]]:
    """(start_at, end_at, notes) from an online event's Starts and Ends, read
    in `zone`, the Time zone chosen ("Replies for every bad path"). A bad date never refuses
    the save: it is left out and the notes say why. With a start.gg link the
    lookup supplies the dates, so no dates is no problem."""
    starts, ends = clean_text(typed.get(STARTS)), clean_text(typed.get(ENDS))
    notes = []
    if not starts:
        if ends:
            notes.append(bot_messages.END_WITHOUT_START)
        if not startgg_link:
            notes.append(bot_messages.NO_DATES)
        return None, None, notes
    start_at = parse_local_time(starts, zone, is_end=False)
    if start_at is None:
        notes.append(bot_messages.BAD_START.format(value=starts))
        return None, None, notes
    end_at = start_at
    if ends:
        parsed_end = parse_local_time(ends, zone, is_end=True)
        if parsed_end is None:
            notes.append(bot_messages.BAD_END.format(value=ends))
        elif parsed_end < start_at:
            notes.append(bot_messages.END_BEFORE_START)
        else:
            end_at = parsed_end
    if start_at < (now or datetime.now(timezone.utc)).strftime(_UTC_FORMAT):
        notes.append(bot_messages.START_PASSED)
    return start_at, end_at, notes


##########################################
# Ids, and what a form's id carries      #
##########################################
def new_event_id() -> str:
    return "".join(secrets.choice(_EVENT_ID_ALPHABET) for _ in range(_EVENT_ID_LENGTH))

def build_custom_id(*parts: str) -> str:
    return constants.CUSTOM_ID_SEPARATOR.join(parts)

def split_custom_id(custom_id: str, count: int) -> List[str]:
    """The `count` parts after the prefix; the last part may itself contain the
    separator. Wrong shape means a stale or edited request."""
    parts = custom_id.split(constants.CUSTOM_ID_SEPARATOR, count)[1:]
    if len(parts) != count:
        raise EventInputError(bot_messages.STALE_INTERACTION)
    return parts

def build_event_ref(owner_id: str, event_id: str) -> str:
    """How an event is named in pick lists and custom_ids: "<owner_id>|<event_id>"."""
    return build_custom_id(owner_id, event_id)

def parse_event_ref(owner_id: Optional[str], event_id: Optional[str]) -> Optional[Tuple[str, str]]:
    if owner_id and event_id and _OWNER_ID_PATTERN.match(owner_id) and _EVENT_ID_PATTERN.match(event_id):
        return owner_id, event_id
    return None

def _utf16_length(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2

def _fitting(custom_id: str) -> str:
    """A new form's id, carrying the name last. Refused when Discord might
    count it past its 100: how it counts non-ASCII isn't documented, so this
    counts UTF-16 units, the most of the likely ways ("From command to form")."""
    if _utf16_length(custom_id) > CUSTOM_ID_MAX:
        raise EventInputError(bot_messages.NAME_TOO_LONG_FOR_FORM)
    return custom_id

def new_series_form_id(region: str, game: str, name: str) -> str:
    """series-new|<region code>|<game code>|<name>"""
    return _fitting(build_custom_id(SERIES_NEW, _REGION_CODES[region], GAME_CHOICES[game].code, name))

def new_event_form_id(event_type: str, region: str, game: str, name: str) -> str:
    """event-new|<type code>|<region code>|<game code>|<name>"""
    return _fitting(build_custom_id(EVENT_NEW, EVENT_TYPES[event_type].code, _REGION_CODES[region],
                                    GAME_CHOICES[game].code, name))

def edit_series_form_id(event: Event) -> str:
    """series-save|<owner_id>|<event_id>"""
    return build_custom_id(SERIES_SAVE, build_event_ref(event.owner_id, event.event_id))

def edit_event_form_id(event: Event) -> str:
    """event-save|<owner_id>|<event_id>|<type code>"""
    return build_custom_id(EVENT_SAVE, build_event_ref(event.owner_id, event.event_id),
                           EVENT_TYPES[event.event_type].code)

def _code_of(codes: Dict[str, str], code: str, option: str) -> str:
    """The choice a one-character code names. A part that isn't one code is
    a form this release didn't send (an older release's, or an edited one)."""
    if len(code) != 1:
        raise EventInputError(bot_messages.STALE_INTERACTION)
    choice = next((key for key, value in codes.items() if value == code), None)
    if choice is None:
        raise EventInputError(bot_messages.PICK_FROM_LIST.format(option=option))
    return choice

def read_new_series(custom_id: str) -> Tuple[str, str, str]:
    """(region, game, name) from a new series form's id, checked again as if typed."""
    region_code, game_code, name = split_custom_id(custom_id, 3)
    region = _code_of(_REGION_CODES, region_code, "region")
    game = _code_of({k: g.code for k, g in GAME_CHOICES.items()}, game_code, "game")
    return region, game, check_name(name)

def read_new_event(custom_id: str) -> Tuple[str, str, str, str]:
    """(type, region, game, name) from a new event form's id, checked again as if typed."""
    type_code, region_code, game_code, name = split_custom_id(custom_id, 4)
    event_type = _code_of({k: t.code for k, t in EVENT_TYPES.items()}, type_code, "type")
    region = _code_of(_REGION_CODES, region_code, "region")
    game = _code_of({k: g.code for k, g in GAME_CHOICES.items()}, game_code, "game")
    return event_type, region, game, check_name(name)

def read_edit_series(custom_id: str) -> Tuple[str, str]:
    """(owner_id, event_id) from a series edit form's id."""
    owner_id, event_id = split_custom_id(custom_id, 2)
    return owner_id, event_id

def read_edit_event(custom_id: str) -> Tuple[str, str, str]:
    """(owner_id, event_id, type) from an event edit form's id."""
    owner_id, event_id, type_code = split_custom_id(custom_id, 3)
    return owner_id, event_id, _code_of({k: t.code for k, t in EVENT_TYPES.items()}, type_code, "type")


##########################################
# Forms                                  #
##########################################
def build_series_form(custom_id: str, event: Optional[Event] = None) -> ModalResponse:
    """The online series form ("Forms"); pre-filled from `event` when editing."""
    def value(key):
        return getattr(event, key) if event else None

    fields = [
        TextField(FREQUENCY, "Frequency", FREQUENCY_MAX, required=True, value=value(FREQUENCY),
                  description=FREQUENCY_HINT),
        TextField(EVENT_URL, "Event link", LINK_MAX, required=False, value=value(EVENT_URL),
                  description=SERIES_LINK_HINT),
        TextField(DESCRIPTION, "Description", DESCRIPTION_MAX, required=False, paragraph=True, value=value(DESCRIPTION)),
        TextField(COMMUNITY_URL, "Community link", LINK_MAX, required=False, value=value(COMMUNITY_URL)),
    ]
    return ModalResponse(custom_id=custom_id, title=f"{'Edit' if event else 'New'} online series", fields=fields)

def build_event_form(custom_id: str, event_type: str, region: str, event: Optional[Event] = None) -> ModalResponse:
    """The form for an online event, major or regional ("Forms");
    pre-filled from `event` when editing. An online event's Time zone field
    opens on its stored zone (the region's when it is added), and its dates
    show in that zone."""
    def value(key):
        return getattr(event, key) if event else None

    description = TextField(DESCRIPTION, "Description", DESCRIPTION_MAX, required=False, paragraph=True,
                            value=value(DESCRIPTION))
    if event_type == event_model.ONLINE:
        zone = (event.timezone if event else None) or REGION_ZONES[region]
        fields = [
            TextField(EVENT_URL, "Event link", LINK_MAX, required=False, value=value(EVENT_URL),
                      description=STARTGG_HINT),
            TextField(STARTS, "Starts", DATE_MAX, required=False,
                      value=format_local_time(value("start_at"), zone) or None, description=STARTS_HINT),
            TextField(ENDS, "Ends", DATE_MAX, required=False,
                      value=format_local_time(value("end_at"), zone) or None, description=ENDS_HINT),
            SelectField(TIMEZONE, "Time zone", [(z, label) for z, label in TIMEZONES.items()], default=zone),
            description,
        ]
    else:
        fields = [
            TextField(EVENT_URL, "Event link", LINK_MAX, required=True, value=value(EVENT_URL),
                      description=MAJOR_LINK_HINT),
            description,
            TextField(COMMUNITY_URL, "Community link", LINK_MAX, required=False, value=value(COMMUNITY_URL)),
        ]
    label = TYPE_LABELS[(event_model.STANDALONE, event_type)].lower()
    return ModalResponse(custom_id=custom_id, title=f"{'Edit' if event else 'New'} {label}", fields=fields)


##########################################
# What the replies say                   #
##########################################
# Discord's long date with short time ("February 14, 2027 at 9:00 AM"), which
# each reader's Discord writes in their own time zone and language:
# https://docs.discord.com/developers/reference (Message Formatting, Timestamp Styles)
TIMESTAMP_STYLE = "f"

# MIRROR: jobs/deferred_worker/startgg_lookup.py describe_dates — keep in sync.
def describe_dates(start_at: str, end_at: Optional[str]) -> str:
    """The start, or "<start> to <end>", as Discord timestamps. A stored value
    that isn't a UTC time shows as stored."""
    def when(value: str) -> str:
        return message_helper.get_discord_timestamp(value, TIMESTAMP_STYLE) or value
    if end_at and end_at != start_at:
        return f"{when(start_at)} to {when(end_at)}"
    return when(start_at)

def type_label(event: Event) -> str:
    return TYPE_LABELS.get((event.kind, event.event_type), str(event.event_type))

def games_label(games) -> str:
    if not isinstance(games, (list, tuple)) or not games:
        return "no game"
    return " + ".join(GAME_LABELS.get(g, str(g)) for g in games)

def describe_event(event: Event) -> str:
    """"<name> (<region>, <type label>, <games>)", as pick lists and replies name it."""
    region = REGIONS.get(event.region, str(event.region))
    return f"{event.name} ({region}, {type_label(event)}, {games_label(event.games)})"

def saved_head(event: Event) -> str:
    """The first lines of a save reply: the event, then its organizer. A
    series' frequency ends the last line; for a standalone event, the dates
    go there."""
    head = f"Saved: {describe_event(event)}\nOrganized by {event.organizer_name}"
    if event.kind == event_model.SERIES:
        head += f" · {event.frequency}"
    return head

def saved_tail(notes: List[str]) -> str:
    return "\n".join(notes)

# MIRROR: jobs/deferred_worker/startgg_lookup.py _reply — keep in sync.
def join_reply(*parts: str) -> str:
    """Reply lines, leaving out empty parts."""
    return "\n".join(part for part in parts if part)

def describe_saved(event: Event, notes: List[str]) -> str:
    """The reply after a save that needs no start.gg lookup."""
    head = saved_head(event)
    if event.kind == event_model.STANDALONE and event.start_at:
        head += f" · {describe_dates(event.start_at, event.end_at)}"
    return join_reply(head, saved_tail(notes))


##########################################
# Buttons                                #
##########################################
def _button(label: str, custom_id: str, style: int) -> dict:
    # https://discord.com/developers/docs/components/reference#button (type 2)
    return {"type": 2, "style": style, "label": label, "custom_id": custom_id}

def edit_details_buttons(event: Event) -> List[dict]:
    """One action row holding the Edit details button for this event."""
    ref = build_event_ref(event.owner_id, event.event_id)
    return [{"type": 1, "components": [_button("Edit details", build_custom_id(EDIT_DETAILS_BUTTON, ref), 2)]}]

def remove_buttons(event: Event) -> List[dict]:
    """One action row holding Remove (danger) and Cancel."""
    ref = build_event_ref(event.owner_id, event.event_id)
    return [{"type": 1, "components": [
        _button("Remove", build_custom_id(REMOVE_BUTTON, ref), 4),
        _button("Cancel", CANCEL_BUTTON, 2),
    ]}]
