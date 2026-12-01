import commands.help.help_commands as help_commands
from commands.models.command_mapping import CommandMapping

help_commands_mapping: CommandMapping = {
    "help": {
        "function": help_commands.show_help,
        "description": "What each Teatime command does",
        "params": [],
    },
}
