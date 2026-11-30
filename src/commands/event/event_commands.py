"""The event commands, their modals and their buttons (events design 4.1).

Each handler is the same short flow: the role check, the ownership check where
an event is named, the input rules, then one DynamoDB read or write.
"""
from datetime import datetime, timezone
from typing import Optional

import commands.event.event_helper as event_helper
import constants
import database.dynamodb_utils as db_helper
import utils.bot_messages as bot_messages
import utils.permissions_helper as permissions_helper
from aws_services import AWSServices
from commands.event.event_helper import EventInputError
from commands.models.discord_event import DiscordEvent
from commands.models.modal_response import ModalResponse
from commands.models.response_message import ResponseMessage
from database.models.bot_config import BotConfig
from database.models.event import MAJOR, SERIES, Event

SERIES_ONLY_OPTIONS = ("time", "timezone", "every")
MAJOR_ONLY_OPTIONS = ("end",)
_DISCORD_MESSAGE_MAX = 2000


def _now() -> datetime:
    return datetime.now(timezone.utc)

def _timestamp() -> str:
    return _now().strftime("%Y-%m-%dT%H:%M:%SZ")

def _caller_organizer_id(event: DiscordEvent) -> str:
    return db_helper.build_discord_organizer_id(event.get_user_id())

def _get_modifiable_event_or_fail(config: BotConfig, event: DiscordEvent, organizer_id: Optional[str],
                                  event_id: Optional[str], aws_services: AWSServices) -> Event | ResponseMessage:
    """Layers 2 and 3, checked on every edit, remove and button: the event
    must exist and be the caller's, unless the caller is an admin. Someone
    else's event reads the same as a missing one."""
    ref = event_helper.parse_event_ref(organizer_id, event_id)
    if ref is None or not permissions_helper.can_modify(config, event, ref[0]):
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND)
    return db_helper.get_event_or_fail(ref[0], ref[1], aws_services.dynamodb_table)

def _get_picked_event_or_fail(config: BotConfig, event: DiscordEvent, aws_services: AWSServices) -> Event | ResponseMessage:
    """The event named by the `event` option ("<organizer_id>|<event_id>")."""
    picked = (event.get_command_input_value("event") or "").split(constants.CUSTOM_ID_SEPARATOR)
    if len(picked) != 2:
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND)
    return _get_modifiable_event_or_fail(config, event, picked[0], picked[1], aws_services)

def _saved_reply(saved: Event, notes: list) -> ResponseMessage:
    return ResponseMessage(
        content=event_helper.describe_saved(saved, notes, _now()),
        components=event_helper.edit_details_buttons(saved),
    )

def _last_host(organizer_id: str, aws_services: AWSServices) -> Optional[str]:
    """The host of the organizer's most recently saved event, to pre-fill the add modal."""
    events = db_helper.get_events_for_organizer(organizer_id, aws_services.dynamodb_table)
    latest = max(events, key=lambda e: e.updated_at, default=None)
    return latest.host if latest else None

def _edit_modal(saved: Event) -> ModalResponse:
    ref = event_helper.build_event_ref(saved.organizer_id, saved.event_id)
    title = "Edit series" if saved.event_type == SERIES else "Edit major"
    return event_helper.build_event_modal(event_helper.build_custom_id(event_helper.EDIT_MODAL, ref), title, event=saved)


##########################################
# Commands                               #
##########################################
def add_series(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage | ModalResponse:
    """/event-add-series: checks the schedule, then opens the "New series" modal."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return config
    custom_id = event_helper.build_custom_id(
        event_helper.NEW_SERIES_MODAL,
        event_helper.check_region(event.get_command_input_value("region")),
        event_helper.check_date(event.get_command_input_value("date")),
        event_helper.check_time(event.get_command_input_value("time")),
        event_helper.check_timezone(event.get_command_input_value("timezone")),
        event_helper.check_every(event.get_command_input_value("every")),
    )
    host = _last_host(_caller_organizer_id(event), aws_services)
    return event_helper.build_event_modal(custom_id, "New series", host=host)

def add_major(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage | ModalResponse:
    """/event-add-major: checks the dates, then opens the "New major" modal."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return config
    start = event_helper.check_date(event.get_command_input_value("date"))
    end_input = event.get_command_input_value("end")
    end = event_helper.check_date(end_input, "end") if end_input is not None else ""
    event_helper.check_major_dates(start, end)
    custom_id = event_helper.build_custom_id(
        event_helper.NEW_MAJOR_MODAL,
        event_helper.check_region(event.get_command_input_value("region")),
        start,
        end,
    )
    host = _last_host(_caller_organizer_id(event), aws_services)
    return event_helper.build_event_modal(custom_id, "New major", host=host)

def edit(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage | ModalResponse:
    """/event-edit: with only `event`, opens the pre-filled modal; with any
    schedule option, saves those at once."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return config
    saved = _get_picked_event_or_fail(config, event, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved

    changes = {i.name: i.value for i in event.get_all_command_inputs() if i.name != "event"}
    if not changes:
        return _edit_modal(saved)

    wrong = MAJOR_ONLY_OPTIONS if saved.event_type == SERIES else SERIES_ONLY_OPTIONS
    misplaced = [name for name in changes if name in wrong]
    if misplaced:
        kind = "a series" if saved.event_type == SERIES else "a major"
        raise EventInputError(f"`{misplaced[0]}` doesn't apply to {kind}, so I changed nothing.")

    if "region" in changes:
        saved.region = event_helper.check_region(changes["region"])
    if "date" in changes:
        saved.date = event_helper.check_date(changes["date"])
    if "time" in changes:
        saved.time = event_helper.check_time(changes["time"])
    if "timezone" in changes:
        saved.timezone = event_helper.check_timezone(changes["timezone"])
    if "every" in changes:
        saved.every = event_helper.check_every(changes["every"])
    if "end" in changes:
        saved.end = event_helper.check_date(changes["end"], "end")
    if saved.event_type == MAJOR:
        event_helper.check_major_dates(saved.date, saved.end)

    saved.updated_at = _timestamp()
    if not db_helper.put_existing_event(saved, aws_services.dynamodb_table):
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND)
    print(f"[event] Saved schedule org={saved.organizer_id} event={saved.event_id}")
    return _saved_reply(saved, [])

def remove(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """/event-remove: asks first, with Remove and Cancel buttons."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return config
    saved = _get_picked_event_or_fail(config, event, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    return ResponseMessage(content=f"Remove {saved.name}?", components=event_helper.remove_buttons(saved))

def list_events(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """/event-list: the caller's own events with their next dates."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return config
    events = db_helper.get_events_for_organizer(_caller_organizer_id(event), aws_services.dynamodb_table)
    if not events:
        return ResponseMessage(content=bot_messages.NO_EVENTS)
    now = _now()
    lines = [event_helper.describe_list_line(e, now) for e in sorted(events, key=lambda e: e.name.lower())]
    content = "Your events:\n" + "\n".join(lines)
    if len(content) > _DISCORD_MESSAGE_MAX:
        content = content[:_DISCORD_MESSAGE_MAX - 1] + "…"
    return ResponseMessage(content=content)


##########################################
# Modal submits                          #
##########################################
def _save_new_event(event: DiscordEvent, aws_services: AWSServices, schedule: dict) -> ResponseMessage:
    fields, notes = event_helper.check_text_fields(event.get_modal_values())
    organizer_id = _caller_organizer_id(event)
    now = _timestamp()
    new_event = Event(
        event_id=event_helper.new_event_id(),
        organizer_id=organizer_id,
        created_at=now,
        updated_at=now,
        **schedule,
        **fields,
    )
    table = aws_services.dynamodb_table
    db_helper.put_profile_if_missing(organizer_id, event.get_username(), event.get_user_id(), table)
    db_helper.put_new_event(new_event, table)
    print(f"[event] Added org={organizer_id} event={new_event.event_id}")
    return _saved_reply(new_event, notes)

def submit_new_series(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The "New series" modal. The schedule rides in the custom_id and is checked again."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return config
    region, start, time, zone, every = event_helper.split_custom_id(event.get_custom_id(), 5)
    return _save_new_event(event, aws_services, {
        "event_type": SERIES,
        "region": event_helper.check_region(region),
        "date": event_helper.check_date(start),
        "time": event_helper.check_time(time),
        "timezone": event_helper.check_timezone(zone),
        "every": event_helper.check_every(every),
    })

def submit_new_major(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The "New major" modal. The dates ride in the custom_id and are checked again."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return config
    region, start, end = event_helper.split_custom_id(event.get_custom_id(), 3)
    start = event_helper.check_date(start)
    end = event_helper.check_date(end, "end") if end else None
    event_helper.check_major_dates(start, end)
    return _save_new_event(event, aws_services, {
        "event_type": MAJOR,
        "region": event_helper.check_region(region),
        "date": start,
        "end": end,
    })

def submit_edit(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The edit modal: replaces the five text fields of an existing event."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return config
    organizer_id, event_id = event_helper.split_custom_id(event.get_custom_id(), 2)
    saved = _get_modifiable_event_or_fail(config, event, organizer_id, event_id, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    fields, notes = event_helper.check_text_fields(event.get_modal_values())
    for key, value in fields.items():
        setattr(saved, key, value)
    saved.updated_at = _timestamp()
    if not db_helper.put_existing_event(saved, aws_services.dynamodb_table):
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND)
    print(f"[event] Saved details org={saved.organizer_id} event={saved.event_id}")
    return _saved_reply(saved, notes)


##########################################
# Buttons                                #
##########################################
def open_edit_details(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage | ModalResponse:
    """The Edit details button: opens the pre-filled modal for that event."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return config
    organizer_id, event_id = event_helper.split_custom_id(event.get_custom_id(), 2)
    saved = _get_modifiable_event_or_fail(config, event, organizer_id, event_id, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    return _edit_modal(saved)

def confirm_remove(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The Remove button: deletes the event and edits the question into the answer."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return config
    organizer_id, event_id = event_helper.split_custom_id(event.get_custom_id(), 2)
    ref = event_helper.parse_event_ref(organizer_id, event_id)
    if ref is None or not permissions_helper.can_modify(config, event, ref[0]):
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND).as_update()
    removed = db_helper.delete_event(ref[0], ref[1], aws_services.dynamodb_table)
    if removed is None:
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND).as_update()
    print(f"[event] Removed org={removed.organizer_id} event={removed.event_id}")
    return ResponseMessage(content=f"Removed {removed.name}.").as_update()

def cancel_remove(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The Cancel button: changes nothing and clears the buttons."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return config
    return ResponseMessage(content=bot_messages.REMOVE_CANCELLED).as_update()
