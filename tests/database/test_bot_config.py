"""CONFIG is edited by hand in the console, so it is read leniently."""
import unittest
from decimal import Decimal

from database.models.bot_config import BotConfig


class TestBotConfig(unittest.TestCase):
    def test_strings_and_a_list(self):
        config = BotConfig.from_dynamodb({"organizer_role_id": "555", "admin_discord_ids": ["900", "901"]})
        self.assertEqual((config.organizer_role_id, config.admin_discord_ids), ("555", ["900", "901"]))

    def test_numbers_a_set_or_a_single_id(self):
        config = BotConfig.from_dynamodb({"organizer_role_id": Decimal("555"), "admin_discord_ids": {Decimal("900")}})
        self.assertEqual((config.organizer_role_id, config.admin_discord_ids), ("555", ["900"]))
        self.assertEqual(BotConfig.from_dynamodb({"admin_discord_ids": "900"}).admin_discord_ids, ["900"])

    def test_missing_or_odd_values_read_as_unset(self):
        config = BotConfig.from_dynamodb({})
        self.assertEqual((config.organizer_role_id, config.admin_discord_ids), (None, []))
        config = BotConfig.from_dynamodb({"organizer_role_id": True, "admin_discord_ids": [None, "", {"a": 1}]})
        self.assertEqual((config.organizer_role_id, config.admin_discord_ids), (None, []))


if __name__ == "__main__":
    unittest.main()
