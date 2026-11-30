from discord import AppCommandOptionType

import commands.event.autocomplete_handlers as autocomplete_handlers
import commands.event.event_commands as event_commands
import commands.event.event_helper as event_helper
from commands.event.autocomplete_handlers import EVENT_PARAM
from commands.models.command_mapping import CommandMapping, CustomIdMapping
from commands.models.command_param import CommandParam, ParamChoice

_REGION_CHOICES = [ParamChoice(name=label, value=value) for value, label in event_helper.REGIONS.items()]
_EVERY_CHOICES = [ParamChoice(name=label, value=value) for value, label in event_helper.EVERY.items()]
_SERIES_DATE = "Any one session, like 2026-12-07 (the next one is easiest)"
_MAJOR_DATE = "First day, like 2026-12-07"
_EDIT_DATE = "Series: any one session. Major: the first day. Like 2026-12-07"


def _region(required: bool) -> CommandParam:
    return CommandParam(name="region", description="Which region tab it shows under",
                        param_type=AppCommandOptionType.string, required=required, choices=_REGION_CHOICES)

def _date(required: bool, description: str) -> CommandParam:
    return CommandParam(name="date", description=description,
                        param_type=AppCommandOptionType.string, required=required, choices=None)

def _time(required: bool) -> CommandParam:
    return CommandParam(name="time", description="Start time, 24-hour, like 20:00",
                        param_type=AppCommandOptionType.string, required=required, choices=None)

def _timezone(required: bool) -> CommandParam:
    return CommandParam(name="timezone", description="Time zone of that time; type a city, like New York",
                        param_type=AppCommandOptionType.string, required=required, choices=None,
                        autocomplete=True, autocomplete_handler=autocomplete_handlers.autocomplete_timezone)

def _every(required: bool) -> CommandParam:
    return CommandParam(name="every", description="How often it repeats",
                        param_type=AppCommandOptionType.string, required=required, choices=_EVERY_CHOICES)

def _end() -> CommandParam:
    return CommandParam(name="end", description="Last day, like 2026-12-08 (leave out for a one-day event)",
                        param_type=AppCommandOptionType.string, required=False, choices=None)


event_commands_mapping: CommandMapping = {
    "event-add-series": {
        "function": event_commands.add_series,
        "description": "Add a recurring event series (opens a form for the details)",
        "params": [_region(True), _date(True, _SERIES_DATE), _time(True), _timezone(True), _every(True)],
    },
    "event-add-major": {
        "function": event_commands.add_major,
        "description": "Add a major or regional event (opens a form for the details)",
        "params": [_region(True), _date(True, _MAJOR_DATE), _end()],
    },
    "event-edit": {
        "function": event_commands.edit,
        "description": "Edit one of your events: pick it alone for the details, or add options to change the schedule",
        "params": [EVENT_PARAM, _region(False), _date(False, _EDIT_DATE), _time(False), _timezone(False), _every(False), _end()],
    },
    "event-remove": {
        "function": event_commands.remove,
        "description": "Remove one of your events (asks first)",
        "params": [EVENT_PARAM],
    },
    "event-list": {
        "function": event_commands.list_events,
        "description": "List your events with their next dates",
        "params": [],
    },
}

event_modal_mapping: CustomIdMapping = {
    event_helper.NEW_SERIES_MODAL: event_commands.submit_new_series,
    event_helper.NEW_MAJOR_MODAL: event_commands.submit_new_major,
    event_helper.EDIT_MODAL: event_commands.submit_edit,
}

event_button_mapping: CustomIdMapping = {
    event_helper.EDIT_DETAILS_BUTTON: event_commands.open_edit_details,
    event_helper.REMOVE_BUTTON: event_commands.confirm_remove,
    event_helper.CANCEL_BUTTON: event_commands.cancel_remove,
}
