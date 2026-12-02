"""/set-icon, /set-banner, /remove-icon, /remove-banner and the Remove button
(docs/events-design.md, "Images").

The same three access layers as the event commands: the role, ownership (an
admin may act on any record), and a record that satisfies the invariant. Every
reply is private. Storing and deleting files is the deferred worker's: setting
an image downloads and checks the upload, which can exceed Discord's 3 seconds,
and the bot has no access to the images bucket.
"""
import commands.event.event_commands as event_commands
import commands.event.event_helper as event_helper
import commands.image.image_helper as image_helper
import utils.bot_messages as bot_messages
import utils.deferred_dispatch as deferred_dispatch
import utils.permissions_helper as permissions_helper
from aws_services import AWSServices
from commands.models.discord_event import DiscordEvent
from commands.models.response_message import ResponseMessage
from database.models.event import Event

EVENT_OPTION = "event"
IMAGE_OPTION = "image"


def _picked_record(event: DiscordEvent, aws_services: AWSServices) -> Event | ResponseMessage:
    """The picked record, after the role and ownership checks; one without the
    invariant can't be changed here."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services.dynamodb_table)
    if isinstance(config, ResponseMessage):
        return config
    saved = event_commands.get_picked_event_or_fail(config, event, EVENT_OPTION, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    if not event_helper.is_complete(saved):
        return ResponseMessage(content=bot_messages.NOT_MIGRATED)
    return saved


def _set(event: DiscordEvent, aws_services: AWSServices, slot: str) -> ResponseMessage:
    """Checks the upload as Discord describes it, then hands it to the worker,
    which replaces the image with it (always) and edits "Saving…" into the result."""
    saved = _picked_record(event, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    if not image_helper.images_host():
        return ResponseMessage(content=bot_messages.IMAGES_NOT_SET_UP)
    attachment = event.get_resolved_attachment(IMAGE_OPTION)
    if attachment is None or not attachment.get("url"):
        return ResponseMessage(content=bot_messages.ATTACHMENT_MISSING)
    if not image_helper.is_discord_cdn(attachment["url"]):
        return ResponseMessage(content=bot_messages.ATTACHMENT_NOT_DISCORD)
    size = attachment.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or size > image_helper.MAX_BYTES[slot]:
        return ResponseMessage(content=bot_messages.IMAGE_TOO_LARGE.format(limit=image_helper.SIZE_LABELS[slot]))
    details = {"owner_id": saved.owner_id, "event_id": saved.event_id, "slot": slot, "name": saved.name,
               "url": attachment["url"]}
    try:
        deferred_dispatch.dispatch(image_helper.IMAGE_SET_JOB, event, aws_services, details)
    except Exception as e:
        print(f"[image] dispatch failed event={saved.event_id}: {type(e).__name__}")
        return ResponseMessage(content=bot_messages.IMAGE_DISPATCH_FAILED)
    print(f"[image] set queued org={saved.owner_id} event={saved.event_id} slot={slot}")
    return ResponseMessage(content=bot_messages.IMAGE_SAVING)

def set_icon(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """/set-icon: replaces the icon with the upload."""
    return _set(event, aws_services, "icon")

def set_banner(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """/set-banner: replaces the banner with the upload."""
    return _set(event, aws_services, "banner")


def _hand_set_or_refusal(saved: Event, slot: str) -> str | ResponseMessage:
    """The hand-set image in `slot`; a reply when there is none, or it is start.gg's."""
    current = getattr(saved, image_helper.SLOT_FIELDS[slot])
    if not current:
        return ResponseMessage(content=bot_messages.IMAGE_NONE.format(name=saved.name, slot=slot))
    if not image_helper.is_hand_set(current):
        return ResponseMessage(content=bot_messages.IMAGE_FROM_STARTGG.format(name=saved.name, slot=slot))
    return current

def _remove(event: DiscordEvent, aws_services: AWSServices, slot: str) -> ResponseMessage:
    """Asks first, with Remove and Cancel; only an image set by hand can be removed."""
    saved = _picked_record(event, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved
    current = _hand_set_or_refusal(saved, slot)
    if isinstance(current, ResponseMessage):
        return current
    return ResponseMessage(content=bot_messages.REMOVE_IMAGE_QUESTION.format(slot=slot, name=saved.name),
                           components=image_helper.remove_image_buttons(slot, saved))

def remove_icon(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """/remove-icon."""
    return _remove(event, aws_services, "icon")

def remove_banner(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """/remove-banner."""
    return _remove(event, aws_services, "banner")


def confirm_image_remove(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """The Remove button: every check again, then the worker removes the
    attribute and the file and, on a start.gg record, runs the lookup."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services.dynamodb_table)
    if isinstance(config, ResponseMessage):
        return config
    slot, owner_id, event_id = event_helper.split_custom_id(event.get_custom_id(), 3)
    if slot not in image_helper.SLOT_FIELDS:
        return ResponseMessage(content=bot_messages.STALE_INTERACTION).as_update()
    saved = event_commands.get_modifiable_event_or_fail(config, event, owner_id, event_id, aws_services)
    if isinstance(saved, ResponseMessage):
        return saved.as_update()
    if not event_helper.is_complete(saved):
        return ResponseMessage(content=bot_messages.NOT_MIGRATED).as_update()
    current = _hand_set_or_refusal(saved, slot)
    if isinstance(current, ResponseMessage):
        return current.as_update()
    hand_set = [field for field in image_helper.hand_set_fields(saved) if field != image_helper.SLOT_FIELDS[slot]]
    details = {**event_commands.startgg_details(saved), "hand_set": hand_set, "slot": slot, "name": saved.name,
               "url": current}
    try:
        deferred_dispatch.dispatch(image_helper.IMAGE_REMOVE_JOB, event, aws_services, details)
    except Exception as e:
        print(f"[image] dispatch failed event={saved.event_id}: {type(e).__name__}")
        return ResponseMessage(content=bot_messages.REMOVE_IMAGE_DISPATCH_FAILED).as_update()
    print(f"[image] remove queued org={saved.owner_id} event={saved.event_id} slot={slot}")
    return ResponseMessage(content=bot_messages.REMOVING_IMAGE).as_update()
