"""The rules every event save goes through, and the text and payloads the
event commands reply with (events design, sections 3.2, 4.1 and 5)."""
import re
import secrets
import string
import unicodedata
from typing import List, Optional, Tuple
from urllib.parse import urlsplit

import constants
import utils.message_helper as message_helper
from commands.models.modal_response import ModalResponse, TextField
from database.models.event import DATED_TYPES, MAJOR, ONLINE, REGIONAL, Event

# The site's five region tabs, in tab order: stored value -> label.
REGIONS = {
    "north-america": "North America",
    "latam-north": "LATAM North",
    "south-america": "South America",
    "emea": "EMEA",
    "asia": "Asia",
}

# Event types: stored value -> label.
TYPES = {ONLINE: "Online", MAJOR: "Major", REGIONAL: "Regional"}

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

# Modal field custom_ids, which are also the Event attribute names they fill.
NAME = "name"
FREQUENCY = "frequency"
DESCRIPTION = "description"
EVENT_URL = "event_url"
COMMUNITY_URL = "community_url"
LINK_LABELS = {EVENT_URL: "event link", COMMUNITY_URL: "community link"}

FREQUENCY_HINT = "How often this event runs (e.g. First Wed. of the month, Biweekly, etc.)"
STARTGG_HINT = "e.g. https://www.start.gg/tournament/frosty-faustings-xix-2027"

# custom_id prefixes for the modals and buttons this group sends.
NEW_MODAL = "event-new"
EDIT_MODAL = "event-save"
EDIT_DETAILS_BUTTON = "event-details"
REMOVE_BUTTON = "event-remove"
CANCEL_BUTTON = "event-cancel"
CUSTOM_ID_MAX = 100  # Discord's limit

# Short codes keep a modal's custom_id, which carries the pending type,
# region and organizer, under Discord's 100 characters.
_TYPE_CODES = {ONLINE: "o", MAJOR: "m", REGIONAL: "r"}
_REGION_CODES = {region: str(i) for i, region in enumerate(REGIONS)}

_OWNER_ID_PATTERN = re.compile(r"^[A-Za-z0-9]{1,40}$")
_EVENT_ID_PATTERN = re.compile(r"^[a-z0-9]{1,20}$")
_DISCORD_ID_PATTERN = re.compile(r"^\d{1,20}$")
# MIRROR: jobs/deferred_worker/worker_startgg_api.py _STARTGG_SLUG_PATTERN — keep in sync.
_STARTGG_SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")
# MIRROR: jobs/deferred_worker/worker_startgg_api.py _STARTGG_SHORT_NAME_PATTERN — keep in sync.
_STARTGG_SHORT_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,99}$")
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
        raise EventInputError("Pick a region from the list.")
    return value

def check_type(value: Optional[str]) -> str:
    if value not in TYPES:
        raise EventInputError("Pick a type from the list: Online, Major or Regional.")
    return value

def check_discord_id(value: Optional[str]) -> str:
    if not isinstance(value, str) or not _DISCORD_ID_PATTERN.match(value):
        raise EventInputError("Pick the organizer from the list of server members.")
    return value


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

def normalize_event_url(link: Optional[str]) -> Optional[str]:
    """A start.gg tournament link becomes https://www.start.gg/tournament/<slug>
    and a short link https://www.start.gg/<short name>, silently dropping any
    page after it. Other links are kept as they are."""
    slug = startgg_slug(link)
    if slug:
        return STARTGG_TOURNAMENT_URL.format(slug=slug)
    short_name = startgg_short_name(link)
    return STARTGG_SHORT_URL.format(short_name=short_name) if short_name else link

def check_text_fields(values: dict, event_type: str) -> Tuple[dict, List[str]]:
    """Checks the modal's fields for this type. Returns (fields to save, notes
    about dropped links). A missing required field or one over its cap raises:
    Discord enforces both in the modal, so only an edited request gets here."""
    fields = {
        NAME: clean_text(values.get(NAME)),
        DESCRIPTION: clean_text(values.get(DESCRIPTION), keep_newlines=True),
    }
    checks = [(NAME, "Event name", NAME_MAX, True), (DESCRIPTION, "Description", DESCRIPTION_MAX, False)]
    if event_type == ONLINE:
        fields[FREQUENCY] = clean_text(values.get(FREQUENCY))
        checks.append((FREQUENCY, "Frequency", FREQUENCY_MAX, True))
    for key, label, cap, required in checks:
        if len(fields[key]) > cap:
            raise EventInputError(f"{label} is longer than {cap} characters, so I saved nothing.")
        if required and not fields[key]:
            raise EventInputError(f"{label} is required, so I saved nothing.")

    event_url_input = clean_text(values.get(EVENT_URL))
    if event_type in DATED_TYPES and not event_url_input:
        raise EventInputError("Event link is required, so I saved nothing.")

    notes = []
    for key, label in LINK_LABELS.items():
        link, reason = check_link(clean_text(values.get(key)))
        fields[key] = link
        if reason:
            notes.append(f"I left out the {label}: {reason}.")
    fields[EVENT_URL] = normalize_event_url(fields[EVENT_URL])
    fields[DESCRIPTION] = fields[DESCRIPTION] or None
    return fields, notes


##########################################
# Ids                                    #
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
        raise EventInputError("That button or form has expired, so I changed nothing. Run the command again.")
    return parts

def build_event_ref(owner_id: str, event_id: str) -> str:
    """How an event is named in pick lists and custom_ids: "<owner_id>|<event_id>"."""
    return build_custom_id(owner_id, event_id)

def parse_event_ref(owner_id: Optional[str], event_id: Optional[str]) -> Optional[Tuple[str, str]]:
    if owner_id and event_id and _OWNER_ID_PATTERN.match(owner_id) and _EVENT_ID_PATTERN.match(event_id):
        return owner_id, event_id
    return None

def build_pending_custom_id(prefix: str, ref: Optional[str], event_type: str, region: str,
                            organizer: Optional[Tuple[str, str]]) -> str:
    """A modal's custom_id: prefix, [event ref,] type, region, organizer id,
    organizer name. An online event carries its organizer, the name last and
    trimmed so the whole fits Discord's limit. A major or regional lists no
    organizer: it carries only the id of one that was given, so the save reply
    can say it was left out, and never a name."""
    organizer_discord_id, organizer_name = organizer or ("", "")
    if event_type != ONLINE:
        organizer_name = ""
    head = [prefix] + ([ref] if ref else []) + [_TYPE_CODES[event_type], _REGION_CODES[region], organizer_discord_id]
    custom_id = build_custom_id(*head, "")
    return custom_id + organizer_name[:CUSTOM_ID_MAX - len(custom_id)]

def parse_pending(type_code: str, region_code: str, organizer_discord_id: str,
                  organizer_name: str) -> Tuple[str, str, Optional[Tuple[str, str]], bool]:
    """Reads back (type, region, organizer, organizer left out), checking each
    again. An online event must have an organizer; a major or regional never
    keeps one, and "left out" says one was given anyway."""
    event_type = check_type(next((t for t, code in _TYPE_CODES.items() if code == type_code), None))
    region = check_region(next((r for r, code in _REGION_CODES.items() if code == region_code), None))
    if event_type != ONLINE:
        return event_type, region, None, bool(organizer_discord_id)
    return event_type, region, (check_discord_id(organizer_discord_id), check_organizer_name(organizer_name)), False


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

def saved_head(event: Event) -> str:
    """The first lines of a save reply: the event, then its organizer if it
    has one (only online events do). An online event's frequency ends the last
    line; for a major or regional, the worker adds the dates there."""
    head = f"Saved: {event.name} ({REGIONS.get(event.region, event.region)}, {TYPES.get(event.event_type, event.event_type)})"
    if event.organizer_name:
        head += f"\nOrganized by {event.organizer_name}"
    if event.event_type == ONLINE:
        head += f" · {event.frequency}"
    return head

def saved_tail(notes: List[str]) -> str:
    return "\n".join([f"It's on the events page: {constants.EVENTS_PAGE_URL}", *notes])

NO_STARTGG_NOTE = (
    "No dates: the event link isn't a start.gg tournament, so I can't get its dates. "
    "It won't show on the events page until it has one; use Edit details to change the link."
)

def describe_saved(event: Event, notes: List[str]) -> str:
    """The reply after a save that needs no start.gg lookup (events design 4.1 step 3)."""
    head = saved_head(event)
    if event.event_type != ONLINE:
        if event.start_at:
            head += f" · {describe_dates(event.start_at, event.end_at)}"
        else:
            notes = [NO_STARTGG_NOTE, *notes]
    return f"{head}\n{saved_tail(notes)}"

def describe_list_line(event: Event) -> str:
    if event.event_type == ONLINE:
        when = event.frequency
    elif event.start_at:
        when = describe_dates(event.start_at, event.end_at)
    else:
        when = "no dates yet"
    kind = TYPES.get(event.event_type, event.event_type)
    return f"- {event.name} ({REGIONS.get(event.region, event.region)}, {kind}): {when}"


##########################################
# Payloads                               #
##########################################
def build_event_modal(custom_id: str, event_type: str, event: Optional[Event] = None) -> ModalResponse:
    """The modal for this type (events design 4.1): online has five fields,
    a major or regional four. Pre-filled from `event` when editing."""
    def value(key):
        return getattr(event, key) if event else None

    if event_type == ONLINE:
        fields = [
            TextField(NAME, "Event name", NAME_MAX, required=True, value=value(NAME)),
            TextField(FREQUENCY, "Frequency", FREQUENCY_MAX, required=True, value=value(FREQUENCY),
                      description=FREQUENCY_HINT),
            TextField(DESCRIPTION, "Description", DESCRIPTION_MAX, required=False, paragraph=True, value=value(DESCRIPTION)),
            TextField(EVENT_URL, "Event link", LINK_MAX, required=False, value=value(EVENT_URL)),
            TextField(COMMUNITY_URL, "Community link", LINK_MAX, required=False, value=value(COMMUNITY_URL)),
        ]
    else:
        fields = [
            TextField(NAME, "Event name", NAME_MAX, required=True, value=value(NAME)),
            TextField(EVENT_URL, "Event link", LINK_MAX, required=True, value=value(EVENT_URL),
                      description=STARTGG_HINT),
            TextField(DESCRIPTION, "Description", DESCRIPTION_MAX, required=False, paragraph=True, value=value(DESCRIPTION)),
            TextField(COMMUNITY_URL, "Community link", LINK_MAX, required=False, value=value(COMMUNITY_URL)),
        ]
    verb = "Edit" if event else "New"
    title = f"{verb} online event" if event_type == ONLINE else f"{verb} {event_type}"
    return ModalResponse(custom_id=custom_id, title=title, fields=fields)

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
