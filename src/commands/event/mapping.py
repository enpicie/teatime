from discord import AppCommandOptionType

import commands.event.event_commands as event_commands
import commands.event.event_helper as event_helper
from commands.event.autocomplete_handlers import EVENT_PARAM
from commands.models.command_mapping import CommandMapping, CustomIdMapping
from commands.models.command_param import CommandParam, ParamChoice

_TYPE_CHOICES = [ParamChoice(name=label, value=value) for value, label in event_helper.TYPES.items()]
_REGION_CHOICES = [ParamChoice(name=label, value=value) for value, label in event_helper.REGIONS.items()]


def _type(required: bool) -> CommandParam:
    return CommandParam(name="type", description="Online, Major or Regional",
                        param_type=AppCommandOptionType.string, required=required, choices=_TYPE_CHOICES)

def _region(required: bool) -> CommandParam:
    return CommandParam(name="region", description="Which region tab it shows under",
                        param_type=AppCommandOptionType.string, required=required, choices=_REGION_CHOICES)

def _organizer(description: str) -> CommandParam:
    return CommandParam(name="organizer", description=description,
                        param_type=AppCommandOptionType.user, required=False, choices=None)


event_commands_mapping: CommandMapping = {
    "event-add": {
        "function": event_commands.add,
        "description": "Add an event to the events page (opens a form for the details)",
        "params": [_type(True), _region(True), _organizer("Who organizes it: required for online events, not used for majors and regionals")],
    },
    "event-edit": {
        "function": event_commands.edit,
        "description": "Edit one of your events (opens its form; type, region and organizer change on Submit)",
        "params": [EVENT_PARAM, _type(False), _region(False), _organizer("New organizer: required for online events, not used for majors and regionals")],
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
