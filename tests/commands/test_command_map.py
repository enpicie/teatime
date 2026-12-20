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

    def test_the_commands_are_the_approved_set(self):
        self.assertEqual(
            set(command_map.command_map),
            {"series-add", "series-edit", "event-add", "event-edit", "event-remove", "help",
             "set-icon", "set-banner", "remove-icon", "remove-banner"},
        )

    def test_each_commands_options_and_choices(self):
        def options(name):
            return [p.to_dict() for p in command_map.command_map[name]["params"]]

        def shape(name):
            return [(o["name"], o["required"], o.get("autocomplete", False),
                     [c["value"] for c in o.get("choices", [])]) for o in options(name)]

        regions = ["north-america", "latam-north", "south-america", "emea", "asia", "oce"]
        games = ["aacc", "lumina", "both"]
        self.assertEqual(shape("series-add"), [("name", True, False, []), ("game", True, False, games),
                                               ("region", True, False, regions)])
        self.assertEqual(shape("event-add"), [("name", True, False, []), ("type", True, False, ["online", "major", "regional"]),
                                              ("game", True, False, games), ("region", True, False, regions)])
        self.assertEqual(shape("series-edit"), [("series", True, True, [])])
        for name in ("event-edit", "event-remove"):
            self.assertEqual(shape(name), [("event", True, True, [])])
        for name in ("series-add", "event-add"):
            [name_option] = [o for o in options(name) if o["name"] == "name"]
            self.assertEqual((name_option["min_length"], name_option["max_length"]), (1, 80))
        add = {o["name"]: o for o in options("event-add")}
        self.assertEqual([c["name"] for c in add["type"]["choices"]], ["Online", "Major", "Regional"])
        self.assertEqual([c["name"] for c in add["game"]["choices"]], ["Actress Again Current Code", "Type Lumina", "Both"])

    def test_the_image_commands_exactly_as_registered(self):
        event = {"name": "event", "description": "The series or event; pick it from the list as you type its name",
                 "type": 3, "required": True, "autocomplete": True}
        def image(description):
            return {"name": "image", "description": description, "type": 11, "required": True,
                    "file_types": [".png", ".jpg", ".jpeg", ".webp"]}
        expected = {
            "set-icon": ("Set an event's icon: a square PNG, JPEG or WebP image, up to 2 MB",
                         [event, image("A square PNG, JPEG or WebP image, up to 2 MB; an animation keeps its first frame")]),
            "set-banner": ("Set an event's banner: a PNG, JPEG or WebP image, up to 5 MB",
                           [event, image("A PNG, JPEG or WebP image, up to 5 MB; an animation keeps its first frame")]),
            "remove-icon": ("Remove an icon you set (asks first); a start.gg event gets start.gg's back", [event]),
            "remove-banner": ("Remove a banner you set (asks first); a start.gg event gets start.gg's back", [event]),
        }
        for name, (description, params) in expected.items():
            with self.subTest(command=name):
                entry = command_map.command_map[name]
                self.assertEqual(entry["description"], description)
                self.assertEqual([p.to_dict() for p in entry["params"]], params)
        # An attachment option never carries `autocomplete`; at most 10 file types.
        self.assertLessEqual(len(image("")["file_types"]), 10)

    def test_no_command_takes_an_organizer_or_time_zone(self):
        for name, entry in command_map.command_map.items():
            with self.subTest(command=name):
                self.assertFalse({"organizer", "timezone"} & {p.name for p in entry["params"]})

    def test_help_takes_no_options(self):
        self.assertEqual(command_map.command_map["help"]["params"], [])


if __name__ == "__main__":
    unittest.main()
