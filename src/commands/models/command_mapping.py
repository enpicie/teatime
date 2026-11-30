from typing import Callable, List, TypedDict

from aws_services import AWSServices
from commands.models.command_param import CommandParam
from commands.models.discord_event import DiscordEvent
from commands.models.modal_response import ModalResponse
from commands.models.response_message import ResponseMessage

Handler = Callable[[DiscordEvent, AWSServices], ResponseMessage | ModalResponse]

class CommandEntry(TypedDict):
    function: Handler
    description: str
    params: List[CommandParam]

CommandMapping = dict[str, CommandEntry]

# Buttons and modal submits, keyed by custom_id prefix (constants.CUSTOM_ID_SEPARATOR).
CustomIdMapping = dict[str, Handler]
