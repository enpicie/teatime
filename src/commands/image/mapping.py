from discord import AppCommandOptionType

import commands.event.autocomplete_handlers as autocomplete_handlers
import commands.image.image_commands as image_commands
import commands.image.image_helper as image_helper
from commands.models.command_mapping import CommandMapping, CustomIdMapping
from commands.models.command_param import CommandParam


def _image(description: str) -> CommandParam:
    # An ATTACHMENT option (type 11): the upload arrives in data.resolved.attachments.
    return CommandParam(name=image_commands.IMAGE_OPTION, description=description,
                        param_type=AppCommandOptionType.attachment, required=True, choices=None,
                        file_types=image_helper.FILE_TYPES)


image_commands_mapping: CommandMapping = {
    "set-icon": {
        "function": image_commands.set_icon,
        "description": "Set an event's icon: a square PNG, JPEG or WebP image, up to 2 MB",
        "params": [autocomplete_handlers.IMAGE_EVENT_PARAM, _image("A square PNG, JPEG or WebP image, up to 2 MB; an animation keeps its first frame")],
    },
    "set-banner": {
        "function": image_commands.set_banner,
        "description": "Set an event's banner: a PNG, JPEG or WebP image, up to 5 MB",
        "params": [autocomplete_handlers.IMAGE_EVENT_PARAM, _image("A PNG, JPEG or WebP image, up to 5 MB; an animation keeps its first frame")],
    },
    "remove-icon": {
        "function": image_commands.remove_icon,
        "description": "Remove an icon you set (asks first); a start.gg event gets start.gg's back",
        "params": [autocomplete_handlers.IMAGE_EVENT_PARAM],
    },
    "remove-banner": {
        "function": image_commands.remove_banner,
        "description": "Remove a banner you set (asks first); a start.gg event gets start.gg's back",
        "params": [autocomplete_handlers.IMAGE_EVENT_PARAM],
    },
}

image_button_mapping: CustomIdMapping = {
    image_helper.REMOVE_IMAGE_BUTTON: image_commands.confirm_image_remove,
}
