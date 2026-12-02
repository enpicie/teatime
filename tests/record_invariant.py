"""The record invariant (docs/events-design.md, section 2.7): what every record
the bot or its worker writes carries. Shared by the bot's and the worker's
tests; a test may import from src/ (only the jobs themselves can't)."""
import re
import unittest

import commands.event.event_helper as event_helper

UTC_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
LEGACY_FIELDS = ("organizer_id", "host_discord_id", "host_name")


def assert_clean(test: unittest.TestCase, item: dict):
    pair = (item.get("kind"), item.get("type"))
    test.assertIn(pair, event_helper.TYPE_LABELS, item)
    test.assertRegex(item["event_id"], r"^[a-z0-9]{6}$")
    test.assertEqual(item["PK"], f"ORG#{item['owner_id']}")
    test.assertEqual(item["SK"], f"EVENT#{item['event_id']}")
    test.assertRegex(item["organizer_discord_id"], r"^\d{17,20}$")
    test.assertEqual(item["owner_id"], f"d{item['organizer_discord_id']}")
    test.assertTrue(0 < len(item["organizer_name"]) <= 80)
    test.assertIn(item["games"], (["aacc"], ["lumina"], ["aacc", "lumina"]))
    test.assertIn(item["region"], event_helper.REGIONS)
    test.assertTrue(0 < len(item["name"]) <= 80)
    for key in ("created_at", "updated_at"):
        test.assertRegex(item[key], UTC_TIME)
    for key in LEGACY_FIELDS:
        test.assertNotIn(key, item)
    test.assertNotIn("", item.values())
    for key in ("event_url", "community_url"):
        if key in item:
            test.assertEqual(event_helper.check_link(item[key]), (item[key], None))
    for key in ("icon_url", "banner_url"):
        if key in item:
            test.assertTrue(item[key].startswith("https://images.start.gg/"), item[key])
    if pair[0] == "series":
        test.assertTrue(item["frequency"])
        test.assertNotIn("start_at", item)
    else:
        test.assertNotIn("frequency", item)
        test.assertEqual("start_at" in item, "end_at" in item)
        if "start_at" in item:
            test.assertRegex(item["start_at"], UTC_TIME)
            test.assertGreaterEqual(item["end_at"], item["start_at"])
    # What only start.gg writes: a series' current edition's dates, together,
    # and when start.gg was last read; neither without a start.gg link.
    test.assertEqual("current_start_at" in item, "current_end_at" in item)
    if "current_start_at" in item:
        test.assertEqual(pair[0], "series")
        test.assertRegex(item["current_start_at"], UTC_TIME)
        test.assertGreaterEqual(item["current_end_at"], item["current_start_at"])
    if "synced_at" in item:
        test.assertRegex(item["synced_at"], UTC_TIME)
    if not event_helper.has_startgg_link(item.get("event_url")):
        for key in ("current_start_at", "current_end_at", "synced_at"):
            test.assertNotIn(key, item)
    if pair == ("standalone", "online"):
        test.assertNotIn("community_url", item)
        test.assertIn(item["timezone"], event_helper.TIMEZONES)
    else:
        test.assertNotIn("timezone", item)
