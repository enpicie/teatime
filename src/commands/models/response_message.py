from typing import Dict, List, Optional
from discord import Embed

import utils.bot_messages as bot_messages
from enums import DiscordCallbackType
import commands.models.message_flags as message_flags

class ResponseMessage:
    """A reply to an interaction. Every reply is visible only to the caller,
    pings nobody, and shows no link previews."""
    content: str
    embeds: List[Embed]
    components: Optional[List[Dict]]
    callback_type: DiscordCallbackType

    def __init__(self, content: str, embeds: List[Embed] = None, components: Optional[List[Dict]] = None):
        self.content = content
        self.embeds = embeds or []
        self.components = components
        self.callback_type = DiscordCallbackType.MESSAGE_WITH_SOURCE

    def as_update(self) -> "ResponseMessage":
        """Edit the message the pressed button is on, instead of sending a new one."""
        self.callback_type = DiscordCallbackType.UPDATE_MESSAGE
        if self.components is None:
            self.components = []
        return self

    def to_dict(self) -> dict:
        data = {
            "content": self.content,
            "embeds": [embed.to_dict() for embed in self.embeds],
            "allowed_mentions": {"parse": []},
        }
        if self.components is not None:
            data["components"] = self.components
        if self.callback_type == DiscordCallbackType.MESSAGE_WITH_SOURCE:
            # An edit keeps the original message's flags; only a new message sets them.
            data["flags"] = message_flags.EPHEMERAL | message_flags.SUPPRESS_EMBEDS

        return {
            "type": self.callback_type,
            "data": data
        }

    @staticmethod
    def get_error_message() -> "ResponseMessage":
        return ResponseMessage(content=bot_messages.GENERAL_ERROR)
