"""The event commands, their modals and their buttons (events design 4.1).

Each handler is the same short flow: the role check, the ownership check where
an event is named, the input rules, then one DynamoDB read or write. Any event
with a start.gg link also hands a lookup to the deferred worker on every save,
which edits the "Saving…" reply into the result: a major or regional gets its
dates and images, an online event its images only.

An online event has an organizer, the person the page shows; a major or
regional has none. The organizer is shown only and gives no rights: the
owner, who may change the event, is whoever posted it (the key).
"""
from datetime import datetime, timezone
from typing import Optional, Tuple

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
from utils.permissions_helper import BotConfig
from database.models.event import DATED_TYPES, ONLINE, Event

# The deferred worker's job name for the start.gg lookup.
# MIRROR: jobs/deferred_worker/handler.py _COMMAND_HANDLERS key — keep in sync.
STARTGG_LOOKUP_JOB = "startgg-lookup"
_DISCORD_MESSAGE_MAX = 2000


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def _caller_owner_id(event: DiscordEvent) -> str:
    return db_helper.build_discord_owner_id(event.get_user_id())

def _get_modifiable_event_or_fail(config: BotConfig, event: DiscordEvent, owner_id: Optional[str],
                                  event_id: Optional[str], aws_services: AWSServices) -> Event | ResponseMessage:
    """Layers 2 and 3, checked on every edit, remove and button: the event
    must exist and be the caller's, unless the caller is an admin. Someone
    else's event reads the same as a missing one."""
    ref = event_helper.parse_event_ref(owner_id, event_id)
    if ref is None or not permissions_helper.can_modify(config, event, ref[0]):
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND)
    return db_helper.get_event_or_fail(ref[0], ref[1], aws_services.dynamodb_table)

def _get_picked_event_or_fail(config: BotConfig, event: DiscordEvent, aws_services: AWSServices) -> Event | ResponseMessage:
    """The event named by the `event` option ("<owner_id>|<event_id>")."""
    picked = (event.get_command_input_value("event") or "").split(constants.CUSTOM_ID_SEPARATOR)
    if len(picked) != 2:
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND)
    return _get_modifiable_event_or_fail(config, event, picked[0], picked[1], aws_services)

def _organizer_option(event: DiscordEvent) -> Optional[Tuple[str, str]]:
    """(organizer id, organizer name) from the `organizer` user option, or None if it's left out."""
    organizer_discord_id = event.get_command_input_value("organizer")
    if organizer_discord_id is None:
        return None
    organizer_name = event.get_resolved_display_name(organizer_discord_id)
    if organizer_name is None:
        raise event_helper.EventInputError("Pick the organizer from the list of server members.")
    return event_helper.check_discord_id(organizer_discord_id), organizer_name

def _saved_organizer(saved: Event) -> Optional[Tuple[str, str]]:
    if saved.organizer_discord_id and saved.organizer_name:
        return saved.organizer_discord_id, saved.organizer_name
    return None

def _saved_reply(saved: Event, notes: list) -> ResponseMessage:
    return ResponseMessage(
        content=event_helper.describe_saved(saved, notes),
        components=event_helper.edit_details_buttons(saved),
    )

def _needs_lookup(saved: Event) -> bool:
    """Any event whose link is a start.gg tournament or short link."""
    return bool(event_helper.startgg_slug(saved.event_url) or event_helper.startgg_short_name(saved.event_url))

def _reply_after_save(event: DiscordEvent, aws_services: AWSServices, saved: Event, notes: list) -> ResponseMessage:
    """Reply now, or hand the start.gg lookup (a major or regional's dates and
    images, an online event's images) to the deferred worker and reply
    "Saving…" for it to edit."""
    if not _needs_lookup(saved):
        return _saved_reply(saved, notes)
    details = {
        "owner_id": saved.owner_id,
        "event_id": saved.event_id,
        # The worker writes only to an event still of this type: dates for a
        # major or regional, images only for an online event.
        "event_type": saved.event_type,
        "event_url": saved.event_url,
        "slug": event_helper.startgg_slug(saved.event_url),
        # Set when the link is a short link: the worker finds the slug first.
        "short_name": event_helper.startgg_short_name(saved.event_url),
        "head": event_helper.saved_head(saved),
        "tail": event_helper.saved_tail(notes),
        "components": event_helper.edit_details_buttons(saved),
        # The dates it keeps if the lookup fails, for the reply to show.
        "start_at": saved.start_at,
        "end_at": saved.end_at,
    }
    try:
        deferred_dispatch.dispatch(STARTGG_LOOKUP_JOB, event, aws_services, details)
    except Exception as e:
        print(f"[event] deferred dispatch failed: {type(e).__name__}: {e}")
        return _saved_reply(saved, [bot_messages.LOOKUP_FAILED, *notes])
    return ResponseMessage(content=bot_messages.SAVING)


##########################################
# Commands                               #
##########################################
def add(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage | ModalResponse:
    """/event-add: checks the choices, then opens the modal for that type."""
    config = permissions_helper.verify_organizer_or_fail(event)
    if isinstance(config, ResponseMessage):
        return config
    event_type = event_helper.check_type(event.get_command_input_value("type"))
    region = event_helper.check_region(event.get_command_input_value("region"))
    organizer = _organizer_option(event)
    if event_type == ONLINE and organizer is None:
        return ResponseMessage(content=bot_messages.ORGANIZER_REQUIRED)
    custom_id = event_helper.build_pending_custom_id(event_helper.NEW_MODAL, None, event_type, region, organizer)
    return event_helper.build_event_modal(custom_id, event_type)

def edit(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage | ModalResponse:
    """/event-edit: opens the pre-filled modal. Any type, region or organizer
    given is saved with the modal's Submit; a new type switches the modal's
    fields. An online event keeps its organizer unless a new one is given;
    one that would be left without one opens no modal."""
    config = permissions_helper.verify_organizer_or_fail(event)
    if isinstance(config, ResponseMessage):
        return config
    saved = _get_picked_event_or_fail(config, event, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    new_type = event.get_command_input_value("type")
    event_type = event_helper.check_type(new_type) if new_type is not None else saved.event_type
    new_region = event.get_command_input_value("region")
    region = event_helper.check_region(new_region) if new_region is not None else saved.region
    organizer = _organizer_option(event)
    if event_type == ONLINE:
        organizer = organizer or _saved_organizer(saved)
    return _edit_modal(saved, event_type, region, organizer)

def _edit_modal(saved: Event, event_type: str, region: str,
                organizer: Optional[Tuple[str, str]]) -> ModalResponse | ResponseMessage:
    if event_type == ONLINE and organizer is None:
        return ResponseMessage(content=bot_messages.ORGANIZER_REQUIRED)
    ref = event_helper.build_event_ref(saved.owner_id, saved.event_id)
    custom_id = event_helper.build_pending_custom_id(event_helper.EDIT_MODAL, ref, event_type, region, organizer)
    return event_helper.build_event_modal(custom_id, event_type, event=saved)

def remove(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """/event-remove: asks first, with Remove and Cancel buttons."""
    config = permissions_helper.verify_organizer_or_fail(event)
    if isinstance(config, ResponseMessage):
        return config
    saved = _get_picked_event_or_fail(config, event, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    return ResponseMessage(content=f"Remove {saved.name}?", components=event_helper.remove_buttons(saved))

def list_events(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """/event-list: the caller's own events."""
    config = permissions_helper.verify_organizer_or_fail(event)
    if isinstance(config, ResponseMessage):
        return config
    events = db_helper.get_events_for_owner(_caller_owner_id(event), aws_services.dynamodb_table)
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
    """The new-event modal. Type, region and organizer ride in the custom_id and are checked again."""
    config = permissions_helper.verify_organizer_or_fail(event)
    if isinstance(config, ResponseMessage):
        return config
    pending = event_helper.parse_pending(*event_helper.split_custom_id(event.get_custom_id(), 4))
    event_type, region, organizer, organizer_left_out = pending
    fields, notes = event_helper.check_text_fields(event.get_modal_values(), event_type)
    if organizer_left_out:
        notes.append(bot_messages.ORGANIZER_NOT_LISTED)
    owner_id = _caller_owner_id(event)
    organizer_discord_id, organizer_name = organizer or (None, None)
    now = _timestamp()
    new_event = Event(
        event_id=event_helper.new_event_id(),
        owner_id=owner_id,
        event_type=event_type,
        region=region,
        organizer_discord_id=organizer_discord_id,
        organizer_name=organizer_name,
        created_at=now,
        updated_at=now,
        **fields,
    )
    table = aws_services.dynamodb_table
    db_helper.put_new_event(new_event, table)
    print(f"[event] Added org={owner_id} event={new_event.event_id}")
    return _reply_after_save(event, aws_services, new_event, notes)

def submit_edit(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The edit modal: saves the fields and any new type, region or organizer.
    A major or regional keeps no organizer. Any event with a start.gg link gets
    its images from start.gg again on every save, and a major or regional its
    dates. A changed link clears both until then; a major or regional that was
    online has no dates until then; an online event has none."""
    config = permissions_helper.verify_organizer_or_fail(event)
    if isinstance(config, ResponseMessage):
        return config
    owner_id, event_id, *pending = event_helper.split_custom_id(event.get_custom_id(), 6)
    event_type, region, organizer, organizer_left_out = event_helper.parse_pending(*pending)
    saved = _get_modifiable_event_or_fail(config, event, owner_id, event_id, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    fields, notes = event_helper.check_text_fields(event.get_modal_values(), event_type)
    if organizer_left_out:
        notes.append(bot_messages.ORGANIZER_NOT_LISTED)

    link_changed = fields[event_helper.EVENT_URL] != saved.event_url
    type_was_dated = saved.event_type in DATED_TYPES
    saved.event_type, saved.region = event_type, region
    saved.organizer_discord_id, saved.organizer_name = organizer or (None, None)
    for key, value in fields.items():
        setattr(saved, key, value)
    if event_type == ONLINE or link_changed or not type_was_dated:
        saved.start_at = saved.end_at = None
    if link_changed:
        saved.icon_url = saved.banner_url = None
    if event_type != ONLINE:
        saved.frequency = None
    saved.updated_at = _timestamp()

    if not db_helper.put_existing_event(saved, aws_services.dynamodb_table):
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND)
    print(f"[event] Saved org={saved.owner_id} event={saved.event_id}")
    return _reply_after_save(event, aws_services, saved, notes)


##########################################
# Buttons                                #
##########################################
def open_edit_details(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage | ModalResponse:
    """The Edit details button: opens the pre-filled modal for that event."""
    config = permissions_helper.verify_organizer_or_fail(event)
    if isinstance(config, ResponseMessage):
        return config
    owner_id, event_id = event_helper.split_custom_id(event.get_custom_id(), 2)
    saved = _get_modifiable_event_or_fail(config, event, owner_id, event_id, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    return _edit_modal(saved, saved.event_type, saved.region, _saved_organizer(saved))

def confirm_remove(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The Remove button: deletes the event and edits the question into the answer."""
    config = permissions_helper.verify_organizer_or_fail(event)
    if isinstance(config, ResponseMessage):
        return config
    owner_id, event_id = event_helper.split_custom_id(event.get_custom_id(), 2)
    ref = event_helper.parse_event_ref(owner_id, event_id)
    if ref is None or not permissions_helper.can_modify(config, event, ref[0]):
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND).as_update()
    removed = db_helper.delete_event(ref[0], ref[1], aws_services.dynamodb_table)
    if removed is None:
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND).as_update()
    print(f"[event] Removed org={removed.owner_id} event={removed.event_id}")
    return ResponseMessage(content=f"Removed {removed.name}.").as_update()

def cancel_remove(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The Cancel button: changes nothing and clears the buttons."""
    config = permissions_helper.verify_organizer_or_fail(event)
    if isinstance(config, ResponseMessage):
        return config
    return ResponseMessage(content=bot_messages.REMOVE_CANCELLED).as_update()
