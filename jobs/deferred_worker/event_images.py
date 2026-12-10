"""Hand-set images (docs/events-design.md, "Images"): the jobs behind /set-icon,
/set-banner, the Remove button of /remove-icon and /remove-banner, and the
cleanup after an event is removed.

An image set by hand is stored in the images bucket under
`events/<event_id>/<icon|banner>-<random>.<ext>` and served from Teatime's image
host (IMAGES_HOST, the CloudFront distribution). Its URL on that host is what
marks it as hand-set; the start.gg lookup never touches it.

image-set: download the upload from Discord's CDN (capped while streaming),
read its real format and size, turn it upright, re-save it in the same format
with no embedded metadata (EXIF, XMP, IPTC, text chunks, comments; an animation
keeps its first frame), store that copy under a new name, point the record at
it (only if the record still exists), then delete the image it replaced. Any
failure leaves the record as it was; a stored file the record never pointed at
is deleted again.

image-remove: remove the attribute (only if it still holds the image the
organizer was asked about), delete the file, and on a record with a start.gg
link run the lookup so start.gg's image comes back.

image-cleanup: delete the files of a removed event. Never answers; a failure
only logs (the file is left as an orphan).
"""
import io
import logging
import re
import secrets
import warnings
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlsplit

import requests
from botocore.exceptions import BotoCoreError, ClientError
from PIL import Image, ImageOps, UnidentifiedImageError

import startgg_lookup
import worker_constants as constants
import worker_messages

logger = logging.getLogger()

# MIRROR: src/commands/image/image_helper.py SLOT_FIELDS, MAX_BYTES, SIZE_LABELS,
# DISCORD_CDN_HOSTS, IMAGE_KEY_PREFIX — keep in sync.
SLOT_FIELDS = {"icon": "icon_url", "banner": "banner_url"}
MAX_BYTES = {"icon": 2_000_000, "banner": 5_000_000}
SIZE_LABELS = {"icon": "2 MB", "banner": "5 MB"}
# Where Discord serves an attachment's `url` (and its media proxy).
DISCORD_CDN_HOSTS = ("cdn.discordapp.com", "media.discordapp.net")
IMAGE_KEY_PREFIX = "events/"
# MIRROR: src/commands/image/image_helper.py STORED_NAME — keep in sync.
STORED_NAME = r"(icon|banner)-[0-9a-f]{16}\.(png|jpg|webp)"

# The formats accepted, by Pillow's name: (file extension, Content-Type). A
# multi-picture JPEG (MPO, as some phones save) is a JPEG and is stored as one.
FORMATS = {"PNG": ("png", "image/png"), "JPEG": ("jpg", "image/jpeg"), "MPO": ("jpg", "image/jpeg"),
           "WEBP": ("webp", "image/webp")}
OPEN_FORMATS = ("PNG", "JPEG", "WEBP")  # Pillow opens an MPO through its JPEG plugin
# Every image is re-saved in its own format: never the uploaded bytes.
SAVE_FORMATS = {"PNG": "PNG", "JPEG": "JPEG", "MPO": "JPEG", "WEBP": "WEBP"}
# The modes each format is written in as they are; any other is converted.
WRITABLE_MODES = {"PNG": ("1", "L", "LA", "RGB", "RGBA", "I", "I;16"), "JPEG": ("L", "RGB", "CMYK"),
                  "WEBP": ("RGB", "RGBA")}
# Default (changeable): high enough to keep event art clean. JPEG also keeps
# full colour resolution (4:4:4). A lossless WebP stays lossless; PNG is lossless.
JPEG_QUALITY = 92
WEBP_QUALITY = 90
# The largest side, in pixels. Pillow refuses to open anything with more pixels
# than a square of this side (a decompression bomb) before decoding it.
MAX_SIDE = 4096
Image.MAX_IMAGE_PIXELS = MAX_SIDE * MAX_SIDE
CACHE_CONTROL = "public, max-age=31536000, immutable"
DOWNLOAD_TIMEOUT = (5, 20)  # (connect, read) seconds
_CHUNK = 64 * 1024


class ImageRejected(Exception):
    """The upload can't be used; the message is the reply."""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_discord_cdn(url) -> bool:
    """https on one of Discord's CDN hosts exactly, with no login or port."""
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and parts.netloc.lower() in DISCORD_CDN_HOSTS


def download(url: str, max_bytes: int, limit_label: str) -> bytes:
    """The file at `url`, at most `max_bytes`, counted as it streams in (the
    size Discord declared is not trusted). No redirects are followed."""
    if not is_discord_cdn(url):
        raise ImageRejected(worker_messages.ATTACHMENT_NOT_DISCORD)
    too_large = ImageRejected(worker_messages.IMAGE_TOO_LARGE.format(limit=limit_label))
    try:
        with requests.get(url, stream=True, timeout=DOWNLOAD_TIMEOUT, allow_redirects=False) as response:
            if response.status_code != 200:
                logger.info(f"[event_images] download status={response.status_code}")
                raise ImageRejected(worker_messages.DOWNLOAD_FAILED)
            declared = response.headers.get("Content-Length", "")
            if declared.isdigit() and int(declared) > max_bytes:
                raise too_large
            data = bytearray()
            for chunk in response.iter_content(_CHUNK):
                data += chunk
                if len(data) > max_bytes:
                    raise too_large
    except requests.RequestException as e:
        logger.info(f"[event_images] download failed: {type(e).__name__}")
        raise ImageRejected(worker_messages.DOWNLOAD_FAILED)
    return bytes(data)


def _is_lossless_webp(data: bytes) -> bool:
    """Whether a WebP's (first) image is lossless: its first image chunk is
    VP8L (lossless), not "VP8 " (lossy). Chunk headers come before any image
    data, so the first of the two found is the image's own."""
    lossless, lossy = data.find(b"VP8L", 12), data.find(b"VP8 ", 12)
    return lossless != -1 and (lossy == -1 or lossless < lossy)


def _writable(image: Image.Image, kind: str, transparent: bool) -> Image.Image:
    """The image in a mode its format can be written in; transparency kept."""
    if image.mode in WRITABLE_MODES[kind]:
        return image
    if kind == "JPEG":
        return image.convert("RGB")
    alpha = transparent or "A" in image.getbands()
    return image.convert("RGBA" if alpha else "RGB")


def _reencode(image: Image.Image, kind: str, lossless_webp: bool) -> bytes:
    """A fresh file of the same format holding only the pixels, transparency
    and the ICC colour profile: no EXIF, XMP, IPTC, text chunks or comments.
    The image's `info` is emptied first, since Pillow falls back to it for
    some of these on save."""
    icc_profile = image.info.get("icc_profile")
    transparent = "transparency" in image.info
    clean = _writable(image, kind, transparent).copy()
    clean.info = {}
    options = {"icc_profile": icc_profile} if icc_profile else {}
    if kind == "PNG":
        options.update(optimize=True)
    elif kind == "JPEG":
        options.update(quality=JPEG_QUALITY, subsampling=0)
    elif lossless_webp:
        options.update(lossless=True)
    else:
        options.update(quality=WEBP_QUALITY, method=6)
    out = io.BytesIO()
    clean.save(out, SAVE_FORMATS[kind], **options)
    return out.getvalue()


def inspect(data: bytes, slot: str) -> tuple:
    """(stored bytes, extension, Content-Type, width, height) of an upload:
    PNG, JPEG or WebP only, at most MAX_SIDE on each side, fully decodable,
    turned upright by its EXIF orientation, square for an icon (as stored),
    then re-saved in the same format with no embedded metadata (an animation
    keeps its first frame). The uploaded bytes are never what is stored.
    Raises ImageRejected."""
    too_many = ImageRejected(worker_messages.IMAGE_TOO_MANY_PIXELS.format(side=MAX_SIDE))
    with warnings.catch_warnings():
        # Pillow warns past MAX_IMAGE_PIXELS and refuses past twice that: both refuse here.
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            with Image.open(io.BytesIO(data), formats=list(OPEN_FORMATS)) as probe:
                kind, (width, height) = probe.format, probe.size
                if width > MAX_SIDE or height > MAX_SIDE:
                    raise too_many
                probe.verify()
            # verify() leaves the image unusable; decoding it fully catches a cut-short file.
            with Image.open(io.BytesIO(data), formats=list(OPEN_FORMATS)) as image:
                image.load()  # the first frame of an animation
                upright = ImageOps.exif_transpose(image)
        except (Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise too_many
        except UnidentifiedImageError:
            raise ImageRejected(worker_messages.IMAGE_FORMAT)
        except (OSError, SyntaxError, ValueError, EOFError):
            raise ImageRejected(worker_messages.IMAGE_DAMAGED)
    if kind not in FORMATS:
        raise ImageRejected(worker_messages.IMAGE_FORMAT)
    width, height = upright.size
    if slot == "icon" and width != height:
        raise ImageRejected(worker_messages.IMAGE_NOT_SQUARE.format(width=width, height=height))
    try:
        stored = _reencode(upright, SAVE_FORMATS[kind], kind == "WEBP" and _is_lossless_webp(data))
    except Exception as e:
        logger.warning(f"[event_images] re-save failed format={kind} mode={upright.mode}: {type(e).__name__}")
        raise ImageRejected(worker_messages.IMAGE_RESAVE_FAILED)
    extension, content_type = FORMATS[kind]
    return stored, extension, content_type, width, height


def new_key(event_id: str, slot: str, extension: str) -> str:
    """A name never used before: events/<event_id>/<slot>-<random>.<ext>."""
    return f"{IMAGE_KEY_PREFIX}{event_id}/{slot}-{secrets.token_hex(8)}.{extension}"


def image_url(key: str) -> str:
    return f"https://{constants.IMAGES_HOST}/{key}"


def is_stored_key(key, event_id: str) -> bool:
    """Exactly events/<event_id>/<icon|banner>-<16 hex>.<png|jpg|webp>."""
    return isinstance(key, str) and re.fullmatch(
        rf"{IMAGE_KEY_PREFIX}{re.escape(event_id)}/{STORED_NAME}", key) is not None


def stored_key(url, event_id: str) -> Optional[str]:
    """The bucket key of a hand-set image of this event, or None for any other URL."""
    if not startgg_lookup.is_hand_set(url):
        return None
    key = url.removeprefix(f"https://{constants.IMAGES_HOST}/")
    return key if is_stored_key(key, event_id) else None


def delete_file(s3_client, key: str) -> bool:
    """Deletes one stored file. Never raises: a failure is logged and the file
    is left as an orphan."""
    try:
        s3_client.delete_object(Bucket=constants.IMAGES_BUCKET, Key=key)
    except (ClientError, BotoCoreError) as e:
        logger.warning(f"[event_images] orphan left key={key}: {type(e).__name__}")
        return False
    logger.info(f"[event_images] deleted key={key}")
    return True


def _key(details: dict) -> dict:
    return {"PK": startgg_lookup.PK_ORG_PREFIX + details["owner_id"],
            "SK": startgg_lookup.SK_EVENT_PREFIX + details["event_id"]}


def _is_conditional_failure(error: ClientError) -> bool:
    return error.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


def handle_image_set(details: dict, aws_services) -> dict:
    """/set-icon, /set-banner: store the upload and point the record at it."""
    slot, event_id, name = details["slot"], details["event_id"], details["name"]
    if not constants.IMAGES_HOST or not constants.IMAGES_BUCKET:
        return {"content": worker_messages.IMAGES_NOT_SET_UP}
    try:
        data = download(details["url"], MAX_BYTES[slot], SIZE_LABELS[slot])
        stored, extension, content_type, width, height = inspect(data, slot)
    except ImageRejected as e:
        logger.info(f"[event_images] rejected event={event_id} slot={slot}: {e}")
        return {"content": str(e)}

    s3_client, key = aws_services.s3_client, new_key(event_id, slot, extension)
    try:
        s3_client.put_object(Bucket=constants.IMAGES_BUCKET, Key=key, Body=stored,
                             ContentType=content_type, CacheControl=CACHE_CONTROL)
    except (ClientError, BotoCoreError) as e:
        logger.warning(f"[event_images] store failed event={event_id}: {type(e).__name__}")
        return {"content": worker_messages.IMAGE_STORE_FAILED}

    url = image_url(key)
    try:
        response = aws_services.dynamodb_table.update_item(
            Key=_key(details),
            UpdateExpression="SET #image = :image, #updated = :updated",
            ConditionExpression="attribute_exists(#pk)",
            ExpressionAttributeNames={"#image": SLOT_FIELDS[slot], "#updated": "updated_at", "#pk": "PK"},
            ExpressionAttributeValues={":image": url, ":updated": _now()},
            ReturnValues="UPDATED_OLD",
        )
    except ClientError as e:
        delete_file(s3_client, key)
        if not _is_conditional_failure(e):
            raise
        logger.info(f"[event_images] event gone event={event_id}")
        return {"content": worker_messages.IMAGE_EVENT_GONE}
    previous = stored_key(response.get("Attributes", {}).get(SLOT_FIELDS[slot]), event_id)
    if previous and previous != key:
        delete_file(s3_client, previous)
    logger.info(f"[event_images] saved event={event_id} slot={slot} {width}x{height}")
    return {"content": worker_messages.IMAGE_SAVED.format(slot=slot, name=name, url=url)}


def handle_image_remove(details: dict, aws_services) -> dict:
    """The Remove button of /remove-icon, /remove-banner."""
    slot, event_id, name, url = details["slot"], details["event_id"], details["name"], details["url"]
    try:
        aws_services.dynamodb_table.update_item(
            Key=_key(details),
            UpdateExpression="SET #updated = :updated REMOVE #image",
            ConditionExpression="attribute_exists(#pk) AND #image = :image",
            ExpressionAttributeNames={"#image": SLOT_FIELDS[slot], "#updated": "updated_at", "#pk": "PK"},
            ExpressionAttributeValues={":image": url, ":updated": _now()},
        )
    except ClientError as e:
        if not _is_conditional_failure(e):
            raise
        logger.info(f"[event_images] changed before removal event={event_id} slot={slot}")
        return {"content": worker_messages.IMAGE_REMOVE_CHANGED.format(slot=slot)}
    key = stored_key(url, event_id)
    if key:
        delete_file(aws_services.s3_client, key)
    logger.info(f"[event_images] removed event={event_id} slot={slot}")

    if not (details.get("slug") or details.get("short_name")):
        return {"content": worker_messages.IMAGE_REMOVED.format(slot=slot, name=name)}
    # A start.gg record: the lookup puts start.gg's image back, when there is one.
    result = startgg_lookup.refresh_event(
        aws_services.dynamodb_table, details["owner_id"], event_id, details["kind"], details.get("event_type"),
        details.get("games"), details.get("region"), details["event_url"], details.get("slug"),
        details.get("short_name"),
        details.get("hand_set") or ())
    if result.status == startgg_lookup.FAILED:
        return {"content": worker_messages.IMAGE_REMOVED_STARTGG_FAILED.format(
            slot=slot, name=name, reason=result.reason)}
    if result.status == startgg_lookup.UPDATED and result.values.get(SLOT_FIELDS[slot]):
        return {"content": worker_messages.IMAGE_REMOVED_STARTGG_BACK.format(slot=slot, name=name)}
    if result.status == startgg_lookup.UPDATED:
        return {"content": worker_messages.IMAGE_REMOVED_STARTGG_NONE.format(slot=slot, name=name)}
    return {"content": worker_messages.IMAGE_REMOVED.format(slot=slot, name=name)}


def handle_image_cleanup(details: dict, aws_services) -> None:
    """After an event is removed: delete its stored files. No reply (None)."""
    event_id = details["event_id"]
    for key in details.get("keys") or []:
        if is_stored_key(key, event_id):
            delete_file(aws_services.s3_client, key)
        else:
            logger.warning(f"[event_images] cleanup skipped a key outside event={event_id}")
    return None
