import traceback
from aws_services import AWSServices

import commands.command_map as command_map
import constants
import utils.bot_messages as bot_messages
from commands.models.command_mapping import CustomIdMapping, Handler
from commands.models.discord_event import DiscordEvent
from commands.models.response_message import ResponseMessage

def process_bot_command(event_body: dict, aws_services: AWSServices) -> dict:
    """Dispatch a Discord slash command interaction to its registered handler.

    :param event_body: Parsed Discord interaction payload.
    :param aws_services: Shared AWS service clients.
    :return: The interaction response as a dict.
    """
    if "data" not in event_body:
        raise KeyError("No field 'data'. This is not a valid Discord Slash Command message.")

    event = DiscordEvent(event_body)
    command_name = event.get_command_name()

    command = command_map.command_map.get(command_name)
    if command is None:
        # Still registered at Discord but gone from Teatime (registration
        # never deletes a command): say so instead of failing.
        print(f"[bot] command={command_name} unknown")
        return ResponseMessage(content=bot_messages.UNKNOWN_COMMAND).to_dict()

    known_options = {p.name for p in command["params"]}
    if any(i.name not in known_options for i in event.get_all_command_inputs()):
        print(f"[bot] command={command_name} unknown option")
        return ResponseMessage(content=bot_messages.UNKNOWN_OPTION).to_dict()

    print(f"[bot] command={command_name} server={event.get_server_id()} user={event.get_user_id()}")
    return _run(command["function"], event, aws_services, command_name)

def process_component(event_body: dict, aws_services: AWSServices) -> dict:
    """Dispatch a button press to its handler by custom_id prefix."""
    return _process_custom_id(event_body, aws_services, command_map.button_map)

def process_modal_submit(event_body: dict, aws_services: AWSServices) -> dict:
    """Dispatch a modal submit to its handler by custom_id prefix."""
    return _process_custom_id(event_body, aws_services, command_map.modal_map)

def _process_custom_id(event_body: dict, aws_services: AWSServices, handlers: CustomIdMapping) -> dict:
    event = DiscordEvent(event_body)
    prefix = event.get_custom_id().split(constants.CUSTOM_ID_SEPARATOR, 1)[0]
    handler = handlers.get(prefix)
    if handler is None:
        print(f"[bot] unknown custom_id prefix={prefix!r}")
        return ResponseMessage(content=bot_messages.STALE_INTERACTION).to_dict()
    print(f"[bot] custom_id={prefix} server={event.get_server_id()} user={event.get_user_id()}")
    return _run(handler, event, aws_services, prefix)

def _run(handler: Handler, event: DiscordEvent, aws_services: AWSServices, name: str) -> dict:
    """Run a handler. A ValueError's message is shown to the user; any other
    error is logged and the user gets the general error message."""
    try:
        message = handler(event, aws_services)
    except ValueError as e:
        print(f"[bot] ERROR ValueError | handler={name} | {e}")
        print(f"[bot] {traceback.format_exc()}")
        message = ResponseMessage(content=str(e))
    except Exception as e:
        print(f"[bot] ERROR {type(e).__name__} | handler={name} | {e}")
        print(f"[bot] {traceback.format_exc()}")
        message = ResponseMessage.get_error_message()
    if message:
        print(f"[bot] handler={name} -> ok")
        return message.to_dict()

    raise RuntimeError(f"Error processing command '{name}': did not return a message.")

def process_input_autocomplete(event_body: dict, aws_services: AWSServices) -> dict:
    """Dispatch an autocomplete interaction to the focused option's handler.

    :param event_body: Parsed Discord interaction payload.
    :param aws_services: Shared AWS service clients.
    :return: The autocomplete choices response as a dict.
    """
    if "data" not in event_body:
        raise KeyError("No field 'data'. This is not a valid Discord Slash Command message.")

    options = event_body["data"].get("options", [])
    focused_option = next((o for o in options if o.get("focused")), None)
    if focused_option is None:
        raise KeyError("No focused option found in autocomplete interaction.")

    command_name = event_body["data"]["name"]
    command = command_map.command_map.get(command_name)
    if command is None:
        raise ValueError(f"No command registered for {command_name}")

    param = next((p for p in command["params"] if p.name == focused_option["name"]), None)
    if param is None or param.autocomplete_handler is None:
        raise ValueError(f"No autocomplete handler for option '{focused_option['name']}' on command '{command_name}'")

    event = DiscordEvent(event_body)
    response = param.autocomplete_handler(event, aws_services)
    return response.to_dict()
