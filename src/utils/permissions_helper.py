import re
from dataclasses import dataclass
from typing import List, Optional

from botocore.exceptions import BotoCoreError, ClientError
from mypy_boto3_dynamodb.service_resource import Table

import database.dynamodb_utils as db_helper
import utils.bot_messages as bot_messages
from commands.models.discord_event import DiscordEvent
from commands.models.response_message import ResponseMessage

# Access, three layers (docs/events-design.md, "Access"):
# 1. the role: the caller has the config item's organizer_role_id (Discord
#    sends the caller's roles with every interaction, so no bot token is needed);
# 2. ownership: callers change only events under their own ORG#d<discord id>;
# 3. admin: ids in the config item's admin_discord_ids change anything and pass
#    layer 1 without the role.
# A DM carries no roles and is refused, admins included.

# A Discord id (snowflake): 17 to 20 digits.
_DISCORD_ID_PATTERN = re.compile(r"^\d{17,20}$")
ROLE_ATTR = "organizer_role_id"
ADMINS_ATTR = "admin_discord_ids"


@dataclass
class BotConfig:
    """Who may use the bot, from the config item (PK=CONFIG, SK=CONFIG)."""
    organizer_role_id: str
    admin_discord_ids: List[str]


def _is_discord_id(value) -> bool:
    return isinstance(value, str) and bool(_DISCORD_ID_PATTERN.match(value))

def parse_config(item: Optional[dict]) -> BotConfig | str:
    """The config in a config item, or what is wrong with it. Other attributes
    are ignored. admin_discord_ids may be a list or a string set (the console
    offers both); one entry that isn't a Discord id makes the whole item
    invalid, so a typo never grants or removes access silently."""
    if item is None:
        return "config item missing"
    role = item.get(ROLE_ATTR)
    if role is None:
        return f"{ROLE_ATTR} missing"
    if not isinstance(role, str):
        return f"{ROLE_ATTR} is not a string"
    if not _is_discord_id(role):
        return f"{ROLE_ATTR} is not a Discord id (17-20 digits)"
    admins = item.get(ADMINS_ATTR)
    if admins is None:
        return f"{ADMINS_ATTR} missing"
    if not isinstance(admins, (list, set)):
        return f"{ADMINS_ATTR} is not a list or string set"
    if not admins:
        return f"{ADMINS_ATTR} is empty"
    if not all(_is_discord_id(a) for a in admins):
        return f"{ADMINS_ATTR} has an entry that is not a Discord id string (17-20 digits)"
    return BotConfig(organizer_role_id=role, admin_discord_ids=sorted(admins))

def get_config_or_fail(table: Table) -> BotConfig | ResponseMessage:
    """The role and the admins, read from the table on every call (no caching:
    an edit applies to the next interaction). Missing, unreadable or malformed:
    every command answers that Teatime isn't set up."""
    try:
        item = db_helper.get_config_item(table)
    except (ClientError, BotoCoreError) as e:
        print(f"[permissions] not set up: config item unreadable ({type(e).__name__})")
        return ResponseMessage(content=bot_messages.NOT_SET_UP)
    config = parse_config(item)
    if isinstance(config, str):
        print(f"[permissions] not set up: {config}")
        return ResponseMessage(content=bot_messages.NOT_SET_UP)
    return config

def is_admin(config: BotConfig, event: DiscordEvent) -> bool:
    return event.get_user_id() in config.admin_discord_ids

def require_organizer_role(config: BotConfig, event: DiscordEvent) -> Optional[ResponseMessage]:
    """Layer 1. Returns a refusal unless the caller is in a server and has the role or is an admin."""
    if event.is_dm():
        return ResponseMessage(content=bot_messages.REQUIRE_ORGANIZER_ROLE)
    if is_admin(config, event):
        return None
    if config.organizer_role_id in event.get_user_roles():
        return None
    return ResponseMessage(content=bot_messages.REQUIRE_ORGANIZER_ROLE)

def verify_organizer_or_fail(event: DiscordEvent, table: Table) -> BotConfig | ResponseMessage:
    """Centralized layer-1 check. Returns the config on success (the caller
    needs it for layers 2 and 3), or a ResponseMessage refusing the caller."""
    config = get_config_or_fail(table)
    if isinstance(config, ResponseMessage):
        return config
    refusal = require_organizer_role(config, event)
    if refusal:
        print(f"[permissions] refused user={event.get_user_id()}")
        return refusal
    return config

def can_modify(config: BotConfig, event: DiscordEvent, owner_id: str) -> bool:
    """Layers 2 and 3: the event belongs to the caller, or the caller is an admin."""
    return is_admin(config, event) or owner_id == db_helper.build_discord_owner_id(event.get_user_id())
