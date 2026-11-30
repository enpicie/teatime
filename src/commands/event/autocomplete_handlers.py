from discord import AppCommandOptionType

import commands.event.event_helper as event_helper
import database.dynamodb_utils as db_helper
import utils.permissions_helper as permissions_helper
from aws_services import AWSServices
from commands.models.autocomplete_response import AutocompleteResponse
from commands.models.command_param import CommandParam, ParamChoice
from commands.models.discord_event import DiscordEvent
from commands.models.response_message import ResponseMessage
from database.models.event import SERIES

# Discord accepts at most 25 autocomplete choices, each name at most 100 characters.
_MAX_CHOICES = 25
_CHOICE_NAME_MAX = 100


def autocomplete_timezone(event: DiscordEvent, _aws_services: AWSServices) -> AutocompleteResponse:
    """IANA zones matching what was typed: "new york" offers America/New_York."""
    zones = event_helper.timezone_choices(event.get_command_input_value("timezone"))
    return AutocompleteResponse([ParamChoice(name=zone, value=zone) for zone in zones])


def autocomplete_event(event: DiscordEvent, aws_services: AWSServices) -> AutocompleteResponse:
    """The events the caller may change (every event for an admin), matching
    what was typed. Label: name, region and kind; value: "<organizer_id>|<event_id>".
    A caller who fails the role check gets no choices."""
    config = permissions_helper.verify_organizer_or_fail(event, aws_services)
    if isinstance(config, ResponseMessage):
        return AutocompleteResponse([])
    table = aws_services.dynamodb_table
    if permissions_helper.is_admin(config, event):
        events = db_helper.get_all_events(table)
    else:
        events = db_helper.get_events_for_organizer(
            db_helper.build_discord_organizer_id(event.get_user_id()), table
        )
    typed = (event.get_command_input_value("event") or "").strip().lower()
    matches = sorted((e for e in events if typed in e.name.lower()), key=lambda e: e.name.lower())
    choices = []
    for e in matches[:_MAX_CHOICES]:
        kind = "Series" if e.event_type == SERIES else "Major"
        label = f"{e.name} ({event_helper.REGIONS.get(e.region, e.region)}, {kind})"
        ref = event_helper.build_event_ref(e.organizer_id, e.event_id)
        choices.append(ParamChoice(name=label[:_CHOICE_NAME_MAX], value=ref))
    return AutocompleteResponse(choices)


# Shared param for every command that targets one event.
EVENT_PARAM = CommandParam(
    name="event",
    description="The event; pick it from the list as you type its name",
    param_type=AppCommandOptionType.string,
    required=True,
    choices=None,
    autocomplete=True,
    autocomplete_handler=autocomplete_event,
)
