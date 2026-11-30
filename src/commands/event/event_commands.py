"""The event commands, their modals and their buttons (events design 4.1).

Each handler is the same short flow: the role check, the ownership check where
an event is named, the input rules, then one DynamoDB read or write. A major
or regional with a start.gg link also hands the date lookup to the deferred
worker, which edits the "Saving…" reply into the result.
"""
from datetime import datetime, timezone
from typing import Optional

import commands.event.event_helper as event_helper
import constants
import database.dynamodb_utils as db_helper
import utils.bot_messages as bot_messages
import utils.deferred_dispatch as deferred_dispatch
import utils.permissions_helper as permissions_helper
from aws_services import AWSServices
from commands.models.discord_event import DiscordEvent
from commands.models.modal_response import ModalResponse
from commands.models.response_message import ResponseMessage
from database.models.bot_config import BotConfig
from database.models.event import DATED_TYPES, ONLINE, Event

# The deferred worker's job name for the start.gg date lookup.
# MIRROR: jobs/deferred_worker/handler.py _COMMAND_HANDLERS key — keep in sync.
STARTGG_DATES_JOB = "startgg-dates"
_DISCORD_MESSAGE_MAX = 2000


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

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

def _host_option(event: DiscordEvent) -> Optional[tuple]:
    """(host id, host name) from the `host` user option, or None if it's left out."""
    host_id = event.get_command_input_value("host")
    if host_id is None:
        return None
    host_name = event.get_resolved_display_name(host_id)
    if host_name is None:
        raise event_helper.EventInputError("Pick the host from the list of server members.")
    return event_helper.check_discord_id(host_id), host_name

def _saved_reply(saved: Event, notes: list) -> ResponseMessage:
    return ResponseMessage(
        content=event_helper.describe_saved(saved, notes),
        components=event_helper.edit_details_buttons(saved),
    )

def _reply_after_save(event: DiscordEvent, aws_services: AWSServices, saved: Event, notes: list,
                      needs_dates: bool) -> ResponseMessage:
    """Reply now, or hand the start.gg date lookup to the deferred worker and
    reply "Saving…" for it to edit."""
    if not needs_dates:
        return _saved_reply(saved, notes)
    details = {
        "organizer_id": saved.organizer_id,
        "event_id": saved.event_id,
        "event_url": saved.event_url,
        "slug": event_helper.startgg_slug(saved.event_url),
        "head": event_helper.saved_head(saved),
        "tail": event_helper.saved_tail(notes),
        "components": event_helper.edit_details_buttons(saved),
    }
    try:
        deferred_dispatch.dispatch(STARTGG_DATES_JOB, event, aws_services, details)
    except Exception as e:
        print(f"[event] deferred dispatch failed: {type(e).__name__}: {e}")
        return _saved_reply(saved, [bot_messages.DATES_LOOKUP_FAILED, *notes])
    return ResponseMessage(content=bot_messages.SAVING)


##########################################
# Commands                               #
##########################################
def add(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage | ModalResponse:
    """/event-add: checks the choices, then opens the modal for that type."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return config
    event_type = event_helper.check_type(event.get_command_input_value("type"))
    region = event_helper.check_region(event.get_command_input_value("region"))
    host_id, host_name = _host_option(event) or (event.get_user_id(), event.get_display_name())
    custom_id = event_helper.build_pending_custom_id(event_helper.NEW_MODAL, None, event_type, region, host_id, host_name)
    return event_helper.build_event_modal(custom_id, event_type)

def edit(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage | ModalResponse:
    """/event-edit: opens the pre-filled modal. Any type, region or host given
    is saved with the modal's Submit; a new type switches the modal's fields."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return config
    saved = _get_picked_event_or_fail(config, event, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    new_type = event.get_command_input_value("type")
    event_type = event_helper.check_type(new_type) if new_type is not None else saved.event_type
    new_region = event.get_command_input_value("region")
    region = event_helper.check_region(new_region) if new_region is not None else saved.region
    host_id, host_name = _host_option(event) or (saved.host_discord_id, saved.host_name)
    return _edit_modal(saved, event_type, region, host_id, host_name)

def _edit_modal(saved: Event, event_type: str, region: str, host_id: str, host_name: str) -> ModalResponse:
    ref = event_helper.build_event_ref(saved.organizer_id, saved.event_id)
    custom_id = event_helper.build_pending_custom_id(event_helper.EDIT_MODAL, ref, event_type, region, host_id, host_name)
    return event_helper.build_event_modal(custom_id, event_type, event=saved)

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
    """/event-list: the caller's own events."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return config
    events = db_helper.get_events_for_organizer(_caller_organizer_id(event), aws_services.dynamodb_table)
    if not events:
        return ResponseMessage(content=bot_messages.NO_EVENTS)
    lines = [event_helper.describe_list_line(e) for e in sorted(events, key=lambda e: e.name.lower())]
    content = "Your events:\n" + "\n".join(lines)
    if len(content) > _DISCORD_MESSAGE_MAX:
        content = content[:_DISCORD_MESSAGE_MAX - 1] + "…"
    return ResponseMessage(content=content)


##########################################
# Modal submits                          #
##########################################
def submit_new(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The new-event modal. Type, region and host ride in the custom_id and are checked again."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return config
    event_type, region, host_id, host_name = event_helper.parse_pending(*event_helper.split_custom_id(event.get_custom_id(), 4))
    fields, notes = event_helper.check_text_fields(event.get_modal_values(), event_type)
    organizer_id = _caller_organizer_id(event)
    now = _timestamp()
    new_event = Event(
        event_id=event_helper.new_event_id(),
        organizer_id=organizer_id,
        event_type=event_type,
        region=region,
        host_discord_id=host_id,
        host_name=host_name,
        created_at=now,
        updated_at=now,
        **fields,
    )
    table = aws_services.dynamodb_table
    db_helper.put_profile_if_missing(organizer_id, event.get_username(), event.get_user_id(), table)
    db_helper.put_new_event(new_event, table)
    print(f"[event] Added org={organizer_id} event={new_event.event_id}")
    needs_dates = event_type in DATED_TYPES and event_helper.startgg_slug(new_event.event_url) is not None
    return _reply_after_save(event, aws_services, new_event, notes, needs_dates)

def submit_edit(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The edit modal: saves the fields and any new type, region or host. A
    major or regional whose link changed, or that has no dates yet, gets its
    dates from start.gg again; until then it has none."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return config
    organizer_id, event_id, *pending = event_helper.split_custom_id(event.get_custom_id(), 6)
    event_type, region, host_id, host_name = event_helper.parse_pending(*pending)
    saved = _get_modifiable_event_or_fail(config, event, organizer_id, event_id, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    fields, notes = event_helper.check_text_fields(event.get_modal_values(), event_type)

    link_changed = fields[event_helper.EVENT_URL] != saved.event_url
    type_was_dated = saved.event_type in DATED_TYPES
    saved.event_type, saved.region, saved.host_discord_id, saved.host_name = event_type, region, host_id, host_name
    for key, value in fields.items():
        setattr(saved, key, value)
    needs_dates = False
    if event_type == ONLINE:
        saved.start_date = saved.end_date = None
    else:
        saved.frequency = None
        if link_changed or not type_was_dated:
            saved.start_date = saved.end_date = None
        needs_dates = event_helper.startgg_slug(saved.event_url) is not None and not saved.start_date
    saved.updated_at = _timestamp()

    if not db_helper.put_existing_event(saved, aws_services.dynamodb_table):
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND)
    print(f"[event] Saved org={saved.organizer_id} event={saved.event_id}")
    return _reply_after_save(event, aws_services, saved, notes, needs_dates)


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
    return _edit_modal(saved, saved.event_type, saved.region, saved.host_discord_id, saved.host_name)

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
