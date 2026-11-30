from typing import Optional

import database.dynamodb_utils as db_helper
import utils.bot_messages as bot_messages
from aws_services import AWSServices
from commands.models.discord_event import DiscordEvent
from commands.models.response_message import ResponseMessage
from database.models.bot_config import BotConfig

# Access, three layers (events design 4.1):
# 1. the role: the caller has CONFIG.organizer_role_id (Discord sends the
#    caller's roles with every interaction, so no bot token is needed);
# 2. ownership: callers change only events under their own ORG#d<discord id>;
# 3. admin: ids in CONFIG.admin_discord_ids change anything and pass layer 1
#    without the role.
# A DM carries no roles and is refused, admins included.


def is_admin(config: BotConfig, event: DiscordEvent) -> bool:
    return event.get_user_id() in config.admin_discord_ids

def require_organizer_role(config: BotConfig, event: DiscordEvent) -> Optional[ResponseMessage]:
    """Layer 1. Returns a refusal unless the caller is in a server and has the role or is an admin."""
    if event.is_dm():
        return ResponseMessage(content=bot_messages.REQUIRE_ORGANIZER_ROLE)
    if is_admin(config, event):
        return None
    if config.organizer_role_id and config.organizer_role_id in event.get_user_roles():
        return None
    return ResponseMessage(content=bot_messages.REQUIRE_ORGANIZER_ROLE)

def verify_organizer_or_fail(event: DiscordEvent, aws_services: AWSServices) -> BotConfig | ResponseMessage:
    """Centralized layer-1 check. Returns the CONFIG on success (the caller
    needs it for layers 2 and 3), or a ResponseMessage refusing the caller."""
    config = db_helper.get_config_or_fail(aws_services.dynamodb_table)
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
