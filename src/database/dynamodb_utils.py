"""DynamoDB access for the bot's single table.

Key scheme (meltysite docs/events-design.md, section 3):
- PK = "ORG#<organizer_id>", SK = "PROFILE"            who the organizer is
- PK = "ORG#<organizer_id>", SK = "EVENT#<event_id>"   one of their events
- PK = "CONFIG",             SK = "CONFIG"             who may use the bot

Ownership comes from the key: every write names one organizer and touches only
records under that organizer's PK.
"""
from typing import List, Optional

from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError
from mypy_boto3_dynamodb.service_resource import Table

import utils.bot_messages as bot_messages
from commands.models.response_message import ResponseMessage
from database.models.bot_config import BotConfig
from database.models.event import Event

PK_ORG_PREFIX = "ORG#"
SK_PROFILE = "PROFILE"
PK_ATTR = "PK"
SK_ATTR = "SK"
DISCORD_ORGANIZER_PREFIX = "d"

PROFILE_NAME = "name"
PROFILE_ORGANIZER_ID = "organizer_id"
PROFILE_DISCORD_USER_ID = "discord_user_id"


def build_discord_organizer_id(discord_user_id: str) -> str:
    """The organizer id of someone who arrives through the bot."""
    return f"{DISCORD_ORGANIZER_PREFIX}{discord_user_id}"

def build_org_pk(organizer_id: str) -> str:
    """Build the DynamoDB partition key value for an organizer's records."""
    return f"{PK_ORG_PREFIX}{organizer_id}"

def build_event_key(organizer_id: str, event_id: str) -> dict:
    """Build the DynamoDB primary key dict for an EVENT record."""
    return {PK_ATTR: build_org_pk(organizer_id), SK_ATTR: Event.Keys.SK_EVENT_PREFIX + event_id}

def _is_conditional_check_failure(error: ClientError) -> bool:
    return error.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"

def get_config_or_fail(table: Table) -> BotConfig | ResponseMessage:
    """Fetch the CONFIG record. Returns a BotConfig, or a user-facing
    ResponseMessage if Noah hasn't created it yet."""
    print("[db] GET CONFIG")
    response = table.get_item(Key={PK_ATTR: BotConfig.Keys.PK_CONFIG, SK_ATTR: BotConfig.Keys.SK_CONFIG})
    record = response.get("Item")
    if not record:
        print("[db] -> not found CONFIG")
        return ResponseMessage(content=bot_messages.NOT_SET_UP)
    return BotConfig.from_dynamodb(record)

def get_event_or_fail(organizer_id: str, event_id: str, table: Table) -> Event | ResponseMessage:
    """Fetch one EVENT record. Returns an Event, or a user-facing ResponseMessage if it doesn't exist."""
    print(f"[db] GET EVENT org={organizer_id} event={event_id}")
    record = table.get_item(Key=build_event_key(organizer_id, event_id)).get("Item")
    if not record:
        print(f"[db] -> not found EVENT org={organizer_id} event={event_id}")
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND)
    return Event.from_dynamodb(record)

def get_events_for_organizer(organizer_id: str, table: Table) -> List[Event]:
    """Query every EVENT record under one organizer by PK + SK prefix."""
    print(f"[db] QUERY EVENTS org={organizer_id}")
    kwargs = {
        "KeyConditionExpression": Key(PK_ATTR).eq(build_org_pk(organizer_id))
        & Key(SK_ATTR).begins_with(Event.Keys.SK_EVENT_PREFIX)
    }
    items = []
    while True:
        response = table.query(**kwargs)
        items.extend(response.get("Items", []))
        if "LastEvaluatedKey" not in response:
            break
        kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]
    print(f"[db] -> {len(items)} event(s) for org={organizer_id}")
    return [Event.from_dynamodb(item) for item in items]

def get_all_events(table: Table) -> List[Event]:
    """Scan every EVENT record in the table (the admin's pick list)."""
    print("[db] SCAN EVENTS")
    kwargs = {"FilterExpression": Attr(SK_ATTR).begins_with(Event.Keys.SK_EVENT_PREFIX)}
    items = []
    while True:
        response = table.scan(**kwargs)
        items.extend(response.get("Items", []))
        if "LastEvaluatedKey" not in response:
            break
        kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]
    print(f"[db] -> {len(items)} event(s)")
    return [Event.from_dynamodb(item) for item in items]

def put_profile_if_missing(organizer_id: str, name: str, discord_user_id: str, table: Table) -> None:
    """Create the organizer's PROFILE record on their first event; leave an existing one alone."""
    print(f"[db] PUT PROFILE IF MISSING org={organizer_id}")
    try:
        table.put_item(
            Item={
                PK_ATTR: build_org_pk(organizer_id),
                SK_ATTR: SK_PROFILE,
                PROFILE_ORGANIZER_ID: organizer_id,
                PROFILE_NAME: name,
                PROFILE_DISCORD_USER_ID: discord_user_id,
            },
            ConditionExpression="attribute_not_exists(PK)",
        )
    except ClientError as e:
        if not _is_conditional_check_failure(e):
            raise
        print(f"[db] -> PROFILE exists org={organizer_id}")

def put_new_event(event: Event, table: Table) -> None:
    """Create an EVENT record. Never overwrites: a clashing id raises."""
    print(f"[db] PUT NEW EVENT org={event.organizer_id} event={event.event_id}")
    table.put_item(
        Item={**build_event_key(event.organizer_id, event.event_id), **event.to_dynamodb()},
        ConditionExpression="attribute_not_exists(PK)",
    )

def put_existing_event(event: Event, table: Table) -> bool:
    """Replace an EVENT record only if it still exists. Returns False if it was removed meanwhile."""
    print(f"[db] PUT EXISTING EVENT org={event.organizer_id} event={event.event_id}")
    try:
        table.put_item(
            Item={**build_event_key(event.organizer_id, event.event_id), **event.to_dynamodb()},
            ConditionExpression="attribute_exists(PK)",
        )
    except ClientError as e:
        if not _is_conditional_check_failure(e):
            raise
        print(f"[db] -> gone EVENT org={event.organizer_id} event={event.event_id}")
        return False
    return True

def delete_event(organizer_id: str, event_id: str, table: Table) -> Optional[Event]:
    """Delete an EVENT record. Returns what was deleted, or None if it was already gone."""
    print(f"[db] DELETE EVENT org={organizer_id} event={event_id}")
    try:
        response = table.delete_item(
            Key=build_event_key(organizer_id, event_id),
            ConditionExpression="attribute_exists(PK)",
            ReturnValues="ALL_OLD",
        )
    except ClientError as e:
        if not _is_conditional_check_failure(e):
            raise
        print(f"[db] -> gone EVENT org={organizer_id} event={event_id}")
        return None
    return Event.from_dynamodb(response["Attributes"])
