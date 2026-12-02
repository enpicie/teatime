from typing import Callable

from discord import AppCommandOptionType

import commands.event.event_helper as event_helper
import database.dynamodb_utils as db_helper
import database.models.event as event_model
import utils.permissions_helper as permissions_helper
from aws_services import AWSServices
from commands.models.autocomplete_response import AutocompleteResponse
from commands.models.command_param import CommandParam, ParamChoice
from commands.models.discord_event import DiscordEvent
from commands.models.response_message import ResponseMessage
from database.models.event import Event

# Discord accepts at most 25 autocomplete choices, each name at most 100 characters.
_MAX_CHOICES = 25
_CHOICE_NAME_MAX = 100


def _pick_list(option: str, keep: Callable[[Event], bool]):
    """An autocomplete handler for `option`: the records the caller may change
    (every record for an admin) that `keep` accepts and whose name contains
    what was typed. Label: name, region, type and games; value:
    "<owner_id>|<event_id>". A caller who fails the role check gets no choices."""
    def autocomplete(event: DiscordEvent, aws_services: AWSServices) -> AutocompleteResponse:
        config = permissions_helper.verify_organizer_or_fail(event, aws_services.dynamodb_table)
        if isinstance(config, ResponseMessage):
            return AutocompleteResponse([])
        table = aws_services.dynamodb_table
        if permissions_helper.is_admin(config, event):
            events = db_helper.get_all_events(table)
        else:
            events = db_helper.get_events_for_owner(db_helper.build_discord_owner_id(event.get_user_id()), table)
        typed = (event.get_command_input_value(option) or "").strip().lower()
        matches = sorted((e for e in events if keep(e) and typed in e.name.lower()), key=lambda e: e.name.lower())
        choices = []
        for e in matches[:_MAX_CHOICES]:
            label = event_helper.describe_event(e)
            ref = event_helper.build_event_ref(e.owner_id, e.event_id)
            choices.append(ParamChoice(name=label[:_CHOICE_NAME_MAX], value=ref))
        return AutocompleteResponse(choices)
    return autocomplete


def _param(name: str, description: str, keep: Callable[[Event], bool]) -> CommandParam:
    return CommandParam(name=name, description=description, param_type=AppCommandOptionType.string,
                        required=True, choices=None, autocomplete=True, autocomplete_handler=_pick_list(name, keep))


# /series-edit: the series that can be edited.
SERIES_PARAM = _param("series", "The series; pick it from the list as you type its name",
                      lambda e: event_helper.is_complete(e) and e.kind == event_model.SERIES)
# /event-edit: the events (not series) that can be edited.
EDIT_EVENT_PARAM = _param("event", "The event; pick it from the list as you type its name",
                          lambda e: event_helper.is_complete(e) and e.kind == event_model.STANDALONE)
# /event-remove: every record, including one that can't be edited, so none is stranded.
REMOVE_EVENT_PARAM = _param("event", "The series or event; pick it from the list as you type its name",
                            lambda e: True)
# /set-icon, /set-banner, /remove-icon, /remove-banner: every record that can be edited.
IMAGE_EVENT_PARAM = _param("event", "The series or event; pick it from the list as you type its name",
                           lambda e: event_helper.is_complete(e))
