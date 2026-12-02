"""The event commands, their forms and their buttons (docs/events-design.md,
section 3).

Each handler is the same short flow: the role check, the ownership check where
an event is named, the input rules, then one DynamoDB read or write. Any event
with a start.gg link also hands a lookup to the deferred worker on every save,
which edits the "Saving…" reply into the result: a standalone event gets its
dates and images, a series its images only.

The command's options reach the form's submit inside the form's custom_ids
(section 3.4); nothing is written before a form opens. The organizer is shown
only and gives no rights: the owner, who may change the event, is whoever
posted it (the key).
"""
from datetime import datetime, timezone
from typing import Optional, Tuple

import commands.event.event_helper as event_helper
import constants
import database.dynamodb_utils as db_helper
import database.models.event as event_model
import utils.bot_messages as bot_messages
import utils.deferred_dispatch as deferred_dispatch
import utils.permissions_helper as permissions_helper
from aws_services import AWSServices
from commands.event.event_helper import EventInputError, Pending
from commands.models.discord_event import DiscordEvent
from commands.models.modal_response import ModalResponse
from commands.models.response_message import ResponseMessage
from database.models.event import Event
from utils.permissions_helper import BotConfig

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
    """Layers 2 and 3, checked on every edit, remove, button and submit: the
    event must exist and be the caller's, unless the caller is an admin.
    Someone else's event reads the same as a missing one."""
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
        raise EventInputError(bot_messages.PICK_ORGANIZER)
    return event_helper.check_discord_id(organizer_discord_id), event_helper.check_organizer_name(organizer_name)

def _saved_organizer(saved: Event) -> Optional[Tuple[str, str]]:
    if saved.organizer_discord_id and saved.organizer_name:
        return saved.organizer_discord_id, saved.organizer_name
    return None

def _timezone_option(event: DiscordEvent) -> Optional[str]:
    value = event.get_command_input_value("timezone")
    return event_helper.check_timezone(value) if value is not None else None

def _open_form(prefix: str, saved: Optional[Event], pending: Pending) -> ModalResponse | ResponseMessage:
    """The form, or the refusal when a series would have no organizer."""
    if pending.kind == event_model.SERIES and pending.organizer is None:
        return ResponseMessage(content=bot_messages.ORGANIZER_REQUIRED)
    ref = event_helper.build_event_ref(saved.owner_id, saved.event_id) if saved else None
    return event_helper.build_form(prefix, ref, pending, event=saved)

def _saved_reply(saved: Event, notes: list) -> ResponseMessage:
    return ResponseMessage(
        content=event_helper.describe_saved(saved, notes),
        components=event_helper.edit_details_buttons(saved),
    )

def _reply_after_save(event: DiscordEvent, aws_services: AWSServices, saved: Event, notes: list) -> ResponseMessage:
    """Reply now, or hand the start.gg lookup (a standalone event's dates and
    images, a series' images) to the deferred worker and reply "Saving…" for
    it to edit."""
    if not event_helper.has_startgg_link(saved.event_url):
        return _saved_reply(saved, notes)
    details = {
        "owner_id": saved.owner_id,
        "event_id": saved.event_id,
        # The worker writes only to an event still of this kind and type:
        # dates for a standalone event, images only for a series.
        "kind": saved.kind,
        "event_type": saved.event_type,
        "event_url": saved.event_url,
        "slug": event_helper.startgg_slug(saved.event_url),
        # Set when the link is a short link: the worker finds the slug first.
        "short_name": event_helper.startgg_short_name(saved.event_url),
        "head": event_helper.saved_head(saved),
        "tail": event_helper.saved_tail(notes),
        "components": event_helper.edit_details_buttons(saved),
        # The dates it keeps if the lookup fails, for the reply to show; when
        # there are any, a successful lookup says start.gg's replaced them.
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
    """/event-add: checks the options, then opens the form for that type."""
    config = permissions_helper.verify_organizer_or_fail(event)
    if isinstance(config, ResponseMessage):
        return config
    pending = Pending(
        type_choice=event_helper.check_type(event.get_command_input_value("type")),
        region=event_helper.check_region(event.get_command_input_value("region")),
        game=event_helper.check_game(event.get_command_input_value("game")),
        timezone=_timezone_option(event),
        name=event_helper.check_name(event.get_command_input_value("name")),
        organizer=_organizer_option(event),
    )
    return _open_form(event_helper.NEW_MODAL, None, pending)

def _needs_option(field: str, option: str) -> ResponseMessage:
    return ResponseMessage(content=bot_messages.NEEDS_OPTION.format(field=field, option=option))

def _edit_form(saved: Event, event: Optional[DiscordEvent]) -> ModalResponse | ResponseMessage:
    """The pre-filled form for a stored event, with any options given on
    `/event-edit` (none for the Edit details button). A stored kind, type,
    game or region the rules don't know needs its option given."""
    def option(name):
        return event.get_command_input_value(name) if event else None

    new_type, new_game, new_region, new_name = option("type"), option("game"), option("region"), option("name")
    type_choice = event_helper.check_type(new_type) if new_type is not None else event_helper.type_choice_of(saved)
    if type_choice is None:
        return _needs_option("type", "type")
    game = event_helper.check_game(new_game) if new_game is not None else event_helper.game_choice_of(saved.games)
    if game is None:
        return _needs_option("game", "game")
    region = event_helper.check_region(new_region) if new_region is not None else saved.region
    if region not in event_helper.REGIONS:
        return _needs_option("region", "region")
    name = event_helper.check_name(new_name if new_name is not None else saved.name)
    organizer = _organizer_option(event) if event else None
    if event_helper.EVENT_TYPES[type_choice].event_type == event_model.ONLINE:
        organizer = organizer or _saved_organizer(saved)
    pending = Pending(type_choice, region, game, _timezone_option(event) if event else None, name, organizer)
    return _open_form(event_helper.EDIT_MODAL, saved, pending)

def edit(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage | ModalResponse:
    """/event-edit: opens the pre-filled form. Any option given is saved with
    the form's Submit; a new type switches the form's fields. An online event
    keeps its organizer unless a new one is given; a series that would be left
    without one opens no form."""
    config = permissions_helper.verify_organizer_or_fail(event)
    if isinstance(config, ResponseMessage):
        return config
    saved = _get_picked_event_or_fail(config, event, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    return _edit_form(saved, event)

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
# Form submits                           #
##########################################
def _apply_form(target: Event, pending: Pending, organizer_left_out: bool, typed: dict) -> list:
    """Sets what the form and the command decided on `target`. Returns the
    notes for the reply."""
    fields, notes = event_helper.check_text_fields(typed, pending.kind)
    if organizer_left_out:
        notes.append(bot_messages.ORGANIZER_NOT_LISTED)
    target.kind, target.event_type, target.games = pending.kind, pending.event_type, pending.games
    target.region, target.name = pending.region, pending.name
    target.organizer_discord_id, target.organizer_name = pending.organizer or (None, None)
    target.description, target.community_url = fields[event_helper.DESCRIPTION], fields[event_helper.COMMUNITY_URL]
    target.event_url = fields[event_helper.EVENT_URL]
    if pending.kind == event_model.SERIES:
        target.frequency = fields[event_helper.FREQUENCY]
        target.start_at = target.end_at = None
        if pending.timezone:
            notes.append(bot_messages.TIMEZONE_UNUSED)
    else:
        target.frequency = None
        target.start_at, target.end_at, date_notes = event_helper.check_dates(
            typed, pending.zone, event_helper.has_startgg_link(target.event_url))
        notes = date_notes + notes
    return notes

def submit_new(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The new-event form. What the command decided rides in the custom_ids and is checked again."""
    config = permissions_helper.verify_organizer_or_fail(event)
    if isinstance(config, ResponseMessage):
        return config
    _, pending, organizer_left_out, typed = event_helper.read_form(
        event.get_custom_id(), event.get_modal_values(), with_ref=False)
    now = _timestamp()
    new_event = Event(event_id=event_helper.new_event_id(), owner_id=_caller_owner_id(event), kind=None,
                      event_type=None, games=None, region=None, name="", created_at=now, updated_at=now)
    notes = _apply_form(new_event, pending, organizer_left_out, typed)
    db_helper.put_new_event(new_event, aws_services.dynamodb_table)
    print(f"[event] Added org={new_event.owner_id} event={new_event.event_id}")
    return _reply_after_save(event, aws_services, new_event, notes)

def submit_edit(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The edit form: saves the fields and what the command decided. A changed
    link clears the images until the lookup brings the new ones."""
    config = permissions_helper.verify_organizer_or_fail(event)
    if isinstance(config, ResponseMessage):
        return config
    ref, pending, organizer_left_out, typed = event_helper.read_form(
        event.get_custom_id(), event.get_modal_values(), with_ref=True)
    saved = _get_modifiable_event_or_fail(config, event, ref[0], ref[1], aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    previous_link = saved.event_url
    notes = _apply_form(saved, pending, organizer_left_out, typed)
    if saved.event_url != previous_link:
        saved.icon_url = saved.banner_url = None
    saved.updated_at = _timestamp()

    if not db_helper.put_existing_event(saved, aws_services.dynamodb_table):
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND)
    print(f"[event] Saved org={saved.owner_id} event={saved.event_id}")
    return _reply_after_save(event, aws_services, saved, notes)


##########################################
# Buttons                                #
##########################################
def open_edit_details(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage | ModalResponse:
    """The Edit details button: opens the pre-filled form for that event."""
    config = permissions_helper.verify_organizer_or_fail(event)
    if isinstance(config, ResponseMessage):
        return config
    owner_id, event_id = event_helper.split_custom_id(event.get_custom_id(), 2)
    saved = _get_modifiable_event_or_fail(config, event, owner_id, event_id, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    return _edit_form(saved, None)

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
