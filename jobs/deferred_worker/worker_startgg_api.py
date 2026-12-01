"""Reads a tournament's dates from start.gg's GraphQL API.

The token comes from Secrets Manager by name (STARTGG_SECRET_NAME), as Adomi
reads it (adomi-san-bot src/commands/event/startgg/startgg_api.py).
"""
import logging
from datetime import datetime, timezone

import boto3
import requests
from botocore.exceptions import BotoCoreError, ClientError

import worker_constants as constants
import worker_messages

logger = logging.getLogger()

STARTGG_API_URL = "https://api.start.gg/gql/alpha"

TOURNAMENT_DATES_QUERY = """
    query TournamentDates($slug: String) {
        tournament(slug: $slug) {
            startAt
            endAt
        }
    }
"""


class StartggLookupError(Exception):
    """The dates couldn't be read. The message says why, for the user."""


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


def get_tournament_dates(slug: str) -> tuple[str, str]:
    """(start_at, end_at) as UTC ISO 8601, straight from start.gg's startAt and
    endAt. With no usable endAt, or one before the start, end_at is start_at.
    Raises StartggLookupError with the reason."""
    headers = {"Authorization": f"Bearer {_get_startgg_api_token()}"}
    logger.info(f"[startgg] POST tournament dates slug={slug!r}")
    try:
        response = requests.post(
            STARTGG_API_URL,
            json={"query": TOURNAMENT_DATES_QUERY, "variables": {"slug": slug}},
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
    start_at = _to_utc(tournament.get("startAt"))
    if start_at is None:
        raise StartggLookupError(worker_messages.STARTGG_NO_DATES)
    end_at = _to_utc(tournament.get("endAt"))
    # Same format throughout, so the strings compare as the times do.
    return start_at, max(start_at, end_at or start_at)
