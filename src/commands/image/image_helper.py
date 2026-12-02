"""Rules for event images (docs/events-design.md, "Images").

An event's `icon_url` and `banner_url` come from start.gg (on images.start.gg)
or were set by hand (on Teatime's own image host, IMAGES_HOST, under
/events/<event_id>/). Which one is told by the host alone; there is no other
field. The deferred worker stores and deletes the files; the bot only checks
and dispatches.
"""
import re
from typing import List, Optional
from urllib.parse import urlsplit

import commands.event.event_helper as event_helper
import constants
from database.models.event import Event

# MIRROR: jobs/deferred_worker/event_images.py SLOT_FIELDS, MAX_BYTES, SIZE_LABELS,
# DISCORD_CDN_HOSTS, IMAGE_KEY_PREFIX — keep in sync.
SLOT_FIELDS = {"icon": Event.Keys.ICON_URL, "banner": Event.Keys.BANNER_URL}
MAX_BYTES = {"icon": 2_000_000, "banner": 5_000_000}
SIZE_LABELS = {"icon": "2 MB", "banner": "5 MB"}
DISCORD_CDN_HOSTS = ("cdn.discordapp.com", "media.discordapp.net")
IMAGE_KEY_PREFIX = "events/"
# What Discord's file picker offers for the `image` option.
FILE_TYPES = [".png", ".jpg", ".jpeg", ".webp"]

STARTGG_IMAGE_HOST = "images.start.gg"
IMAGE_URL_MAX = 2000
# MIRROR: jobs/deferred_worker/worker_startgg_api.py _IMAGE_URL_CHARS — keep in sync.
# Printable ASCII with no space or backslash: nothing a reader could parse two ways.
_IMAGE_URL_CHARS = re.compile(r"[!-\[\]-~]+")
# MIRROR: jobs/deferred_worker/event_images.py STORED_NAME — keep in sync.
# The one form a stored image's key takes after events/<event_id>/.
STORED_NAME = r"(icon|banner)-[0-9a-f]{16}\.(png|jpg|webp)"

# The deferred worker's job names.
# MIRROR: jobs/deferred_worker/handler.py _COMMAND_HANDLERS keys — keep in sync.
IMAGE_SET_JOB = "image-set"
IMAGE_REMOVE_JOB = "image-remove"
IMAGE_CLEANUP_JOB = "image-cleanup"

# The Remove button of /remove-icon and /remove-banner: image-remove|<slot>|<owner_id>|<event_id>.
REMOVE_IMAGE_BUTTON = "image-remove"


def images_host() -> Optional[str]:
    return constants.IMAGES_HOST or None


def _parts(url) -> Optional[tuple]:
    if not isinstance(url, str) or len(url) > IMAGE_URL_MAX or any(c.isspace() for c in url) or "\\" in url:
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    return parts


def is_hand_set(url) -> bool:
    """MIRROR: jobs/deferred_worker/startgg_lookup.py is_hand_set — keep in sync.
    Whether an image URL is on Teatime's own image host."""
    host = images_host()
    return bool(host) and isinstance(url, str) and url.startswith(f"https://{host}/")


def is_startgg_image_url(url) -> bool:
    """MIRROR: jobs/deferred_worker/worker_startgg_api.py _image_url — keep in sync.
    https on images.start.gg exactly (the whole netloc, so no login or port), at
    most 2000 printable ASCII characters with no space or backslash. A query
    (start.gg's ?ehk=...) is allowed, as start.gg gives it."""
    if not isinstance(url, str) or len(url) > IMAGE_URL_MAX or not _IMAGE_URL_CHARS.fullmatch(url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and parts.netloc.lower() == STARTGG_IMAGE_HOST


def is_own_image_url(url, event_id: str) -> bool:
    """Exactly https://<images host>/events/<event_id>/<icon|banner>-<16 hex>.<png|jpg|webp>:
    the stored object's path and nothing else (no query, fragment, dot
    segments, empty segments or percent-encoding)."""
    host = images_host()
    if not host or not isinstance(url, str) or not isinstance(event_id, str):
        return False
    pattern = rf"https://{re.escape(host)}/{IMAGE_KEY_PREFIX}{re.escape(event_id)}/{STORED_NAME}"
    return re.fullmatch(pattern, url) is not None


def check_image_url(url, event_id: str) -> bool:
    """The image rule: start.gg's (is_startgg_image_url), or one stored by
    Teatime for this record (is_own_image_url)."""
    return is_startgg_image_url(url) or is_own_image_url(url, event_id)


def stored_key(url, event_id: str) -> Optional[str]:
    """The bucket key of a hand-set image of this event; None for any other URL."""
    if not is_own_image_url(url, event_id):
        return None
    return urlsplit(url).path.removeprefix("/")


def hand_set_fields(event: Event) -> List[str]:
    """The image attributes of a record that were set by hand."""
    return [field for field in SLOT_FIELDS.values() if is_hand_set(getattr(event, field))]


def stored_keys(event: Event) -> List[str]:
    """The bucket keys of a record's hand-set images."""
    keys = [stored_key(getattr(event, field), event.event_id) for field in SLOT_FIELDS.values()]
    return [key for key in keys if key]


def is_discord_cdn(url) -> bool:
    """https on one of Discord's CDN hosts exactly, with no login or port."""
    parts = _parts(url)
    return parts is not None and parts.scheme == "https" and parts.netloc.lower() in DISCORD_CDN_HOSTS


def remove_image_buttons(slot: str, event: Event) -> List[dict]:
    """Remove (danger) and Cancel. Cancel is /event-remove's: it changes nothing."""
    ref = event_helper.build_event_ref(event.owner_id, event.event_id)
    return [{"type": 1, "components": [
        {"type": 2, "style": 4, "label": "Remove", "custom_id": event_helper.build_custom_id(REMOVE_IMAGE_BUTTON, slot, ref)},
        {"type": 2, "style": 2, "label": "Cancel", "custom_id": event_helper.CANCEL_BUTTON},
    ]}]
