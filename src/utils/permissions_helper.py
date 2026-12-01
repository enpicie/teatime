import re
from dataclasses import dataclass
from typing import List, Optional

import constants
import database.dynamodb_utils as db_helper
import utils.bot_messages as bot_messages
from commands.models.discord_event import DiscordEvent
from commands.models.response_message import ResponseMessage

# Access, three layers (events design 4.1):
# 1. the role: the caller has ORGANIZER_ROLE_ID (Discord sends the caller's
#    roles with every interaction, so no bot token is needed);
# 2. ownership: callers change only events under their own ORG#d<discord id>;
# 3. admin: ids in ADMIN_DISCORD_IDS change anything and pass layer 1
#    without the role.
# A DM carries no roles and is refused, admins included.

_DISCORD_ID_PATTERN = re.compile(r"^\d{1,20}$")


@dataclass
class BotConfig:
    """Who may use the bot, from the Lambda's environment (config.env)."""
    organizer_role_id: str
    admin_discord_ids: List[str]


def _ids(value: Optional[str]) -> List[str]:
    """The Discord ids in a comma-separated value; anything that isn't one is left out."""
    return [part.strip() for part in (value or "").split(",") if _DISCORD_ID_PATTERN.match(part.strip())]

def get_config_or_fail() -> BotConfig | ResponseMessage:
    """The role and the admins. Until both are set, every command answers that
    Teatime isn't set up."""
    roles = _ids(constants.ORGANIZER_ROLE_ID)
    admins = _ids(constants.ADMIN_DISCORD_IDS)
    if len(roles) != 1 or not admins:
        print("[permissions] not set up: ORGANIZER_ROLE_ID or ADMIN_DISCORD_IDS missing")
        return ResponseMessage(content=bot_messages.NOT_SET_UP)
    return BotConfig(organizer_role_id=roles[0], admin_discord_ids=admins)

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

def verify_organizer_or_fail(event: DiscordEvent) -> BotConfig | ResponseMessage:
    """Centralized layer-1 check. Returns the config on success (the caller
    needs it for layers 2 and 3), or a ResponseMessage refusing the caller."""
    config = get_config_or_fail()
    if isinstance(config, ResponseMessage):
        return config
    refusal = require_organizer_role(config, event)
    if refusal:
        print(f"[permissions] refused user={event.get_user_id()}")
        return refusal
    return config

def can_modify(config: BotConfig, event: DiscordEvent, organizer_id: str) -> bool:
    """Layers 2 and 3: the event belongs to the caller, or the caller is an admin."""
    return is_admin(config, event) or organizer_id == db_helper.build_discord_organizer_id(event.get_user_id())
