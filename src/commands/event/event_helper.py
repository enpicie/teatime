"""The rules every event save goes through, and the text and payloads the
event commands reply with (events design, sections 3.2, 4.1 and 5)."""
import calendar
import re
import secrets
import string
import unicodedata
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import List, Optional, Tuple
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, available_timezones

import constants
from commands.models.modal_response import ModalResponse, TextField
from database.models.event import MAJOR, SERIES, Event

# The site's five region tabs, in tab order: stored value -> label.
REGIONS = {
    "north-america": "North America",
    "latam-north": "LATAM North",
    "south-america": "South America",
    "emea": "EMEA",
    "asia": "Asia",
}

# How often a series repeats: stored value -> label offered on the command.
EVERY = {
    "week": "Weekly",
    "2-weeks": "Every 2 weeks",
    "month": "Monthly (same week as the date)",
    "month-last": "Monthly (last one)",
}

# Links must be https and on one of these hosts (or a subdomain, e.g. www.start.gg).
# Noah adds hosts here as organizers need them.
LINK_HOSTS = ("start.gg", "challonge.com", "tonamel.com", "discord.gg", "discord.com")

NAME_MAX = 80
HOST_MAX = 60
ABOUT_MAX = 500
LINK_MAX = 200

# Modal field custom_ids, which are also the Event attribute names they fill.
NAME = "name"
HOST = "host"
ABOUT = "about"
REGISTER_URL = "register_url"
COMMUNITY_URL = "community_url"
LINK_LABELS = {REGISTER_URL: "registration link", COMMUNITY_URL: "community link"}

# custom_id prefixes for the modals and buttons this group sends.
NEW_SERIES_MODAL = "event-new-series"
NEW_MAJOR_MODAL = "event-new-major"
EDIT_MODAL = "event-save"
EDIT_DETAILS_BUTTON = "event-details"
REMOVE_BUTTON = "event-remove"
CANCEL_BUTTON = "event-cancel"

_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_ORGANIZER_ID_PATTERN = re.compile(r"^[A-Za-z0-9]{1,40}$")
_EVENT_ID_PATTERN = re.compile(r"^[a-z0-9]{1,20}$")
_EVENT_ID_ALPHABET = string.ascii_lowercase + string.digits
_EVENT_ID_LENGTH = 6
_ORDINALS = {1: "1st", 2: "2nd", 3: "3rd", 4: "4th"}
_MAX_CHOICES = 25


class EventInputError(ValueError):
    """Input that breaks a rule. bot.py shows the message to the caller as-is
    and nothing is saved."""


##########################################
# Schedule rules                         #
##########################################
def check_region(value: Optional[str]) -> str:
    if value not in REGIONS:
        raise EventInputError("Pick a region from the list.")
    return value

def check_every(value: Optional[str]) -> str:
    if value not in EVERY:
        raise EventInputError("Pick how often it repeats from the list.")
    return value

def check_date(value: Optional[str], option: str = "date") -> str:
    value = (value or "").strip()
    try:
        if not _DATE_PATTERN.match(value):
            raise ValueError
        date.fromisoformat(value)
    except ValueError:
        raise EventInputError(f"I couldn't read `{option}`. Write it as `2026-12-07` (year-month-day).") from None
    return value

def check_time(value: Optional[str]) -> str:
    value = (value or "").strip()
    if not _TIME_PATTERN.match(value):
        raise EventInputError("I couldn't read `time`. Write it as `20:00` (24-hour, hours:minutes).")
    return value

@lru_cache(maxsize=1)
def _timezones_by_lower_name() -> dict:
    return {name.lower(): name for name in available_timezones()}

def check_timezone(value: Optional[str]) -> str:
    """Returns the IANA zone name in its canonical spelling."""
    zone = _timezones_by_lower_name().get((value or "").strip().lower())
    if zone is None:
        raise EventInputError(
            "I don't recognize that time zone. Pick one from the list that appears as you type, "
            "such as `America/New_York`."
        )
    return zone

def check_major_dates(start: str, end: Optional[str]) -> None:
    if end and end < start:
        raise EventInputError("The last day (`end`) can't be before the first day (`date`).")

def timezone_choices(typed: Optional[str]) -> List[str]:
    """Up to 25 zones matching what was typed; spaces match underscores ("new york")."""
    needle = (typed or "").strip().lower().replace(" ", "_")
    matches = sorted(name for lower, name in _timezones_by_lower_name().items() if needle in lower)
    return matches[:_MAX_CHOICES]


##########################################
# Text field rules                       #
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

def check_link(value: str) -> Tuple[Optional[str], Optional[str]]:
    """Returns (link, None) if the link is allowed, (None, reason) if it isn't,
    and (None, None) if it is empty."""
    if not value:
        return None, None
    if len(value) > LINK_MAX:
        return None, f"it is longer than {LINK_MAX} characters"
    if any(c.isspace() for c in value):
        return None, "it has spaces in it"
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

def check_text_fields(values: dict) -> Tuple[dict, List[str]]:
    """Checks the five modal fields. Returns (fields to save, notes about
    dropped links). A missing required field or one over its cap raises:
    Discord enforces both in the modal, so only an edited request gets here."""
    fields = {
        NAME: clean_text(values.get(NAME)),
        HOST: clean_text(values.get(HOST)),
        ABOUT: clean_text(values.get(ABOUT), keep_newlines=True),
    }
    for key, label, cap in ((NAME, "Event name", NAME_MAX), (HOST, "Hosted by", HOST_MAX), (ABOUT, "About", ABOUT_MAX)):
        if len(fields[key]) > cap:
            raise EventInputError(f"{label} is longer than {cap} characters, so I saved nothing.")
    for key, label in ((NAME, "Event name"), (HOST, "Hosted by")):
        if not fields[key]:
            raise EventInputError(f"{label} is required, so I saved nothing.")

    notes = []
    for key, label in LINK_LABELS.items():
        link, reason = check_link(clean_text(values.get(key)))
        fields[key] = link
        if reason:
            notes.append(f"I left out the {label}: {reason}.")
    fields[ABOUT] = fields[ABOUT] or None
    return fields, notes


##########################################
# Ids                                    #
##########################################
def new_event_id() -> str:
    return "".join(secrets.choice(_EVENT_ID_ALPHABET) for _ in range(_EVENT_ID_LENGTH))

def build_custom_id(*parts: str) -> str:
    return constants.CUSTOM_ID_SEPARATOR.join(parts)

def split_custom_id(custom_id: str, count: int) -> List[str]:
    """The parts after the prefix. Wrong shape means a stale or edited request."""
    parts = custom_id.split(constants.CUSTOM_ID_SEPARATOR)[1:]
    if len(parts) != count:
        raise EventInputError("That button or form has expired, so I changed nothing. Run the command again.")
    return parts

def build_event_ref(organizer_id: str, event_id: str) -> str:
    """How an event is named in pick lists and custom_ids: "<organizer_id>|<event_id>"."""
    return build_custom_id(organizer_id, event_id)

def parse_event_ref(organizer_id: Optional[str], event_id: Optional[str]) -> Optional[Tuple[str, str]]:
    if organizer_id and event_id and _ORGANIZER_ID_PATTERN.match(organizer_id) and _EVENT_ID_PATTERN.match(event_id):
        return organizer_id, event_id
    return None


##########################################
# What the replies say                   #
##########################################
def format_day(d: date, with_year: bool = False) -> str:
    text = f"{d:%a} {d.day} {d:%b}"
    return f"{text} {d.year}" if with_year else text

def _week_of_month(d: date) -> Optional[int]:
    """1-4, or None for a date in the 5th week, which counts as the last."""
    week = (d.day - 1) // 7 + 1
    return None if week == 5 else week

def _monthly_date(year: int, month: int, weekday: int, week: Optional[int]) -> date:
    """The week-th given weekday of the month, or the last one when week is None."""
    if week is None:
        last_day = date(year, month, calendar.monthrange(year, month)[1])
        return last_day - timedelta(days=(last_day.weekday() - weekday) % 7)
    first_day = date(year, month, 1)
    return first_day + timedelta(days=(weekday - first_day.weekday()) % 7 + 7 * (week - 1))

def next_date(event: Event, now: datetime) -> Optional[date]:
    """The next day the event happens, from `now` (timezone-aware). A major
    whose last day has passed returns None."""
    if event.event_type == MAJOR:
        start = date.fromisoformat(event.date)
        last = date.fromisoformat(event.end) if event.end else start
        return start if last >= now.date() else None

    local_now = now.astimezone(ZoneInfo(event.timezone))
    today = local_now.date()
    session_over_today = local_now.strftime("%H:%M") > event.time
    anchor = date.fromisoformat(event.date)

    if event.every in ("week", "2-weeks"):
        period = 7 if event.every == "week" else 14
        steps = -(-(today - anchor).days // period)  # ceiling division
        candidate = anchor + timedelta(days=steps * period)
        if candidate == today and session_over_today:
            candidate += timedelta(days=period)
        return candidate

    week = None if event.every == "month-last" else _week_of_month(anchor)
    year, month = today.year, today.month
    for _ in range(3):
        candidate = _monthly_date(year, month, anchor.weekday(), week)
        if candidate > today or (candidate == today and not session_over_today):
            return candidate
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return None

def describe_schedule(event: Event) -> str:
    """"Every Monday, 20:00 America/New_York" for a series; the dates for a major."""
    start = date.fromisoformat(event.date)
    if event.event_type == MAJOR:
        if event.end and event.end != event.date:
            return f"{format_day(start, True)} to {format_day(date.fromisoformat(event.end), True)}"
        return format_day(start, True)
    weekday = f"{start:%A}"
    if event.every == "week":
        repeat = f"Every {weekday}"
    elif event.every == "2-weeks":
        repeat = f"Every other {weekday}"
    else:
        week = None if event.every == "month-last" else _week_of_month(start)
        repeat = f"The {_ORDINALS.get(week, 'last')} {weekday} of each month"
    return f"{repeat}, {event.time} {event.timezone}"

def describe_saved(event: Event, notes: List[str], now: datetime) -> str:
    """The reply after a save (events design 4.1 step 4)."""
    lines = [f"Saved: {event.name} ({REGIONS.get(event.region, event.region)})"]
    schedule = describe_schedule(event)
    if event.event_type == SERIES:
        upcoming = next_date(event, now)
        schedule += f". Next: {format_day(upcoming)}." if upcoming else "."
    else:
        schedule += "."
    lines.append(schedule)
    lines.append(f"It's on the events page: {constants.EVENTS_PAGE_URL}")
    lines.extend(notes)
    return "\n".join(lines)

def describe_list_line(event: Event, now: datetime) -> str:
    upcoming = next_date(event, now)
    if event.event_type == SERIES:
        kind, when = "Series", f"next {format_day(upcoming)}" if upcoming else "no next date"
    else:
        kind, when = "Major", describe_schedule(event) if upcoming else f"{describe_schedule(event)}, over"
    return f"- {event.name} ({REGIONS.get(event.region, event.region)}, {kind}): {when}"


##########################################
# Payloads                               #
##########################################
def build_event_modal(custom_id: str, title: str, event: Optional[Event] = None, host: Optional[str] = None) -> ModalResponse:
    """The five-field modal. Pre-filled from `event` when editing, or with
    `host` (from the organizer's last event) when adding."""
    return ModalResponse(
        custom_id=custom_id,
        title=title,
        fields=[
            TextField(NAME, "Event name", NAME_MAX, required=True, value=event.name if event else None),
            TextField(HOST, "Hosted by", HOST_MAX, required=True, value=event.host if event else host),
            TextField(ABOUT, "About", ABOUT_MAX, required=False, paragraph=True, value=event.about if event else None),
            TextField(REGISTER_URL, "Registration link", LINK_MAX, required=False,
                      value=event.register_url if event else None,
                      placeholder="https://www.start.gg/tournament/..."),
            TextField(COMMUNITY_URL, "Community link", LINK_MAX, required=False,
                      value=event.community_url if event else None,
                      placeholder="https://discord.gg/..."),
        ],
    )

def _button(label: str, custom_id: str, style: int) -> dict:
    # https://discord.com/developers/docs/components/reference#button (type 2)
    return {"type": 2, "style": style, "label": label, "custom_id": custom_id}

def edit_details_buttons(event: Event) -> List[dict]:
    """One action row holding the Edit details button for this event."""
    ref = build_event_ref(event.organizer_id, event.event_id)
    return [{"type": 1, "components": [_button("Edit details", build_custom_id(EDIT_DETAILS_BUTTON, ref), 2)]}]

def remove_buttons(event: Event) -> List[dict]:
    """One action row holding Remove (danger) and Cancel."""
    ref = build_event_ref(event.organizer_id, event.event_id)
    return [{"type": 1, "components": [
        _button("Remove", build_custom_id(REMOVE_BUTTON, ref), 4),
        _button("Cancel", CANCEL_BUTTON, 2),
    ]}]
