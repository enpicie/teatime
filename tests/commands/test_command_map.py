"""Guards on the merged command map — the same dict scripts/register_commands.py
sends to Discord, so these catch registration failures before a deploy does."""
import re
import unittest

from discord import AppCommandOptionType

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

    def test_the_commands_are_the_event_commands_and_help(self):
        self.assertEqual(
            set(command_map.command_map),
            {"event-add", "event-edit", "event-remove", "event-list", "help"},
        )

    def test_organizer_is_an_optional_user_option_on_add_and_edit(self):
        for name in ("event-add", "event-edit"):
            options = {p.name: p.to_dict() for p in command_map.command_map[name]["params"]}
            with self.subTest(command=name):
                self.assertNotIn("host", options)
                organizer = options["organizer"]
                self.assertEqual((organizer["type"], organizer["required"]), (AppCommandOptionType.user.value, False))
                self.assertIn("required for online series", organizer["description"])
                self.assertIn("optional for online events", organizer["description"])

    def test_add_requires_name_type_game_and_region_and_edit_requires_only_the_event(self):
        required = {name: [p.name for p in command_map.command_map[name]["params"] if p.required]
                    for name in ("event-add", "event-edit")}
        self.assertEqual(required, {"event-add": ["name", "type", "game", "region"], "event-edit": ["event"]})
        for name in ("event-add", "event-edit"):
            options = [p.name for p in command_map.command_map[name]["params"]]
            with self.subTest(command=name):
                self.assertTrue({"name", "type", "game", "region", "organizer", "timezone"} <= set(options))

    def test_the_choices_are_the_designs(self):
        options = {p.name: p.to_dict() for p in command_map.command_map["event-add"]["params"]}
        choices = {name: [(c["name"], c["value"]) for c in options[name]["choices"]] for name in ("type", "game")}
        self.assertEqual(choices["type"], [("Online series", "online-series"), ("Online event", "online"),
                                           ("Major", "major"), ("Regional", "regional")])
        self.assertEqual(choices["game"], [("Actress Again Current Code", "aacc"), ("Type Lumina", "lumina"),
                                           ("Both", "both")])
        self.assertEqual(len(options["timezone"]["choices"]), 21)
        for choice in options["timezone"]["choices"]:
            self.assertLessEqual(len(choice["value"]), _DISCORD_DESCRIPTION_MAX)

    def test_help_takes_no_options(self):
        self.assertEqual(command_map.command_map["help"]["params"], [])


if __name__ == "__main__":
    unittest.main()
