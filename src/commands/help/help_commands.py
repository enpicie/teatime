import utils.bot_messages as bot_messages
from aws_services import AWSServices
from commands.models.discord_event import DiscordEvent
from commands.models.response_message import ResponseMessage


def show_help(event: DiscordEvent, aws_services: AWSServices) -> ResponseMessage:
    """/help: what each main command does, privately. It changes nothing and
    reads nothing, so it answers anyone who can run it, with no role check."""
    return ResponseMessage(content=bot_messages.HELP)
