from discord import AppCommandOptionType

import commands.event.event_commands as event_commands
import commands.event.event_helper as event_helper
from commands.event.autocomplete_handlers import EVENT_PARAM
from commands.models.command_mapping import CommandMapping, CustomIdMapping
from commands.models.command_param import CommandParam, ParamChoice

_TYPE_CHOICES = [ParamChoice(name=t.label, value=value) for value, t in event_helper.EVENT_TYPES.items()]
_GAME_CHOICES = [ParamChoice(name=g.label, value=value) for value, g in event_helper.GAME_CHOICES.items()]
_REGION_CHOICES = [ParamChoice(name=label, value=value) for value, label in event_helper.REGIONS.items()]
_TIMEZONE_CHOICES = [ParamChoice(name=label, value=zone) for zone, label in event_helper.TIMEZONES.items()]


def _choice(name: str, description: str, required: bool, choices) -> CommandParam:
    return CommandParam(name=name, description=description, param_type=AppCommandOptionType.string,
                        required=required, choices=choices)

def _name(required: bool, description: str) -> CommandParam:
    return CommandParam(name="name", description=description, param_type=AppCommandOptionType.string,
                        required=required, choices=None, min_length=1, max_length=event_helper.NAME_MAX)

def _type(required: bool) -> CommandParam:
    return _choice("type", "Online series, or a one-off online event, major or regional", required, _TYPE_CHOICES)

def _game(required: bool) -> CommandParam:
    return _choice("game", "Actress Again Current Code, Type Lumina, or both", required, _GAME_CHOICES)

def _region(required: bool) -> CommandParam:
    return _choice("region", "Which region it's listed under", required, _REGION_CHOICES)

def _organizer(description: str) -> CommandParam:
    return CommandParam(name="organizer", description=description,
                        param_type=AppCommandOptionType.user, required=False, choices=None)

def _timezone() -> CommandParam:
    return _choice("timezone", "Time zone for the dates you type in the form (default: your region's)",
                   False, _TIMEZONE_CHOICES)


event_commands_mapping: CommandMapping = {
    "event-add": {
        "function": event_commands.add,
        "description": "Add an event (opens a form for the details)",
        "params": [_name(True, "The event's name"), _type(True), _game(True), _region(True),
                   _organizer("Who organizes it: required for online series, optional for online events"),
                   _timezone()],
    },
    "event-edit": {
        "function": event_commands.edit,
        "description": "Edit one of your events (opens its form; options given are saved on Submit)",
        "params": [EVENT_PARAM, _name(False, "A new name"), _type(False), _game(False), _region(False),
                   _organizer("New organizer: required for online series, optional for online events"),
                   _timezone()],
    },
    "event-remove": {
        "function": event_commands.remove,
        "description": "Remove one of your events (asks first)",
        "params": [EVENT_PARAM],
    },
    "event-list": {
        "function": event_commands.list_events,
        "description": "List your events",
        "params": [],
    },
}

event_modal_mapping: CustomIdMapping = {
    event_helper.NEW_MODAL: event_commands.submit_new,
    event_helper.EDIT_MODAL: event_commands.submit_edit,
}

event_button_mapping: CustomIdMapping = {
    event_helper.EDIT_DETAILS_BUTTON: event_commands.open_edit_details,
    event_helper.REMOVE_BUTTON: event_commands.confirm_remove,
    event_helper.CANCEL_BUTTON: event_commands.cancel_remove,
}
