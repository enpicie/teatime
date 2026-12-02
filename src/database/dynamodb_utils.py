"""DynamoDB access for the bot's single table.

Key scheme (docs/events-design.md, "Records and keys"):
- an event: PK = "ORG#<owner_id>", SK = "EVENT#<event_id>"
- the config item (who may use the bot): PK = SK = "CONFIG", edited by hand
  and only read here. Every query and scan below reads EVENT# items only.

Ownership comes from the key: every write names one owner (whoever posted the
event) and touches only records under that owner's PK.
"""
from typing import List, Optional

from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError
from mypy_boto3_dynamodb.service_resource import Table

import utils.bot_messages as bot_messages
from commands.models.response_message import ResponseMessage
from database.models.event import Event

PK_ATTR = Event.Keys.PK
SK_ATTR = "SK"
DISCORD_OWNER_PREFIX = "d"


def build_discord_owner_id(discord_user_id: str) -> str:
    """The owner id of someone who posts through the bot."""
    return f"{DISCORD_OWNER_PREFIX}{discord_user_id}"

def build_org_pk(owner_id: str) -> str:
    """Build the DynamoDB partition key value for an owner's records."""
    return f"{Event.Keys.PK_ORG_PREFIX}{owner_id}"

def build_event_key(owner_id: str, event_id: str) -> dict:
    """Build the DynamoDB primary key dict for an EVENT record."""
    return {PK_ATTR: build_org_pk(owner_id), SK_ATTR: Event.Keys.SK_EVENT_PREFIX + event_id}

CONFIG_KEY = {PK_ATTR: "CONFIG", SK_ATTR: "CONFIG"}


def get_config_item(table: Table) -> Optional[dict]:
    """The config item, read consistently so a hand edit applies to the next
    interaction; None if it doesn't exist. A DynamoDB error raises."""
    print("[db] GET CONFIG")
    return table.get_item(Key=CONFIG_KEY, ConsistentRead=True).get("Item")

def _is_conditional_check_failure(error: ClientError) -> bool:
    return error.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"

def get_event_or_fail(owner_id: str, event_id: str, table: Table) -> Event | ResponseMessage:
    """Fetch one EVENT record. Returns an Event, or a user-facing ResponseMessage if it doesn't exist."""
    print(f"[db] GET EVENT org={owner_id} event={event_id}")
    # Consistent: an edit save conditions its write on what this read saw.
    record = table.get_item(Key=build_event_key(owner_id, event_id), ConsistentRead=True).get("Item")
    if not record:
        print(f"[db] -> not found EVENT org={owner_id} event={event_id}")
        return ResponseMessage(content=bot_messages.EVENT_NOT_FOUND)
    return Event.from_dynamodb(record)

def get_events_for_owner(owner_id: str, table: Table) -> List[Event]:
    """Query every EVENT record under one owner by PK + SK prefix."""
    print(f"[db] QUERY EVENTS org={owner_id}")
    kwargs = {
        "KeyConditionExpression": Key(PK_ATTR).eq(build_org_pk(owner_id))
        & Key(SK_ATTR).begins_with(Event.Keys.SK_EVENT_PREFIX)
    }
    items = []
    while True:
        response = table.query(**kwargs)
        items.extend(response.get("Items", []))
        if "LastEvaluatedKey" not in response:
            break
        kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]
    print(f"[db] -> {len(items)} event(s) for org={owner_id}")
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

def put_new_event(event: Event, table: Table) -> None:
    """Create an EVENT record. Never overwrites: a clashing id raises."""
    print(f"[db] PUT NEW EVENT org={event.owner_id} event={event.event_id}")
    table.put_item(
        Item={**build_event_key(event.owner_id, event.event_id), **event.to_dynamodb()},
        ConditionExpression="attribute_not_exists(PK)",
    )

# The outcomes of put_existing_event.
SAVED = "saved"
GONE = "gone"
CHANGED = "changed"


def put_existing_event(event: Event, table: Table, read_images: dict) -> str:
    """Replace an EVENT record only if it still exists and its images are still
    what the read before this save saw (`read_images`: {attribute: URL or None},
    None meaning absent). The worker sets and deletes images between a read and
    this write (/set-icon deletes the file it replaced), so writing back an image
    it has since replaced could point the record at a deleted file. Returns
    SAVED, GONE (removed meanwhile) or CHANGED (an image changed meanwhile)."""
    print(f"[db] PUT EXISTING EVENT org={event.owner_id} event={event.event_id}")
    condition = "attribute_exists(#pk)"
    names, values = {"#pk": PK_ATTR}, {}
    for i, (attribute, url) in enumerate(read_images.items()):
        names[f"#img{i}"] = attribute
        if url is None:
            condition += f" AND attribute_not_exists(#img{i})"
        else:
            condition += f" AND #img{i} = :img{i}"
            values[f":img{i}"] = url
    kwargs = {"ExpressionAttributeValues": values} if values else {}
    try:
        table.put_item(
            Item={**build_event_key(event.owner_id, event.event_id), **event.to_dynamodb()},
            ConditionExpression=condition,
            ExpressionAttributeNames=names,
            **kwargs,
        )
    except ClientError as e:
        if not _is_conditional_check_failure(e):
            raise
        still_there = table.get_item(Key=build_event_key(event.owner_id, event.event_id), ConsistentRead=True)
        outcome = CHANGED if "Item" in still_there else GONE
        print(f"[db] -> {outcome} EVENT org={event.owner_id} event={event.event_id}")
        return outcome
    return SAVED

def delete_event(owner_id: str, event_id: str, table: Table) -> Optional[Event]:
    """Delete an EVENT record. Returns what was deleted, or None if it was already gone."""
    print(f"[db] DELETE EVENT org={owner_id} event={event_id}")
    try:
        response = table.delete_item(
            Key=build_event_key(owner_id, event_id),
            ConditionExpression="attribute_exists(PK)",
            ReturnValues="ALL_OLD",
        )
    except ClientError as e:
        if not _is_conditional_check_failure(e):
            raise
        print(f"[db] -> gone EVENT org={owner_id} event={event_id}")
        return None
    return Event.from_dynamodb(response["Attributes"])
