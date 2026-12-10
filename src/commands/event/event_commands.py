"""The series and event commands, their forms and their buttons
(docs/events-design.md, "The bot").

Each handler is the same short flow: the role check, the ownership check where
an event is named, the input rules, then one DynamoDB read or write. Any event
with a start.gg link also hands a lookup to the deferred worker on every save,
which edits the "Saving…" reply into the result: a standalone event gets its
dates and images, a series its images only.

A record's name, game, region, kind and type are fixed when it is added; its
organizer is the person who added it. A new form's id carries what the
command decided; an edit form's id names the record ("From command to form"). Nothing is
written before a form opens.
"""
from datetime import datetime, timezone
from typing import Optional

import commands.event.event_helper as event_helper
import commands.image.image_helper as image_helper
import constants
import database.dynamodb_utils as db_helper
import database.models.event as event_model
import utils.bot_messages as bot_messages
import utils.deferred_dispatch as deferred_dispatch
import utils.permissions_helper as permissions_helper
from aws_services import AWSServices
from commands.models.discord_event import DiscordEvent
from commands.models.modal_response import ModalResponse
from commands.models.response_message import ResponseMessage
from database.models.event import Event
from utils.permissions_helper import BotConfig

# The deferred worker's job name for the start.gg lookup.
# MIRROR: jobs/deferred_worker/handler.py _COMMAND_HANDLERS key — keep in sync.
STARTGG_LOOKUP_JOB = "startgg-lookup"


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def _caller_owner_id(event: DiscordEvent) -> str:
    return db_helper.build_discord_owner_id(event.get_user_id())

def get_modifiable_event_or_fail(config: BotConfig, event: DiscordEvent, owner_id: Optional[str],
                                  event_id: Optional[str], aws_services: AWSServices) -> Event | ResponseMessage:
    """Layers 2 and 3, checked on every edit, remove, button and submit: the
    event must exist and be the caller's, unless the caller is an admin.
    Someone else's event reads the same as a missing one."""
    ref = event_helper.parse_event_ref(owner_id, event_id)
    if ref is None or not permissions_helper.can_modify(config, event, ref[0]):
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND)
    return db_helper.get_event_or_fail(ref[0], ref[1], aws_services.dynamodb_table)

def get_picked_event_or_fail(config: BotConfig, event: DiscordEvent, option: str,
                              aws_services: AWSServices) -> Event | ResponseMessage:
    """The record named by a pick-list option ("<owner_id>|<event_id>")."""
    picked = (event.get_command_input_value(option) or "").split(constants.CUSTOM_ID_SEPARATOR)
    if len(picked) != 2:
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND)
    return get_modifiable_event_or_fail(config, event, picked[0], picked[1], aws_services)

def _edit_form(saved: Event) -> ModalResponse | ResponseMessage:
    """The pre-filled form for a stored record, by its kind. A record that
    lacks what every record the bot writes carries can't be edited here."""
    if not event_helper.is_complete(saved):
        return ResponseMessage(content=bot_messages.NOT_MIGRATED)
    if saved.kind == event_model.SERIES:
        return event_helper.build_series_form(event_helper.edit_series_form_id(saved), saved)
    return event_helper.build_event_form(event_helper.edit_event_form_id(saved), saved.event_type, saved.region, saved)

def _saved_reply(saved: Event, notes: list) -> ResponseMessage:
    return ResponseMessage(
        content=event_helper.describe_saved(saved, notes),
        components=event_helper.edit_details_buttons(saved),
    )

def startgg_details(saved: Event) -> dict:
    """What the deferred worker needs to run the start.gg lookup on a record."""
    return {
        "owner_id": saved.owner_id,
        "event_id": saved.event_id,
        # The worker writes only to an event still of this kind and type:
        # dates for a standalone event, images only for a series.
        "kind": saved.kind,
        "event_type": saved.event_type,
        # An online record's `current_dates` has one entry per game.
        "games": saved.games,
        # The record's region: of a game's events, those tagged for it count
        # (docs/events-design.md, "Region tags").
        "region": saved.region,
        "event_url": saved.event_url,
        "slug": event_helper.startgg_slug(saved.event_url),
        # Set when the link is a short link: the worker finds the slug first.
        "short_name": event_helper.startgg_short_name(saved.event_url),
        # Images set by hand, which the lookup never touches.
        "hand_set": image_helper.hand_set_fields(saved),
    }

def _reply_after_save(event: DiscordEvent, aws_services: AWSServices, saved: Event, notes: list) -> ResponseMessage:
    """Reply now, or hand the start.gg lookup (a standalone event's dates and
    images, a series' images) to the deferred worker and reply "Saving…" for
    it to edit."""
    if not event_helper.has_startgg_link(saved.event_url):
        if saved.kind == event_model.STANDALONE and saved.event_type != event_model.ONLINE:
            notes = [bot_messages.NO_STARTGG_DATES, *notes]
        return _saved_reply(saved, notes)
    details = {
        **startgg_details(saved),
        "head": event_helper.saved_head(saved),
        "tail": event_helper.saved_tail(notes),
        "components": event_helper.edit_details_buttons(saved),
        # The dates it was saved with: kept if the lookup fails, and compared
        # with start.gg's to say whether they were replaced.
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
def add_series(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage | ModalResponse:
    """/series-add: checks the options, then opens the series form."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services.dynamodb_table)
    if isinstance(config, ResponseMessage):
        return config
    custom_id = event_helper.new_series_form_id(
        event_helper.check_region(event.get_command_input_value("region")),
        event_helper.check_game(event.get_command_input_value("game")),
        event_helper.check_name(event.get_command_input_value("name")),
    )
    return event_helper.build_series_form(custom_id)

def add_event(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage | ModalResponse:
    """/event-add: checks the options, then opens the form for that type."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services.dynamodb_table)
    if isinstance(config, ResponseMessage):
        return config
    event_type = event_helper.check_event_type(event.get_command_input_value("type"))
    region = event_helper.check_region(event.get_command_input_value("region"))
    custom_id = event_helper.new_event_form_id(
        event_type, region,
        event_helper.check_game(event.get_command_input_value("game")),
        event_helper.check_name(event.get_command_input_value("name")),
    )
    return event_helper.build_event_form(custom_id, event_type, region)

def _edit(event: DiscordEvent, aws_services: AWSServices, option: str, kind: str) -> ResponseMessage | ModalResponse:
    config = permissions_helper.verify_organizer_or_fail(event, aws_services.dynamodb_table)
    if isinstance(config, ResponseMessage):
        return config
    saved = get_picked_event_or_fail(config, event, option, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    if event_helper.is_complete(saved) and saved.kind != kind:
        return ResponseMessage(content=bot_messages.USE_SERIES_EDIT if saved.kind == event_model.SERIES
                               else bot_messages.USE_EVENT_EDIT)
    return _edit_form(saved)

def edit_series(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage | ModalResponse:
    """/series-edit: opens the series' form, filled in."""
    return _edit(event, aws_services, "series", event_model.SERIES)

def edit_event(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage | ModalResponse:
    """/event-edit: opens the event's form, filled in."""
    return _edit(event, aws_services, "event", event_model.STANDALONE)

def remove(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """/event-remove: asks first, with Remove and Cancel buttons. Any record
    can be removed, a series, an event, or one that can't be edited."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services.dynamodb_table)
    if isinstance(config, ResponseMessage):
        return config
    saved = get_picked_event_or_fail(config, event, "event", aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    return ResponseMessage(content=f"Remove {saved.name}?", components=event_helper.remove_buttons(saved))


##########################################
# Form submits                           #
##########################################
def _apply_form(target: Event, typed: dict) -> list:
    """Sets what the form's fields hold on `target`, whose kind and type are
    already set. Returns the notes for the reply."""
    fields, notes = event_helper.check_text_fields(typed, target.kind, target.event_type)
    target.description = fields[event_helper.DESCRIPTION]
    target.event_url = fields[event_helper.EVENT_URL]
    target.community_url = fields[event_helper.COMMUNITY_URL]
    if target.kind == event_model.SERIES:
        target.frequency = fields[event_helper.FREQUENCY]
    elif target.event_type == event_model.ONLINE:
        # The zone chosen is stored, so the edit form shows the dates as typed.
        target.timezone = event_helper.check_timezone(typed.get(event_helper.TIMEZONE))
        target.start_at, target.end_at, date_notes = event_helper.check_dates(
            typed, target.timezone, event_helper.has_startgg_link(target.event_url))
        notes = date_notes + notes
    return notes

def _add(event: DiscordEvent, aws_services: AWSServices, kind: str, event_type: str,
         region: str, game: str, name: str) -> ResponseMessage:
    """Saves a new record. Its organizer is the person adding it."""
    organizer_discord_id, organizer_name = event_helper.organizer_of(event.get_user_id(), event.get_display_name())
    now = _timestamp()
    new_event = Event(
        event_id=event_helper.new_event_id(), owner_id=_caller_owner_id(event), kind=kind, event_type=event_type,
        games=list(event_helper.GAME_CHOICES[game].games), region=region, name=name,
        organizer_discord_id=organizer_discord_id, organizer_name=organizer_name, created_at=now, updated_at=now,
    )
    notes = _apply_form(new_event, event.get_modal_values())
    db_helper.put_new_event(new_event, aws_services.dynamodb_table)
    print(f"[event] Added org={new_event.owner_id} event={new_event.event_id}")
    return _reply_after_save(event, aws_services, new_event, notes)

def submit_new_series(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The new series form. What the command decided rides in its id and is checked again."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services.dynamodb_table)
    if isinstance(config, ResponseMessage):
        return config
    region, game, name = event_helper.read_new_series(event.get_custom_id())
    return _add(event, aws_services, event_model.SERIES, event_model.ONLINE, region, game, name)

def submit_new_event(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The new event form. What the command decided rides in its id and is checked again."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services.dynamodb_table)
    if isinstance(config, ResponseMessage):
        return config
    event_type, region, game, name = event_helper.read_new_event(event.get_custom_id())
    return _add(event, aws_services, event_model.STANDALONE, event_type, region, game, name)

def _save_edit(config: BotConfig, event: DiscordEvent, aws_services: AWSServices, owner_id: str, event_id: str,
               kind: str, event_type: str) -> ResponseMessage:
    """Saves an edit form. The record must still be complete and still of
    the kind and type the form was opened for. The organizer's id never
    changes; their name is refreshed when the owner saves ("Fields")."""
    saved = get_modifiable_event_or_fail(config, event, owner_id, event_id, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    if not event_helper.is_complete(saved):
        return ResponseMessage(content=bot_messages.NOT_MIGRATED)
    if (saved.kind, saved.event_type) != (kind, event_type):
        return ResponseMessage(content=bot_messages.FORM_OUT_OF_DATE)
    previous_link = saved.event_url
    # What the read saw: the write is conditioned on these being unchanged.
    read_images = {field: getattr(saved, field) for field in image_helper.SLOT_FIELDS.values()}
    notes = _apply_form(saved, event.get_modal_values())
    if saved.event_url != previous_link:
        # What start.gg said about the old link is gone with it; images set by hand stay.
        if not image_helper.is_hand_set(saved.icon_url):
            saved.icon_url = None
        if not image_helper.is_hand_set(saved.banner_url):
            saved.banner_url = None
        saved.synced_at = None
        saved.current_dates = None
        # A major's or regional's dates are its old tournament's until the lookup.
        if saved.kind == event_model.STANDALONE and saved.event_type != event_model.ONLINE:
            saved.start_at = saved.end_at = None
    if saved.owner_id == _caller_owner_id(event):
        saved.organizer_discord_id, saved.organizer_name = event_helper.organizer_of(
            event.get_user_id(), event.get_display_name())
    saved.updated_at = _timestamp()

    outcome = db_helper.put_existing_event(saved, aws_services.dynamodb_table, read_images)
    if outcome == db_helper.GONE:
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND)
    if outcome == db_helper.CHANGED:
        # An image was set or removed since the read: saving would write the old one back.
        return ResponseMessage(content=bot_messages.FORM_OUT_OF_DATE)
    print(f"[event] Saved org={saved.owner_id} event={saved.event_id}")
    return _reply_after_save(event, aws_services, saved, notes)

def submit_series_edit(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The series edit form."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services.dynamodb_table)
    if isinstance(config, ResponseMessage):
        return config
    owner_id, event_id = event_helper.read_edit_series(event.get_custom_id())
    return _save_edit(config, event, aws_services, owner_id, event_id, event_model.SERIES, event_model.ONLINE)

def submit_event_edit(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The event edit form."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services.dynamodb_table)
    if isinstance(config, ResponseMessage):
        return config
    owner_id, event_id, event_type = event_helper.read_edit_event(event.get_custom_id())
    return _save_edit(config, event, aws_services, owner_id, event_id, event_model.STANDALONE, event_type)


##########################################
# Buttons                                #
##########################################
def open_edit_details(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage | ModalResponse:
    """The Edit details button: opens the pre-filled form for that record."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services.dynamodb_table)
    if isinstance(config, ResponseMessage):
        return config
    owner_id, event_id = event_helper.split_custom_id(event.get_custom_id(), 2)
    saved = get_modifiable_event_or_fail(config, event, owner_id, event_id, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    return _edit_form(saved)

def confirm_remove(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The Remove button: deletes the record and edits the question into the answer."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services.dynamodb_table)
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
    _clean_up_images(event, aws_services, removed)
    return ResponseMessage(content=f"Removed {removed.name}.").as_update()

def _clean_up_images(event: DiscordEvent, aws_services: AWSServices, removed: Event) -> None:
    """Hands the deletion of a removed record's stored images to the worker.
    Never fails the removal: a failure only logs, leaving orphan files."""
    keys = image_helper.stored_keys(removed)
    if not keys:
        return
    try:
        deferred_dispatch.dispatch(image_helper.IMAGE_CLEANUP_JOB, event, aws_services,
                                   {"owner_id": removed.owner_id, "event_id": removed.event_id, "keys": keys})
    except Exception as e:
        print(f"[event] image cleanup not queued event={removed.event_id} files={len(keys)}: {type(e).__name__}")

def cancel_remove(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The Cancel button: changes nothing and clears the buttons."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services.dynamodb_table)
    if isinstance(config, ResponseMessage):
        return config
    return ResponseMessage(content=bot_messages.REMOVE_CANCELLED).as_update()
