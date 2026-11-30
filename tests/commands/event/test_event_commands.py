"""The event commands, modals and buttons, driven through bot.py against a
moto-backed table, so dispatch, the access layers and the bad-path defaults
are exercised the way Discord would reach them."""
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import boto3
from moto import mock_aws

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")

import bot
import commands.event.event_commands as event_commands
import utils.bot_messages as bot_messages
from enums import DiscordCallbackType

ROLE_ID = "555000000000000000"
ORGANIZER = "100000000000000001"
OTHER = "200000000000000002"
ADMIN = "900000000000000009"
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

SERIES_OPTIONS = {"region": "north-america", "date": "2026-12-07", "time": "20:00",
                  "timezone": "America/New_York", "every": "week"}
DETAILS = {"name": "Melty Mondays", "host": "Melty NA", "about": "Weekly netplay bracket, all levels welcome.",
           "register_url": "https://www.start.gg/tournament/melty-mondays",
           "community_url": "https://discord.gg/example"}


def _member(user_id: str, roles):
    return {"member": {"user": {"id": user_id, "username": f"user{user_id[-2:]}"}, "roles": roles, "permissions": "0"}}


def _body(user_id: str, data: dict, interaction_type: int, roles=None, dm=False) -> dict:
    body = {"type": interaction_type, "channel_id": "300000000000000003", "data": data}
    if dm:
        body["user"] = {"id": user_id, "username": "dmuser"}
    else:
        body["guild_id"] = "400000000000000004"
        body.update(_member(user_id, [ROLE_ID] if roles is None else roles))
    return body


def command(name: str, options: dict, user_id=ORGANIZER, roles=None, dm=False) -> dict:
    data = {"name": name, "options": [{"name": k, "type": 3, "value": v} for k, v in options.items()]}
    return _body(user_id, data, 2, roles, dm)


def modal_submit(custom_id: str, values: dict, user_id=ORGANIZER, roles=None) -> dict:
    data = {"custom_id": custom_id, "components": [
        {"type": 1, "components": [{"type": 4, "custom_id": k, "value": v}]} for k, v in values.items()
    ]}
    return _body(user_id, data, 5, roles)


def button(custom_id: str, user_id=ORGANIZER, roles=None) -> dict:
    return _body(user_id, {"custom_id": custom_id, "component_type": 2}, 3, roles)


def autocomplete(name: str, focused: str, typed: str, user_id=ORGANIZER, roles=None) -> dict:
    data = {"name": name, "options": [{"name": focused, "type": 3, "value": typed, "focused": True}]}
    return _body(user_id, data, 4, roles)


class _AWSServices:
    def __init__(self, table):
        self.dynamodb_table = table


class EventTestCase(unittest.TestCase):
    def setUp(self):
        # Started here, not as a class decorator: the decorator wraps each
        # public helper on its own and stops the mock when the helper returns.
        aws_mock = mock_aws()
        aws_mock.start()
        self.addCleanup(aws_mock.stop)
        dynamodb = boto3.resource("dynamodb", region_name="us-east-1")
        # Mirrors terraform/infra/dynamodb.tf key schema.
        self.table = dynamodb.create_table(
            TableName="test-table",
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"}, {"AttributeName": "SK", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        self.aws = _AWSServices(self.table)
        self.set_config({"organizer_role_id": ROLE_ID, "admin_discord_ids": [ADMIN]})
        now_patcher = patch.object(event_commands, "_now", return_value=NOW)
        now_patcher.start()
        self.addCleanup(now_patcher.stop)

    def set_config(self, fields):
        self.table.put_item(Item={"PK": "CONFIG", "SK": "CONFIG", **fields})

    def run_command(self, name, options, **kwargs):
        return bot.process_bot_command(command(name, options, **kwargs), self.aws)

    def submit(self, custom_id, values, **kwargs):
        return bot.process_modal_submit(modal_submit(custom_id, values, **kwargs), self.aws)

    def press(self, custom_id, **kwargs):
        return bot.process_component(button(custom_id, **kwargs), self.aws)

    def events(self):
        items = self.table.scan()["Items"]
        return [i for i in items if i["SK"].startswith("EVENT#")]

    def items(self):
        return sorted((i["PK"], i["SK"], tuple(sorted(i.items()))) for i in self.table.scan()["Items"])

    def add_series(self, user_id=ORGANIZER, details=None, options=None):
        modal = self.run_command("event-add-series", options or SERIES_OPTIONS, user_id=user_id)
        self.assertEqual(modal["type"], DiscordCallbackType.MODAL, modal)
        return self.submit(modal["data"]["custom_id"], details or DETAILS, user_id=user_id)

    def add_major(self, user_id=ORGANIZER, name="Evo Japan", options=None):
        modal = self.run_command("event-add-major", options or {"region": "asia", "date": "2026-12-12", "end": "2026-12-13"}, user_id=user_id)
        self.assertEqual(modal["type"], DiscordCallbackType.MODAL, modal)
        return self.submit(modal["data"]["custom_id"], {"name": name, "host": "Evo"}, user_id=user_id)

    def ref(self, user_id=ORGANIZER, index=0):
        mine = sorted((e for e in self.events() if e["organizer_id"] == f"d{user_id}"), key=lambda e: e["name"])
        return f"d{user_id}|{mine[index]['event_id']}"

    def assert_private(self, response):
        self.assertEqual(response["data"]["flags"] & 64, 64)
        self.assertEqual(response["data"]["allowed_mentions"], {"parse": []})


class TestAddSeries(EventTestCase):
    def test_add_series_saves_the_design_record_and_replies_with_edit_details(self):
        response = self.add_series()

        self.assertEqual(response["type"], DiscordCallbackType.MESSAGE_WITH_SOURCE)
        self.assert_private(response)
        content = response["data"]["content"]
        self.assertIn("Saved: Melty Mondays (North America)", content)
        self.assertIn("Every Monday, 20:00 America/New_York. Next: Mon 7 Dec.", content)
        self.assertIn("https://<site>/events/", content)

        [saved] = self.events()
        self.assertEqual(saved["PK"], f"ORG#d{ORGANIZER}")
        self.assertEqual(saved["SK"], f"EVENT#{saved['event_id']}")
        self.assertRegex(saved["event_id"], r"^[a-z0-9]{6}$")
        expected = {"organizer_id": f"d{ORGANIZER}", "type": "series", **SERIES_OPTIONS, **DETAILS}
        self.assertEqual({k: saved[k] for k in expected}, expected)
        self.assertEqual(saved["created_at"], saved["updated_at"])
        self.assertNotIn("end", saved)

        [row] = response["data"]["components"]
        [edit_button] = row["components"]
        self.assertEqual(edit_button["label"], "Edit details")
        self.assertEqual(edit_button["custom_id"], f"event-details|d{ORGANIZER}|{saved['event_id']}")

    def test_first_add_creates_the_organizer_profile_once(self):
        self.add_series()
        self.add_series()
        profiles = [i for i in self.table.scan()["Items"] if i["SK"] == "PROFILE"]
        self.assertEqual(len(profiles), 1)
        self.assertEqual(profiles[0]["PK"], f"ORG#d{ORGANIZER}")
        self.assertEqual(profiles[0]["discord_user_id"], ORGANIZER)
        self.assertEqual(profiles[0]["organizer_id"], f"d{ORGANIZER}")

    def test_modal_prefills_host_from_last_event(self):
        self.add_series()
        modal = self.run_command("event-add-series", SERIES_OPTIONS)
        fields = {row["components"][0]["custom_id"]: row["components"][0] for row in modal["data"]["components"]}
        self.assertEqual(fields["host"]["value"], "Melty NA")
        self.assertNotIn("value", fields["name"])

    def test_bad_schedule_gets_a_private_reply_and_no_modal(self):
        cases = {
            "date": ("2026-13-01", "`date`"),
            "time": ("8pm", "`time`"),
            "timezone": ("Mars/Olympus", "time zone"),
            "region": ("moon", "region"),
            "every": ("daily", "repeats"),
        }
        for option, (value, expected) in cases.items():
            with self.subTest(option=option):
                response = self.run_command("event-add-series", {**SERIES_OPTIONS, option: value})
                self.assertEqual(response["type"], DiscordCallbackType.MESSAGE_WITH_SOURCE)
                self.assertIn(expected, response["data"]["content"])
                self.assert_private(response)
        self.assertEqual(self.events(), [])

    def test_timezone_is_saved_in_canonical_spelling(self):
        self.add_series(options={**SERIES_OPTIONS, "timezone": "america/new_york"})
        self.assertEqual(self.events()[0]["timezone"], "America/New_York")

    def test_bad_link_is_dropped_with_the_reason_and_the_rest_is_saved(self):
        response = self.add_series(details={**DETAILS, "register_url": "http://www.start.gg/t",
                                            "community_url": "https://evil.example/x"})
        content = response["data"]["content"]
        self.assertIn("I left out the registration link: it must start with `https://`.", content)
        self.assertIn("I left out the community link: `evil.example` isn't on the list", content)
        self.assertIn("components", response["data"])
        [saved] = self.events()
        self.assertNotIn("register_url", saved)
        self.assertNotIn("community_url", saved)
        self.assertEqual(saved["name"], "Melty Mondays")

    def test_over_cap_or_missing_required_field_saves_nothing(self):
        cases = {
            "name": ("x" * 81, "longer than 80"),
            "host": ("x" * 61, "longer than 60"),
            "about": ("x" * 501, "longer than 500"),
        }
        for field, (value, expected) in cases.items():
            with self.subTest(field=field):
                response = self.add_series(details={**DETAILS, field: value})
                self.assertIn(expected, response["data"]["content"])
        response = self.add_series(details={**DETAILS, "name": "   "})
        self.assertIn("Event name is required", response["data"]["content"])
        self.assertEqual(self.events(), [])

    def test_text_is_stored_as_plain_text(self):
        self.add_series(details={**DETAILS, "name": "Melty​  \x07Mondays\n", "about": "line one\nline two\x00"})
        [saved] = self.events()
        self.assertEqual(saved["name"], "Melty Mondays")
        self.assertEqual(saved["about"], "line one\nline two")

    def test_reply_pings_nobody(self):
        response = self.add_series(details={**DETAILS, "name": "@everyone night"})
        self.assertEqual(response["data"]["allowed_mentions"], {"parse": []})

    def test_edited_custom_id_on_submit_is_checked_again(self):
        response = self.submit("event-new-series|north-america|2026-12-07|25:00|America/New_York|week", DETAILS)
        self.assertIn("`time`", response["data"]["content"])
        response = self.submit("event-new-series|north-america|2026-12-07", DETAILS)
        self.assertEqual(response["data"]["content"], bot_messages.STALE_INTERACTION)
        self.assertEqual(self.events(), [])


class TestAddMajor(EventTestCase):
    def test_add_major_saves_dates_and_replies(self):
        response = self.add_major()
        self.assertIn("Saved: Evo Japan (Asia)", response["data"]["content"])
        self.assertIn("Sat 12 Dec 2026 to Sun 13 Dec 2026.", response["data"]["content"])
        [saved] = self.events()
        self.assertEqual((saved["type"], saved["date"], saved["end"]), ("major", "2026-12-12", "2026-12-13"))
        for series_field in ("time", "timezone", "every"):
            self.assertNotIn(series_field, saved)

    def test_one_day_major_has_no_end(self):
        self.add_major(options={"region": "emea", "date": "2026-12-12"})
        self.assertNotIn("end", self.events()[0])

    def test_end_before_date_is_refused_without_a_modal(self):
        response = self.run_command("event-add-major", {"region": "asia", "date": "2026-12-12", "end": "2026-12-11"})
        self.assertIn("can't be before", response["data"]["content"])
        self.assertEqual(self.events(), [])


class TestAccess(EventTestCase):
    def test_no_config_refuses_everyone_including_admins(self):
        self.table.delete_item(Key={"PK": "CONFIG", "SK": "CONFIG"})
        for user_id in (ORGANIZER, ADMIN):
            with self.subTest(user=user_id):
                response = self.run_command("event-add-series", SERIES_OPTIONS, user_id=user_id)
                self.assertEqual(response["data"]["content"], bot_messages.NOT_SET_UP)

    def test_caller_without_the_role_is_refused_everywhere(self):
        self.add_series()
        ref = self.ref()
        before = self.items()
        refusals = [
            self.run_command("event-add-series", SERIES_OPTIONS, user_id=OTHER, roles=[]),
            self.run_command("event-list", {}, user_id=OTHER, roles=["111"]),
            self.run_command("event-edit", {"event": ref}, user_id=OTHER, roles=[]),
            self.submit("event-new-series|north-america|2026-12-07|20:00|America/New_York|week", DETAILS, user_id=OTHER, roles=[]),
            self.press(f"event-remove|{ref}", user_id=OTHER, roles=[]),
        ]
        for response in refusals:
            self.assertEqual(response["data"]["content"], bot_messages.REQUIRE_ORGANIZER_ROLE)
        self.assertEqual(self.items(), before)

    def test_role_unset_in_config_lets_only_admins_in(self):
        self.set_config({"admin_discord_ids": [ADMIN]})
        refused = self.run_command("event-list", {})
        self.assertEqual(refused["data"]["content"], bot_messages.REQUIRE_ORGANIZER_ROLE)
        allowed = self.run_command("event-list", {}, user_id=ADMIN, roles=[])
        self.assertEqual(allowed["data"]["content"], bot_messages.NO_EVENTS)

    def test_dm_is_refused_even_for_an_admin(self):
        response = self.run_command("event-list", {}, user_id=ADMIN, dm=True)
        self.assertEqual(response["data"]["content"], bot_messages.REQUIRE_ORGANIZER_ROLE)

    def test_admin_passes_without_the_role(self):
        response = self.add_series(user_id=ADMIN)
        self.assertIn("Saved", response["data"]["content"])

    def test_config_written_by_hand_as_numbers_or_a_single_id_still_works(self):
        self.set_config({"organizer_role_id": int(ROLE_ID), "admin_discord_ids": ADMIN})
        self.assertIn("Saved", self.add_series()["data"]["content"])
        self.assertEqual(self.run_command("event-list", {}, user_id=ADMIN, roles=[])["data"]["content"], bot_messages.NO_EVENTS)

    def test_pick_list_shows_only_the_callers_events(self):
        self.add_series()
        self.add_series(user_id=OTHER, details={**DETAILS, "name": "Other Fridays"})
        response = bot.process_input_autocomplete(autocomplete("event-edit", "event", ""), self.aws)
        names = [c["name"] for c in response["data"]["choices"]]
        self.assertEqual(names, ["Melty Mondays (North America, Series)"])
        self.assertEqual(response["data"]["choices"][0]["value"], self.ref())

    def test_admin_pick_list_shows_every_event(self):
        self.add_series()
        self.add_series(user_id=OTHER, details={**DETAILS, "name": "Other Fridays"})
        response = bot.process_input_autocomplete(autocomplete("event-edit", "event", "", user_id=ADMIN, roles=[]), self.aws)
        self.assertEqual(len(response["data"]["choices"]), 2)

    def test_pick_list_is_empty_for_a_caller_without_the_role(self):
        self.add_series()
        response = bot.process_input_autocomplete(autocomplete("event-edit", "event", "", roles=[]), self.aws)
        self.assertEqual(response["data"]["choices"], [])

    def test_someone_elses_event_cannot_be_edited_removed_or_opened(self):
        self.add_series(user_id=OTHER)
        theirs = self.ref(user_id=OTHER)
        before = self.items()
        attempts = [
            self.run_command("event-edit", {"event": theirs}),
            self.run_command("event-edit", {"event": theirs, "region": "asia"}),
            self.run_command("event-remove", {"event": theirs}),
            self.submit(f"event-save|{theirs}", {**DETAILS, "name": "Hijacked"}),
            self.press(f"event-details|{theirs}"),
            self.press(f"event-remove|{theirs}"),
        ]
        for response in attempts:
            self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.items(), before)

    def test_admin_can_edit_and_remove_anyones_event(self):
        self.add_series(user_id=OTHER)
        theirs = self.ref(user_id=OTHER)
        response = self.submit(f"event-save|{theirs}", {**DETAILS, "name": "Renamed"}, user_id=ADMIN, roles=[])
        self.assertIn("Saved: Renamed", response["data"]["content"])
        self.assertEqual(self.events()[0]["PK"], f"ORG#d{OTHER}")
        response = self.press(f"event-remove|{theirs}", user_id=ADMIN, roles=[])
        self.assertEqual(response["data"]["content"], "Removed Renamed.")
        self.assertEqual(self.events(), [])


class TestEdit(EventTestCase):
    def test_edit_with_only_the_event_opens_the_prefilled_modal(self):
        self.add_series()
        response = self.run_command("event-edit", {"event": self.ref()})
        self.assertEqual(response["type"], DiscordCallbackType.MODAL)
        self.assertEqual(response["data"]["title"], "Edit series")
        self.assertEqual(response["data"]["custom_id"], f"event-save|{self.ref()}")
        values = {row["components"][0]["custom_id"]: row["components"][0].get("value") for row in response["data"]["components"]}
        self.assertEqual(values, DETAILS)

    def test_edit_modal_submit_replaces_the_text_fields(self):
        self.add_series()
        created = self.events()[0]["created_at"]
        response = self.submit(f"event-save|{self.ref()}", {"name": "Melty Tuesdays", "host": "Melty NA",
                                                           "about": "", "register_url": "", "community_url": ""})
        self.assertIn("Saved: Melty Tuesdays", response["data"]["content"])
        [saved] = self.events()
        self.assertEqual(saved["name"], "Melty Tuesdays")
        for cleared in ("about", "register_url", "community_url"):
            self.assertNotIn(cleared, saved)
        self.assertEqual(saved["created_at"], created)
        self.assertEqual(saved["time"], "20:00")

    def test_schedule_options_save_at_once_with_the_edit_details_button(self):
        self.add_series()
        response = self.run_command("event-edit", {"event": self.ref(), "time": "21:30", "every": "month-last"})
        self.assertEqual(response["type"], DiscordCallbackType.MESSAGE_WITH_SOURCE)
        self.assertIn("The last Monday of each month, 21:30 America/New_York", response["data"]["content"])
        self.assertEqual(response["data"]["components"][0]["components"][0]["label"], "Edit details")
        [saved] = self.events()
        self.assertEqual((saved["time"], saved["every"], saved["name"]), ("21:30", "month-last", "Melty Mondays"))

    def test_bad_schedule_edit_changes_nothing(self):
        self.add_series()
        before = self.items()
        for options in ({"date": "07/12/2026"}, {"timezone": "EST5"}, {"region": "moon"}, {"end": "2026-12-08"}):
            with self.subTest(options=options):
                response = self.run_command("event-edit", {"event": self.ref(), **options})
                self.assertNotIn("Saved", response["data"]["content"])
        self.assertEqual(self.items(), before)

    def test_series_options_on_a_major_change_nothing(self):
        self.add_major()
        before = self.items()
        response = self.run_command("event-edit", {"event": self.ref(), "time": "20:00"})
        self.assertIn("doesn't apply to a major", response["data"]["content"])
        response = self.run_command("event-edit", {"event": self.ref(), "end": "2026-12-01"})
        self.assertIn("can't be before", response["data"]["content"])
        self.assertEqual(self.items(), before)

    def test_edit_details_button_opens_the_modal(self):
        self.add_series()
        response = self.press(f"event-details|{self.ref()}")
        self.assertEqual(response["type"], DiscordCallbackType.MODAL)
        self.assertEqual(response["data"]["custom_id"], f"event-save|{self.ref()}")

    def test_bad_link_on_edit_is_dropped_with_the_reason(self):
        self.add_series()
        response = self.submit(f"event-save|{self.ref()}", {**DETAILS, "register_url": "https://start.gg.evil.example/x"})
        self.assertIn("I left out the registration link", response["data"]["content"])
        self.assertNotIn("register_url", self.events()[0])


class TestRemoveAndList(EventTestCase):
    def test_remove_asks_first_then_removes_on_the_button(self):
        self.add_series()
        ref = self.ref()
        question = self.run_command("event-remove", {"event": ref})
        self.assertEqual(question["data"]["content"], "Remove Melty Mondays?")
        remove_button, cancel_button = question["data"]["components"][0]["components"]
        self.assertEqual((remove_button["label"], remove_button["style"]), ("Remove", 4))
        self.assertEqual(len(self.events()), 1)

        response = self.press(remove_button["custom_id"])
        self.assertEqual(response["type"], DiscordCallbackType.UPDATE_MESSAGE)
        self.assertEqual(response["data"]["content"], "Removed Melty Mondays.")
        self.assertEqual(response["data"]["components"], [])
        self.assertNotIn("flags", response["data"])
        self.assertEqual(self.events(), [])

    def test_cancel_changes_nothing(self):
        self.add_series()
        before = self.items()
        response = self.press("event-cancel")
        self.assertEqual(response["data"]["content"], bot_messages.REMOVE_CANCELLED)
        self.assertEqual(self.items(), before)

    def test_list_shows_only_the_callers_events_with_next_dates(self):
        self.add_series()
        self.add_major()
        self.add_series(user_id=OTHER, details={**DETAILS, "name": "Other Fridays"})
        content = self.run_command("event-list", {})["data"]["content"]
        self.assertIn("- Melty Mondays (North America, Series): next Mon 7 Dec", content)
        self.assertIn("- Evo Japan (Asia, Major): Sat 12 Dec 2026 to Sun 13 Dec 2026", content)
        self.assertNotIn("Other Fridays", content)

    def test_list_with_no_events(self):
        self.assertEqual(self.run_command("event-list", {})["data"]["content"], bot_messages.NO_EVENTS)


class TestBadPaths(EventTestCase):
    def test_unknown_or_malformed_event_ids_change_nothing(self):
        self.add_series()
        before = self.items()
        for ref in (f"d{ORGANIZER}|nosuch", "garbage", f"d{ORGANIZER}|../x", "", f"d{ORGANIZER}|a|b"):
            with self.subTest(ref=ref):
                for response in (self.run_command("event-edit", {"event": ref}),
                                 self.run_command("event-remove", {"event": ref})):
                    self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.items(), before)

    def test_stale_remove_button_for_a_removed_event(self):
        self.add_series()
        ref = self.ref()
        self.press(f"event-remove|{ref}")
        response = self.press(f"event-remove|{ref}")
        self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(response["type"], DiscordCallbackType.UPDATE_MESSAGE)

    def test_stale_edit_details_button_for_a_removed_event(self):
        self.add_series()
        ref = self.ref()
        self.press(f"event-remove|{ref}")
        response = self.press(f"event-details|{ref}")
        self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)

    def test_modal_submit_for_a_deleted_event_does_not_recreate_it(self):
        self.add_series()
        ref = self.ref()
        self.press(f"event-remove|{ref}")
        response = self.submit(f"event-save|{ref}", DETAILS)
        self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.events(), [])

    def test_event_removed_between_read_and_save_is_not_recreated(self):
        self.add_series()
        ref = self.ref()
        organizer_id, event_id = ref.split("|")
        real_get = event_commands.db_helper.get_event_or_fail

        def get_then_delete(*args):
            found = real_get(*args)
            self.table.delete_item(Key={"PK": f"ORG#{organizer_id}", "SK": f"EVENT#{event_id}"})
            return found

        with patch.object(event_commands.db_helper, "get_event_or_fail", side_effect=get_then_delete):
            response = self.submit(f"event-save|{ref}", DETAILS)
        self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.events(), [])

    def test_unknown_button_or_modal_prefix_changes_nothing(self):
        self.add_series()
        before = self.items()
        for response in (self.press("note-delete|x"), self.submit("something-else", DETAILS)):
            self.assertEqual(response["data"]["content"], bot_messages.STALE_INTERACTION)
            self.assert_private(response)
        self.assertEqual(self.items(), before)

    def test_modal_custom_id_sent_as_a_button_changes_nothing(self):
        self.add_series()
        before = self.items()
        response = self.press("event-new-series|north-america|2026-12-07|20:00|America/New_York|week")
        self.assertEqual(response["data"]["content"], bot_messages.STALE_INTERACTION)
        self.assertEqual(self.items(), before)

    def test_unknown_option_changes_nothing(self):
        self.add_series()
        before = self.items()
        response = self.run_command("event-edit", {"event": self.ref(), "colour": "red"})
        self.assertEqual(response["data"]["content"], bot_messages.UNKNOWN_OPTION)
        self.assert_private(response)
        self.assertEqual(self.items(), before)

    def test_timezone_autocomplete_offers_matching_zones(self):
        response = bot.process_input_autocomplete(autocomplete("event-add-series", "timezone", "new york"), self.aws)
        self.assertEqual([c["value"] for c in response["data"]["choices"]], ["America/New_York"])
        response = bot.process_input_autocomplete(autocomplete("event-add-series", "timezone", "a"), self.aws)
        self.assertEqual(len(response["data"]["choices"]), 25)


if __name__ == "__main__":
    unittest.main()
