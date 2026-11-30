"""Guards on the merged command map — the same dict scripts/register_commands.py
sends to Discord, so these catch registration failures before a deploy does."""
import re
import unittest

import commands.command_map as command_map
import constants

# https://discord.com/developers/docs/interactions/application-commands#application-command-object-application-command-naming
_COMMAND_NAME_PATTERN = re.compile(r"^[-_\w]{1,32}$")
_DISCORD_DESCRIPTION_MAX = 100
_DISCORD_MAX_CHOICES = 25


class TestCommandMap(unittest.TestCase):
    def test_every_name_is_a_valid_lowercase_discord_command_name(self):
        for name in command_map.command_map:
            with self.subTest(command=name):
                self.assertRegex(name, _COMMAND_NAME_PATTERN)
                self.assertEqual(name, name.lower())

    def test_every_entry_has_a_callable_and_a_description_within_discords_limit(self):
        for name, entry in command_map.command_map.items():
            with self.subTest(command=name):
                self.assertTrue(callable(entry["function"]))
                self.assertTrue(entry["description"])
                self.assertLessEqual(len(entry["description"]), _DISCORD_DESCRIPTION_MAX)

    def test_every_param_description_is_within_discords_limit(self):
        for name, entry in command_map.command_map.items():
            for param in entry["params"]:
                with self.subTest(command=name, param=param.name):
                    self.assertLessEqual(len(param.description), _DISCORD_DESCRIPTION_MAX)

    def test_autocomplete_params_have_a_handler(self):
        # bot.process_input_autocomplete raises at runtime if a param is flagged
        # autocomplete but has no handler; catch it here instead.
        for name, entry in command_map.command_map.items():
            for param in entry["params"]:
                if param.autocomplete:
                    with self.subTest(command=name, param=param.name):
                        self.assertIsNotNone(param.autocomplete_handler)

    def test_required_params_come_before_optional_ones(self):
        # Discord rejects registration otherwise.
        for name, entry in command_map.command_map.items():
            required_flags = [p.required for p in entry["params"]]
            with self.subTest(command=name):
                self.assertEqual(required_flags, sorted(required_flags, reverse=True))

    def test_every_param_name_is_valid_and_choices_fit_discords_limits(self):
        for name, entry in command_map.command_map.items():
            for param in entry["params"]:
                with self.subTest(command=name, param=param.name):
                    self.assertRegex(param.name, _COMMAND_NAME_PATTERN)
                    self.assertEqual(param.name, param.name.lower())
                    self.assertLessEqual(len(param.choices or []), _DISCORD_MAX_CHOICES)
                    for choice in param.choices or []:
                        self.assertLessEqual(len(choice.name), _DISCORD_DESCRIPTION_MAX)

    def test_at_most_25_options_per_command(self):
        for name, entry in command_map.command_map.items():
            with self.subTest(command=name):
                self.assertLessEqual(len(entry["params"]), _DISCORD_MAX_CHOICES)

    def test_every_button_and_modal_handler_is_callable_and_prefixes_are_unique(self):
        self.assertFalse(set(command_map.button_map) & set(command_map.modal_map))
        for prefix, handler in {**command_map.button_map, **command_map.modal_map}.items():
            with self.subTest(prefix=prefix):
                self.assertTrue(callable(handler))
                self.assertNotIn(constants.CUSTOM_ID_SEPARATOR, prefix)

    def test_the_event_commands_are_registered_and_note_is_gone(self):
        self.assertEqual(
            set(command_map.command_map),
            {"ping", "event-add-series", "event-add-major", "event-edit", "event-remove", "event-list"},
        )


if __name__ == "__main__":
    unittest.main()
