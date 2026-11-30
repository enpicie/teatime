"""Reads a tournament's dates from start.gg's GraphQL API.

The token comes from Secrets Manager by name (STARTGG_SECRET_NAME), as Adomi
reads it (adomi-san-bot src/commands/event/startgg/startgg_api.py).
"""
import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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
            timezone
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


def _to_date(unix_ts: int, zone: ZoneInfo) -> date:
    return datetime.fromtimestamp(unix_ts, tz=zone).date()


def get_tournament_dates(slug: str) -> tuple[str, str]:
    """(start_date, end_date) as YYYY-MM-DD, in the tournament's own time zone
    (UTC if start.gg gives none). Raises StartggLookupError with the reason."""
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
    start_at, end_at = tournament.get("startAt"), tournament.get("endAt")
    if not isinstance(start_at, int):
        raise StartggLookupError(worker_messages.STARTGG_NO_DATES)
    try:
        zone = ZoneInfo(tournament.get("timezone") or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    start = _to_date(start_at, zone)
    end = _to_date(end_at, zone) if isinstance(end_at, int) else start
    return start.isoformat(), max(start, end).isoformat()
