from commands.models.command_mapping import CommandMapping, CustomIdMapping

# Command self-discovery: each group under commands/<group>/ exposes its
# CommandMapping in mapping.py; merge it in here. bot.py dispatches from this
# dict and scripts/register_commands.py registers every entry with Discord.
# One group per line, trailing commas, so adding or deleting a group is one line.
from commands.event.mapping import event_commands_mapping, event_modal_mapping, event_button_mapping
from commands.help.mapping import help_commands_mapping
from commands.image.mapping import image_commands_mapping, image_button_mapping

command_map: CommandMapping = {
    **event_commands_mapping,
    **help_commands_mapping,
    **image_commands_mapping,
}

# Modal submits and button presses, merged the same way and dispatched by
# bot.py on their custom_id prefix. Nothing here is registered with Discord.
modal_map: CustomIdMapping = {
    **event_modal_mapping,
}

button_map: CustomIdMapping = {
    **event_button_mapping,
    **image_button_mapping,
}
