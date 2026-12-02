"""/help through bot.py: its text, privately, for anyone who can run it."""
import unittest
from unittest.mock import patch

import bot
import constants
from enums import DiscordCallbackType

# The text proposed in docs/events-design.md, section 3.2; Noah approves wording on sight before release.
APPROVED = (
    "**Teatime** keeps Melty Blood events (Actress Again Current Code and Type Lumina) for event pages.\n"
    "\n"
    "`/event-add name type game region [organizer] [timezone]` — Add an event. A form opens for the details. "
    "Online series need an organizer.\n"
    "`/event-edit event [name] [type] [game] [region] [organizer] [timezone]` — Change one of your events. "
    "Its form opens, filled in.\n"
    "`/event-remove event` — Remove one of your events.\n"
    "`/event-list` — List your events.\n"
    "\n"
    "Only you can see Teatime's replies."
)


def _help_body(dm: bool) -> dict:
    body = {"type": 2, "channel_id": "400000000000000004", "data": {"name": "help", "options": []},
            "application_id": "1577053139000102973", "token": "interaction-token"}
    user = {"id": "200000000000000002", "username": "someone"}
    if dm:
        body["user"] = user
    else:
        body["guild_id"] = "500000000000000005"
        body["member"] = {"user": user, "roles": [], "permissions": "0"}
    return body


class TestHelp(unittest.TestCase):
    def test_help_prints_the_approved_text_privately_to_anyone_who_can_run_it(self):
        # No role, and Teatime not even set up: every event command would refuse.
        # No AWS services either, so /help can read or change nothing.
        with patch.object(constants, "ORGANIZER_ROLE_ID", None), patch.object(constants, "ADMIN_DISCORD_IDS", None):
            for dm in (False, True):
                with self.subTest(dm=dm):
                    response = bot.process_bot_command(_help_body(dm), None)
                    self.assertEqual(response["type"], DiscordCallbackType.MESSAGE_WITH_SOURCE)
                    self.assertEqual(response["data"]["content"], APPROVED)
                    self.assertEqual(response["data"]["flags"] & 64, 64)
                    self.assertEqual(response["data"]["allowed_mentions"], {"parse": []})


if __name__ == "__main__":
    unittest.main()
