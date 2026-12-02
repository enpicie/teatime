"""The rules every event save goes through, and the text and payloads the
event commands reply with (docs/events-design.md, sections 2 and 3)."""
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
from commands.models.modal_response import ModalResponse, TextField
from database.models.event import Event

# The five regions, in order: stored value -> label.
REGIONS = {
    "north-america": "North America",
    "latam-north": "LATAM North",
    "south-america": "South America",
    "emea": "EMEA",
    "asia": "Asia",
}


@dataclass(frozen=True)
class EventType:
    """One choice of the `type` option: the stored kind and type, the label
    organizers see, and the one-character code a form's custom_id carries."""
    kind: str
    event_type: str
    label: str
    code: str


# The `type` option's choices (section 2.2): choice value -> what it stores.
EVENT_TYPES = {
    "online-series": EventType(event_model.SERIES, event_model.ONLINE, "Online series", "s"),
    "online": EventType(event_model.STANDALONE, event_model.ONLINE, "Online event", "o"),
    "major": EventType(event_model.STANDALONE, event_model.MAJOR, "Major", "m"),
    "regional": EventType(event_model.STANDALONE, event_model.REGIONAL, "Regional", "r"),
}


@dataclass(frozen=True)
class GameChoice:
    """One choice of the `game` option: its label, the codes it stores, and
    its one-character code in a form's custom_id."""
    label: str
    games: Tuple[str, ...]
    code: str


# The `game` option's choices (section 2.3). "Both" is never stored as such.
GAME_CHOICES = {
    "aacc": GameChoice("Actress Again Current Code", (event_model.AACC,), "a"),
    "lumina": GameChoice("Type Lumina", (event_model.LUMINA,), "l"),
    "both": GameChoice("Both", event_model.GAMES, "b"),
}
# How replies and lists name each stored game code.
GAME_LABELS = {event_model.AACC: "AACC", event_model.LUMINA: "Type Lumina"}

# The `timezone` option's choices (section 2.5): IANA name -> label. The
# position is the two-digit code a form's custom_id carries.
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
# The zone typed dates are read in when the `timezone` option isn't given.
REGION_ZONES = {
    "north-america": "America/New_York",
    "latam-north": "America/Mexico_City",
    "south-america": "America/Sao_Paulo",
    "emea": "Europe/Paris",
    "asia": "Asia/Tokyo",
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

# Event attribute names the form's fields fill.
FREQUENCY = "frequency"
DESCRIPTION = "description"
EVENT_URL = "event_url"
COMMUNITY_URL = "community_url"
LINK_LABELS = {EVENT_URL: "event link", COMMUNITY_URL: "community link"}

# The form's field keys (section 3.4): the attribute each field fills, or, for
# the two date fields, "starts" and "ends". A field's custom_id is its key. The
# Description and Community link fields, which every form has, also carry a
# value from the command after the separator: the Description field carries
# the event's name ("description|<name>"), the Community link field the
# organizer's name ("community_url|<organizer name>"). A field id is split at
# its first separator, since names may contain one.
STARTS = "starts"
ENDS = "ends"

FREQUENCY_HINT = "How often this event runs (e.g. First Wed. of the month, Biweekly, etc.)"
STARTGG_HINT = "A start.gg tournament link fills in the dates for you"
STARTS_HINT = "YYYY-MM-DD HH:MM, 24-hour, {zone} time. Leave empty with a start.gg link"
ENDS_HINT = "Optional. Same format and time zone"

# custom_id prefixes for the modals and buttons this group sends.
NEW_MODAL = "event-new"
EDIT_MODAL = "event-save"
EDIT_DETAILS_BUTTON = "event-details"
REMOVE_BUTTON = "event-remove"
CANCEL_BUTTON = "event-cancel"
CUSTOM_ID_MAX = 100  # Discord's limit
# The zone code a form carries when the `timezone` option wasn't given.
NO_ZONE_CODE = "--"

_REGION_CODES = {region: str(i) for i, region in enumerate(REGIONS)}
_ZONE_CODES = {zone: f"{i:02d}" for i, zone in enumerate(TIMEZONES)}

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

def check_type(value: Optional[str]) -> str:
    """A `type` choice value (a key of EVENT_TYPES)."""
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

def check_discord_id(value: Optional[str]) -> str:
    if not isinstance(value, str) or not _DISCORD_ID_PATTERN.match(value):
        raise EventInputError(bot_messages.PICK_ORGANIZER)
    return value

def type_choice_of(event: Event) -> Optional[str]:
    """The `type` choice a stored event's kind and type make, or None when
    they aren't one of the four pairs (a hand edit, or not migrated yet)."""
    return next((key for key, t in EVENT_TYPES.items()
                 if (t.kind, t.event_type) == (event.kind, event.event_type)), None)

def game_choice_of(games) -> Optional[str]:
    """The `game` choice a stored games list makes, or None when it isn't one."""
    if not isinstance(games, (list, tuple)) or not games:
        return None
    return next((key for key, g in GAME_CHOICES.items() if set(g.games) == set(games)), None)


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

def check_organizer_name(value: Optional[str]) -> str:
    """The organizer's display name as stored: plain text, cut to its cap."""
    return clean_text(value)[:ORGANIZER_NAME_MAX]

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

def check_text_fields(typed: Dict[str, str], kind: str) -> Tuple[dict, List[str]]:
    """Checks the form's text fields for this kind. Returns (attributes to
    save, notes about dropped links). A missing required field or one over its
    cap raises: Discord enforces both in the form, so only an edited request
    gets here."""
    fields = {DESCRIPTION: clean_text(typed.get(DESCRIPTION), keep_newlines=True)}
    checks = [(DESCRIPTION, "Description", DESCRIPTION_MAX, False)]
    if kind == event_model.SERIES:
        fields[FREQUENCY] = clean_text(typed.get(FREQUENCY))
        checks.append((FREQUENCY, "Frequency", FREQUENCY_MAX, True))
    for key, label, cap, required in checks:
        if len(fields[key]) > cap:
            raise EventInputError(f"{label} is longer than {cap} characters, so I saved nothing.")
        if required and not fields[key]:
            raise EventInputError(f"{label} is required, so I saved nothing.")

    notes = []
    for key in (EVENT_URL, COMMUNITY_URL):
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
def zone_of(region: str, timezone_choice: Optional[str]) -> str:
    """The zone dates in this form are typed in: the option, else the region's."""
    return timezone_choice or REGION_ZONES.get(region, "UTC")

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
    """(start_at, end_at, notes) from a standalone form's Starts and Ends
    (section 3.7). Nothing here refuses a save: a bad date is left out and the
    notes say why. With a start.gg link the lookup supplies the dates, so no
    dates is no problem."""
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
# Ids and what a form carries            #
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


@dataclass
class Pending:
    """What the command decided, carried to the form's submit (section 3.4)."""
    type_choice: str
    region: str
    game: str
    timezone: Optional[str]
    name: str
    # (id, name) for an online event; for a major or regional only the id of
    # one that was given, so the save can say it was left out.
    organizer: Optional[Tuple[str, str]]

    @property
    def kind(self) -> str:
        return EVENT_TYPES[self.type_choice].kind

    @property
    def event_type(self) -> str:
        return EVENT_TYPES[self.type_choice].event_type

    @property
    def games(self) -> List[str]:
        return list(GAME_CHOICES[self.game].games)

    @property
    def zone(self) -> str:
        return zone_of(self.region, self.timezone)


def _utf16_length(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2

def _carrier_id(key: str, value: str) -> str:
    """A field id carrying `value`. Refused when Discord might count it past
    its 100: how it counts non-ASCII isn't documented, so this counts UTF-16
    units, the most of the likely ways (section 3.4)."""
    custom_id = build_custom_id(key, value)
    if _utf16_length(custom_id) > CUSTOM_ID_MAX:
        raise EventInputError(bot_messages.NAME_TOO_LONG_FOR_FORM)
    return custom_id

def build_form(prefix: str, ref: Optional[str], pending: Pending, event: Optional[Event] = None) -> ModalResponse:
    """The form for the pending type (section 3.3), carrying what the command
    decided; pre-filled from `event` when editing."""
    event_type = EVENT_TYPES[pending.type_choice]
    organizer_discord_id, organizer_name = pending.organizer or ("", "")
    if event_type.event_type != event_model.ONLINE:
        organizer_name = ""
    zone_code = _ZONE_CODES[pending.timezone] if pending.timezone else NO_ZONE_CODE
    head = [prefix] + ([ref] if ref else [])
    custom_id = build_custom_id(*head, event_type.code, _REGION_CODES[pending.region],
                                GAME_CHOICES[pending.game].code, zone_code, organizer_discord_id)

    def value(key):
        return getattr(event, key) if event else None

    event_link = TextField(EVENT_URL, "Event link", LINK_MAX, required=False, value=value(EVENT_URL))
    description = TextField(_carrier_id(DESCRIPTION, pending.name), "Description", DESCRIPTION_MAX,
                            required=False, paragraph=True, value=value(DESCRIPTION))
    community = TextField(_carrier_id(COMMUNITY_URL, organizer_name), "Community link", LINK_MAX,
                          required=False, value=value(COMMUNITY_URL))
    if event_type.kind == event_model.SERIES:
        fields = [
            TextField(FREQUENCY, "Frequency", FREQUENCY_MAX, required=True, value=value(FREQUENCY),
                      description=FREQUENCY_HINT),
            event_link, description, community,
        ]
    else:
        zone = pending.zone
        event_link.description = STARTGG_HINT
        fields = [
            event_link,
            TextField(STARTS, "Starts", DATE_MAX, required=False,
                      value=format_local_time(value("start_at"), zone) or None,
                      description=STARTS_HINT.format(zone=TIMEZONES.get(zone, zone))),
            TextField(ENDS, "Ends", DATE_MAX, required=False,
                      value=format_local_time(value("end_at"), zone) or None, description=ENDS_HINT),
            description, community,
        ]
    verb = "Edit" if event else "New"
    return ModalResponse(custom_id=custom_id, title=f"{verb} {event_type.label.lower()}", fields=fields)

def read_form(custom_id: str, values: Dict[str, str], with_ref: bool
              ) -> Tuple[Optional[Tuple[str, str]], Pending, bool, Dict[str, str]]:
    """Reads back a submitted form: (owner_id and event_id when editing, what
    the command decided, whether an organizer given for a major or regional
    was left out, the typed fields by field key). Every carried value is
    checked again as if typed: a crafted request can carry only what its
    sender could have typed."""
    parts = split_custom_id(custom_id, 7 if with_ref else 5)
    ref = (parts[0], parts[1]) if with_ref else None
    type_code, region_code, game_code, zone_code, organizer_discord_id = parts[-5:]
    # The shape a form this bot sends has; anything else (a form from an older
    # release, or an edited one) has expired.
    if not (len(type_code) == len(region_code) == len(game_code) == 1
            and (zone_code == NO_ZONE_CODE or (len(zone_code) == 2 and zone_code.isdigit()))
            and (organizer_discord_id == "" or organizer_discord_id.isdigit())):
        raise EventInputError(bot_messages.STALE_INTERACTION)

    type_choice = check_type(next((k for k, t in EVENT_TYPES.items() if t.code == type_code), None))
    region = check_region(next((r for r, code in _REGION_CODES.items() if code == region_code), None))
    game = check_game(next((k for k, g in GAME_CHOICES.items() if g.code == game_code), None))
    timezone_choice = None
    if zone_code != NO_ZONE_CODE:
        timezone_choice = check_timezone(next((z for z, code in _ZONE_CODES.items() if code == zone_code), None))

    typed, carried = {}, {}
    for field_id, text in values.items():
        key, separator, carried_value = field_id.partition(constants.CUSTOM_ID_SEPARATOR)
        typed[key] = text
        if separator:
            carried[key] = carried_value
    if DESCRIPTION not in carried or COMMUNITY_URL not in carried:
        raise EventInputError(bot_messages.STALE_INTERACTION)
    name = check_name(carried[DESCRIPTION])

    online = EVENT_TYPES[type_choice].event_type == event_model.ONLINE
    organizer, left_out = None, False
    if organizer_discord_id:
        check_discord_id(organizer_discord_id)
        if online:
            organizer_name = check_organizer_name(carried[COMMUNITY_URL])
            if not organizer_name:
                raise EventInputError(bot_messages.STALE_INTERACTION)
            organizer = (organizer_discord_id, organizer_name)
        else:
            left_out = True
    elif EVENT_TYPES[type_choice].kind == event_model.SERIES:
        raise EventInputError(bot_messages.ORGANIZER_REQUIRED)
    pending = Pending(type_choice, region, game, timezone_choice, name, organizer)
    return ref, pending, left_out, typed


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
    choice = type_choice_of(event)
    return EVENT_TYPES[choice].label if choice else str(event.event_type)

def games_label(games) -> str:
    if not isinstance(games, (list, tuple)) or not games:
        return "no game"
    return " + ".join(GAME_LABELS.get(g, str(g)) for g in games)

def describe_event(event: Event) -> str:
    """"<name> (<region>, <type label>, <games>)", as lists and replies name it."""
    region = REGIONS.get(event.region, str(event.region))
    return f"{event.name} ({region}, {type_label(event)}, {games_label(event.games)})"

def saved_head(event: Event) -> str:
    """The first lines of a save reply: the event, then its organizer if it
    has one. A series' frequency ends the last line; for a standalone event,
    the dates go there."""
    head = f"Saved: {describe_event(event)}"
    if event.organizer_name:
        head += f"\nOrganized by {event.organizer_name}"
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

def describe_list_line(event: Event) -> str:
    """A series by its frequency, a standalone event by its dates. A record
    with no kind the rules know shows whichever it has."""
    if event.kind == event_model.SERIES or (event.kind != event_model.STANDALONE and event.frequency):
        when = event.frequency
    elif event.start_at:
        when = describe_dates(event.start_at, event.end_at)
    else:
        when = "no dates yet"
    return f"- {describe_event(event)}: {when}"


##########################################
# Payloads                               #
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
