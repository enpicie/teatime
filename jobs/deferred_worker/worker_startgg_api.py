"""Finds the tournament a start.gg link leads to and reads its dates and
images from start.gg's GraphQL API. Every start.gg link, of any event type,
goes through find_tournament.

The token comes from Secrets Manager by name (STARTGG_SECRET_NAME), as Adomi
reads it (adomi-san-bot src/commands/event/startgg/startgg_api.py).
"""
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import NamedTuple, Optional
from urllib.parse import urljoin, urlsplit

import boto3
import requests
from botocore.exceptions import BotoCoreError, ClientError

import worker_constants as constants
import worker_messages

logger = logging.getLogger()

STARTGG_API_URL = "https://api.start.gg/gql/alpha"

# A short link (www.start.gg/<name>) is looked up in two ways, in order
# (docs/events-design.md, "Resolving a short link"): tournament(slug:) with the short name,
# whose answer counts only when its shortSlug is that name (ignoring case: the
# API does), since the API may match a different tournament's full slug; then
# start.gg's website redirect to /tournament/<slug>/details, read without
# following it. The API doesn't answer every short slug (house-party, observed
# 2026-12-02), so the redirect stays needed.
STARTGG_SITE_URL = "https://www.start.gg/{short_name}"
STARTGG_SITE_HOSTS = ("start.gg", "www.start.gg")
REDIRECT_STATUSES = (301, 302, 303, 307, 308)
# MIRROR: src/commands/event/event_helper.py STARTGG_TOURNAMENT_URL — keep in sync.
STARTGG_TOURNAMENT_URL = "https://www.start.gg/tournament/{slug}"
# MIRROR: src/commands/event/event_helper.py _STARTGG_SLUG_PATTERN — keep in sync.
_STARTGG_SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")
# MIRROR: src/commands/event/event_helper.py _STARTGG_SHORT_NAME_PATTERN — keep in sync.
_STARTGG_SHORT_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,99}$")

# Tournament.images(type: String): [Image], Image { url: String, type: String }
# (https://developer.start.gg/reference/tournament.doc.html, image.doc.html).
# start.gg's videogame id for each of Teatime's game codes (docs/events-design.md,
# "Games and the pick"). These are start.gg's ids: another platform would need its own map.
# The names start.gg gives them: 22407 "Melty Blood Actress Again Current Code",
# 36865 "Melty Blood: Type Lumina" (read 2026-12-02).
# MIRROR: src/database/models/event.py GAMES — keep in sync (every code has an id).
STARTGG_VIDEOGAME_IDS = {"aacc": 22407, "lumina": 36865}

# The tournament's events are asked for only for these games, at most this
# many in one answer (Tournament.events(limit:, filter:)). A tournament with
# more is read from the events it gave, and the log says so.
EVENT_LIMIT = 50

TOURNAMENT_QUERY = """
    query TournamentDatesAndImages($slug: String, $videogameIds: [ID], $eventLimit: Int) {
        tournament(slug: $slug) {
            slug
            shortSlug
            startAt
            endAt
            images {
                url
                type
            }
            events(limit: $eventLimit, filter: {videogameId: $videogameIds}) {
                name
                startAt
                videogame {
                    id
                }
            }
        }
    }
"""

# start.gg's image type for each of our image fields: the square icon and the wide banner.
ICON_IMAGE_TYPE = "profile"
BANNER_IMAGE_TYPE = "banner"
# The only host an image link may be on, exactly (not its subdomains), https only.
IMAGE_HOST = "images.start.gg"
MAX_IMAGE_URL_LENGTH = 2000
# Printable ASCII with no space or backslash: nothing a reader could parse two ways.
# MIRROR: src/commands/image/image_helper.py _IMAGE_URL_CHARS — keep in sync.
_IMAGE_URL_CHARS = re.compile(r"[!-\[\]-~]+")


class GameEvent(NamedTuple):
    """One of a tournament's events for Teatime's games. `start` is None when
    start.gg gives none (an event has no end on start.gg); `name` is None when
    it gives no name, and then carries no region tag."""
    videogame_id: int
    start: Optional[str]
    name: Optional[str]


@dataclass
class Tournament:
    """What the lookup gives an event. Times are UTC ISO 8601, both None when
    start.gg has no usable start; an image the tournament lacks, or whose link
    isn't allowed, is None."""
    slug: str
    short_slug: Optional[str] = None
    # A GameEvent for each of its events for Teatime's games.
    events: tuple = ()
    start_at: Optional[str] = None
    end_at: Optional[str] = None
    icon_url: Optional[str] = None
    banner_url: Optional[str] = None


class StartggLookupError(Exception):
    """No tournament could be read. The message says why, for the user."""


_startgg_api_token: str | None = None
_secretsmanager_client = None


def _get_secretsmanager_client():
    """Returns the shared Secrets Manager client, creating it on first use."""
    global _secretsmanager_client
    if _secretsmanager_client is None:
        _secretsmanager_client = boto3.client("secretsmanager", region_name=constants.AWS_REGION)
    return _secretsmanager_client


def _get_startgg_api_token() -> str:
    global _startgg_api_token
    if _startgg_api_token is None:
        try:
            response = _get_secretsmanager_client().get_secret_value(SecretId=constants.STARTGG_SECRET_NAME)
        except (ClientError, BotoCoreError) as e:
            logger.error(f"[startgg] could not read the token secret: {type(e).__name__}")
            raise StartggLookupError(worker_messages.STARTGG_NOT_SET_UP) from e
        _startgg_api_token = response["SecretString"]
    return _startgg_api_token


def _to_utc(unix_ts: object) -> str | None:
    """A start.gg time (Unix seconds) as UTC ISO 8601, 2027-02-14T15:00:00Z, or
    None when it isn't one."""
    if not isinstance(unix_ts, int) or isinstance(unix_ts, bool):
        return None
    try:
        return datetime.fromtimestamp(unix_ts, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    except (OverflowError, OSError, ValueError):
        return None


# MIRROR: src/commands/image/image_helper.py is_startgg_image_url — keep in sync.
def _image_url(value: object) -> str | None:
    """The link when it is https on IMAGE_HOST exactly, at most
    MAX_IMAGE_URL_LENGTH characters, with no login or port; otherwise None."""
    if not isinstance(value, str) or len(value) > MAX_IMAGE_URL_LENGTH or not _IMAGE_URL_CHARS.fullmatch(value):
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    # The whole netloc, so a login (user@) or a port (:443) fails too.
    return value if parts.scheme == "https" and parts.netloc.lower() == IMAGE_HOST else None


def _image_urls(images: object) -> dict[str, str | None]:
    """{image type: link} for the first image of each type; a link that isn't
    allowed counts as missing. Anything that isn't a list of images is none."""
    first = {}
    for image in images if isinstance(images, list) else []:
        if isinstance(image, dict) and isinstance(image.get("type"), str):
            first.setdefault(image["type"], image.get("url"))
    return {image_type: _image_url(url) for image_type, url in first.items()}


def _resolve_short_name(short_name: object) -> str:
    """The tournament slug a start.gg short link leads to, read from the
    website's redirect. Raises StartggLookupError with the reason."""
    if not isinstance(short_name, str) or not _STARTGG_SHORT_NAME_PATTERN.match(short_name):
        raise StartggLookupError(worker_messages.STARTGG_NOT_A_TOURNAMENT)
    url = STARTGG_SITE_URL.format(short_name=short_name)
    logger.info(f"[startgg] GET short link {url!r}")
    try:
        response = requests.get(url, allow_redirects=False, timeout=10, headers={"User-Agent": "teatime-bot"})
    except requests.RequestException as e:
        logger.error(f"[startgg] short link request failed {url!r}: {type(e).__name__}")
        raise StartggLookupError(worker_messages.STARTGG_UNAVAILABLE) from e
    if response.status_code not in REDIRECT_STATUSES:
        logger.info(f"[startgg] short link {url!r} answered {response.status_code}, no redirect")
        raise StartggLookupError(worker_messages.STARTGG_NOT_A_TOURNAMENT)
    try:
        target = urlsplit(urljoin(url, response.headers.get("Location") or ""))
    except ValueError:
        target = None
    segments = [s for s in target.path.split("/") if s] if target else []
    if (not target or target.scheme != "https" or (target.hostname or "").lower() not in STARTGG_SITE_HOSTS
            or len(segments) < 2 or segments[0] != "tournament" or not _STARTGG_SLUG_PATTERN.match(segments[1])):
        logger.info(f"[startgg] short link {url!r} leads elsewhere: {response.headers.get('Location')!r}")
        raise StartggLookupError(worker_messages.STARTGG_NOT_A_TOURNAMENT)
    return segments[1]


def find_tournament(slug: Optional[str], short_name: Optional[str]) -> Tournament:
    """The tournament a start.gg link leads to: by its slug; or, for a short
    link, by the short name through the API, else by the slug start.gg's
    website redirect gives. Raises StartggLookupError with the reason."""
    if slug:
        return _get_tournament(slug)
    if not isinstance(short_name, str) or not _STARTGG_SHORT_NAME_PATTERN.match(short_name):
        raise StartggLookupError(worker_messages.STARTGG_NOT_A_TOURNAMENT)
    try:
        tournament = _get_tournament(short_name)
        if (tournament.short_slug or "").lower() == short_name.lower():
            logger.info(f"[startgg] short link {short_name!r} answered by the API")
            return tournament
        logger.info(f"[startgg] short link {short_name!r}: the API's tournament has another short slug")
    except StartggLookupError as e:
        if str(e) != worker_messages.STARTGG_NOT_FOUND:
            raise
    tournament = _get_tournament(_resolve_short_name(short_name))
    logger.info(f"[startgg] short link {short_name!r} answered by the website redirect")
    return tournament


def _get_tournament(slug: str) -> Tournament:
    """The tournament's dates and images. start_at and end_at come straight
    from start.gg's startAt and endAt; with no usable endAt, or one before the
    start, end_at is start_at. Neither missing dates nor images fail the lookup:
    the caller decides what it needs."""
    headers = {"Authorization": f"Bearer {_get_startgg_api_token()}"}
    logger.info(f"[startgg] POST tournament slug={slug!r}")
    try:
        response = requests.post(
            STARTGG_API_URL,
            json={"query": TOURNAMENT_QUERY, "variables": {
                "slug": slug, "videogameIds": sorted(STARTGG_VIDEOGAME_IDS.values()), "eventLimit": EVENT_LIMIT}},
            headers=headers,
            timeout=10,
        )
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError) as e:
        logger.error(f"[startgg] request failed slug={slug!r}: {type(e).__name__}")
        raise StartggLookupError(worker_messages.STARTGG_UNAVAILABLE) from e

    if data.get("errors"):
        logger.error(f"[startgg] GraphQL errors slug={slug!r}: {data['errors']}")
    tournament = (data.get("data") or {}).get("tournament")
    if not tournament:
        raise StartggLookupError(worker_messages.STARTGG_NOT_FOUND)
    # start.gg gives the slug as "tournament/<slug>"; the one asked for (a
    # short name, say) is kept when it gives none we can read.
    found_slug = str(tournament.get("slug") or "").removeprefix("tournament/")
    start_at = _to_utc(tournament.get("startAt"))
    end_at = _to_utc(tournament.get("endAt"))
    images = _image_urls(tournament.get("images"))
    events = _game_events(tournament.get("events"))
    if len(events) >= EVENT_LIMIT:
        logger.warning(f"[startgg] tournament slug={slug!r} gave {len(events)} game events, the most asked for; "
                       "using those")
    return Tournament(
        slug=found_slug if _STARTGG_SLUG_PATTERN.match(found_slug) else slug,
        short_slug=tournament.get("shortSlug") if isinstance(tournament.get("shortSlug"), str) else None,
        start_at=start_at,
        # Same format throughout, so the strings compare as the times do.
        end_at=max(start_at, end_at or start_at) if start_at else None,
        icon_url=images.get(ICON_IMAGE_TYPE),
        banner_url=images.get(BANNER_IMAGE_TYPE),
        events=events,
    )


def _game_events(events: object) -> tuple:
    """A GameEvent for each event that names a videogame id; anything that
    isn't a list of events is none, and a name that isn't a string is None."""
    found = []
    for event in events if isinstance(events, list) else []:
        videogame = event.get("videogame") if isinstance(event, dict) else None
        try:
            videogame_id = int((videogame or {}).get("id"))
        except (TypeError, ValueError):
            continue
        name = event.get("name")
        found.append(GameEvent(videogame_id, _to_utc(event.get("startAt")), name if isinstance(name, str) else None))
    return tuple(found)
