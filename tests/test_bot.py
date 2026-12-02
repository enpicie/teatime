import unittest
from unittest.mock import Mock, patch

import bot
import commands.command_map as command_map
import utils.bot_messages as bot_messages
import worker_messages
from commands.models.discord_event import DiscordEvent
from commands.models.response_message import ResponseMessage


def _make_command_body(command_name="fake-command"):
    return {
        "type": 2,
        "guild_id": "123456789012345678",
        "channel_id": "222333444555666777",
        "data": {"name": command_name},
        "member": {"user": {"id": "111222333444555666", "username": "TestUser"}},
    }


class TestProcessBotCommand(unittest.TestCase):
    def _patch_command_map(self, mapping):
        patcher = patch.dict(command_map.command_map, mapping, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_dispatches_to_mapped_command_and_returns_response_dict(self):
        fake_command = Mock(return_value=ResponseMessage(content="fake command ran"))
        self._patch_command_map({"fake-command": {"function": fake_command, "params": []}})
        aws_services = Mock()

        response = bot.process_bot_command(_make_command_body("fake-command"), aws_services)

        fake_command.assert_called_once()
        called_event, called_services = fake_command.call_args.args
        self.assertIsInstance(called_event, DiscordEvent)
        self.assertIs(called_services, aws_services)
        self.assertEqual(response["data"]["content"], "fake command ran")
        self.assertEqual(response["type"], 4)

    def test_a_command_teatime_no_longer_has_gets_its_own_reply(self):
        # Registration never deletes a command at Discord, so one removed here can still arrive.
        self._patch_command_map({})
        response = bot.process_bot_command(_make_command_body("not-a-command"), Mock())
        self.assertEqual((response["type"], response["data"]["content"]), (4, bot_messages.UNKNOWN_COMMAND))
        self.assertEqual(response["data"]["flags"] & 64, 64)

    def test_body_without_data_field_raises_key_error(self):
        with self.assertRaises(KeyError):
            bot.process_bot_command({"type": 2}, Mock())

    def test_command_raising_value_error_returns_its_message_as_response(self):
        fake_command = Mock(side_effect=ValueError("user-facing validation problem"))
        self._patch_command_map({"fake-command": {"function": fake_command, "params": []}})

        response = bot.process_bot_command(_make_command_body("fake-command"), Mock())

        self.assertEqual(response["data"]["content"], "user-facing validation problem")

    def test_command_raising_unexpected_error_returns_generic_error_response(self):
        fake_command = Mock(side_effect=RuntimeError("internal kaboom"))
        self._patch_command_map({"fake-command": {"function": fake_command, "params": []}})

        response = bot.process_bot_command(_make_command_body("fake-command"), Mock())

        self.assertEqual(response["type"], 4)
        self.assertTrue(response["data"]["content"])
        self.assertNotIn("internal kaboom", response["data"]["content"])

    def test_command_returning_none_raises_runtime_error(self):
        fake_command = Mock(return_value=None)
        self._patch_command_map({"fake-command": {"function": fake_command, "params": []}})

        with self.assertRaises(RuntimeError) as ctx:
            bot.process_bot_command(_make_command_body("fake-command"), Mock())
        self.assertIn("did not return a message", str(ctx.exception))

    def test_unknown_option_is_refused_without_running_the_command(self):
        fake_command = Mock(return_value=ResponseMessage(content="ran"))
        self._patch_command_map({"fake-command": {"function": fake_command, "params": []}})
        body = _make_command_body("fake-command")
        body["data"]["options"] = [{"name": "surprise", "type": 3, "value": "x"}]

        response = bot.process_bot_command(body, Mock())

        fake_command.assert_not_called()
        self.assertEqual(response["data"]["content"], bot_messages.UNKNOWN_OPTION)


def _make_custom_id_body(custom_id, interaction_type):
    body = _make_command_body()
    body["type"] = interaction_type
    body["data"] = {"custom_id": custom_id}
    return body


class TestProcessCustomId(unittest.TestCase):
    def _patch(self, name, mapping):
        patcher = patch.dict(getattr(command_map, name), mapping, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_button_dispatches_on_the_custom_id_prefix(self):
        handler = Mock(return_value=ResponseMessage(content="pressed"))
        self._patch("button_map", {"thing-press": handler})
        response = bot.process_component(_make_custom_id_body("thing-press|a|b", 3), Mock())
        handler.assert_called_once()
        self.assertEqual(response["data"]["content"], "pressed")

    def test_modal_dispatches_on_the_custom_id_prefix(self):
        handler = Mock(return_value=ResponseMessage(content="submitted"))
        self._patch("modal_map", {"thing-form": handler})
        response = bot.process_modal_submit(_make_custom_id_body("thing-form", 5), Mock())
        handler.assert_called_once()
        self.assertEqual(response["data"]["content"], "submitted")

    def test_buttons_and_modals_do_not_share_handlers(self):
        handler = Mock(return_value=ResponseMessage(content="submitted"))
        self._patch("modal_map", {"thing-form": handler})
        self._patch("button_map", {})
        response = bot.process_component(_make_custom_id_body("thing-form", 3), Mock())
        handler.assert_not_called()
        self.assertEqual(response["data"]["content"], bot_messages.STALE_INTERACTION)

    def test_handler_errors_are_handled_like_command_errors(self):
        self._patch("button_map", {"thing-press": Mock(side_effect=ValueError("shown to user"))})
        response = bot.process_component(_make_custom_id_body("thing-press", 3), Mock())
        self.assertEqual(response["data"]["content"], "shown to user")
        self._patch("button_map", {"thing-press": Mock(side_effect=RuntimeError("internal"))})
        response = bot.process_component(_make_custom_id_body("thing-press", 3), Mock())
        self.assertEqual(response["data"]["content"], bot_messages.GENERAL_ERROR)


if __name__ == "__main__":
    unittest.main()


class TestWhoToAsk(unittest.TestCase):
    def test_messages_name_the_contact_by_handle_and_never_by_first_name(self):
        """The bot and the worker name one contact, as a Discord handle in
        inline code (so it pings nobody), in every message that says who to ask."""
        self.assertEqual(bot_messages.CONTACT, "`@enpicie`")
        self.assertEqual(worker_messages.CONTACT, bot_messages.CONTACT)
        for message in (bot_messages.NOT_SET_UP, bot_messages.REQUIRE_ORGANIZER_ROLE,
                        worker_messages.STARTGG_NOT_SET_UP):
            self.assertIn("`@enpicie`", message)
        for module in (bot_messages, worker_messages):
            for name, value in vars(module).items():
                if isinstance(value, str) and not name.startswith("_"):
                    self.assertNotIn("Noah", value, name)

