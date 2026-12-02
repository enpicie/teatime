from discord import AppCommandOptionType

import commands.event.autocomplete_handlers as autocomplete_handlers
import commands.event.event_commands as event_commands
import commands.event.event_helper as event_helper
from commands.models.command_mapping import CommandMapping, CustomIdMapping
from commands.models.command_param import CommandParam, ParamChoice

_TYPE_CHOICES = [ParamChoice(name=t.label, value=value) for value, t in event_helper.EVENT_TYPES.items()]
_GAME_CHOICES = [ParamChoice(name=g.label, value=value) for value, g in event_helper.GAME_CHOICES.items()]
_REGION_CHOICES = [ParamChoice(name=label, value=value) for value, label in event_helper.REGIONS.items()]


def _choice(name: str, description: str, choices) -> CommandParam:
    return CommandParam(name=name, description=description, param_type=AppCommandOptionType.string,
                        required=True, choices=choices)

_NAME = CommandParam(name="name", description="Its name (can't be changed later)",
                     param_type=AppCommandOptionType.string, required=True, choices=None,
                     min_length=1, max_length=event_helper.NAME_MAX)
_GAME = _choice("game", "Actress Again Current Code, Type Lumina, or both", _GAME_CHOICES)
_REGION = _choice("region", "Which region it's listed under", _REGION_CHOICES)
_TYPE = _choice("type", "Online, Major or Regional", _TYPE_CHOICES)


event_commands_mapping: CommandMapping = {
    "series-add": {
        "function": event_commands.add_series,
        "description": "Add an online series (opens a form for the details)",
        "params": [_NAME, _GAME, _REGION],
    },
    "series-edit": {
        "function": event_commands.edit_series,
        "description": "Edit one of your series (opens its form, filled in)",
        "params": [autocomplete_handlers.SERIES_PARAM],
    },
    "event-add": {
        "function": event_commands.add_event,
        "description": "Add an online event, major or regional (opens a form for the details)",
        "params": [_NAME, _TYPE, _GAME, _REGION],
    },
    "event-edit": {
        "function": event_commands.edit_event,
        "description": "Edit one of your events (opens its form, filled in)",
        "params": [autocomplete_handlers.EDIT_EVENT_PARAM],
    },
    "event-remove": {
        "function": event_commands.remove,
        "description": "Remove one of your series or events (asks first)",
        "params": [autocomplete_handlers.REMOVE_EVENT_PARAM],
    },
}

event_modal_mapping: CustomIdMapping = {
    event_helper.SERIES_NEW: event_commands.submit_new_series,
    event_helper.SERIES_SAVE: event_commands.submit_series_edit,
    event_helper.EVENT_NEW: event_commands.submit_new_event,
    event_helper.EVENT_SAVE: event_commands.submit_event_edit,
}

event_button_mapping: CustomIdMapping = {
    event_helper.EDIT_DETAILS_BUTTON: event_commands.open_edit_details,
    event_helper.REMOVE_BUTTON: event_commands.confirm_remove,
    event_helper.CANCEL_BUTTON: event_commands.cancel_remove,
}
