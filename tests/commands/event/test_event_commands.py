"""The event commands, modals and buttons, driven through bot.py against a
moto-backed table and queue, so dispatch, the access layers and the bad-path
defaults are exercised the way Discord would reach them."""
import importlib
import json
import os
import unittest
from unittest.mock import patch

import boto3
from moto import mock_aws

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")

import bot
import commands.event.event_commands as event_commands
import constants
import utils.bot_messages as bot_messages
from enums import DiscordCallbackType

ROLE_ID = "555000000000000000"
ORGANIZER = "100000000000000001"
OTHER = "200000000000000002"
ADMIN = "900000000000000009"
NAMED = "300000000000000003"  # someone named as an event's organizer
# 14 Feb 2027 15:00 UTC to 17 Feb 2027 05:00 UTC, as start.gg's startAt/endAt.
START_AT, START_UNIX = "2027-02-14T15:00:00Z", 1802617200
END_AT, END_UNIX = "2027-02-17T05:00:00Z", 1802840400
ICON = "https://images.start.gg/images/tournament/953720/image-icon.jpg"
BANNER = "https://images.start.gg/images/tournament/953720/image-banner.jpg"
IMAGE_FIELDS = ("icon_url", "banner_url")

ONLINE_DETAILS = {"name": "Melty Mondays", "frequency": "Every Monday",
                  "description": "Weekly netplay bracket, all levels welcome.",
                  "event_url": "https://challonge.com/melty-mondays",
                  "community_url": "https://discord.gg/example"}
MAJOR_DETAILS = {"name": "Frosty Faustings XIX",
                 "event_url": "https://www.start.gg/tournament/frosty-faustings-xix-2027/details",
                 "description": "", "community_url": ""}
ORGANIZER_FIELDS = ("organizer_discord_id", "organizer_name")
# Attribute names from before host became organizer and the owner attribute became owner_id.
LEGACY_FIELDS = ("organizer_id", "host_discord_id", "host_name")
DEFAULT = object()
OLD_PROFILE = {"PK": f"ORG#d{ORGANIZER}", "SK": "PROFILE", "organizer_id": f"d{ORGANIZER}",
               "name": "melty-na", "discord_user_id": ORGANIZER, "key_hash": "not-a-real-hash"}


def _body(user_id: str, data: dict, interaction_type: int, roles=None, dm=False) -> dict:
    body = {"type": interaction_type, "channel_id": "400000000000000004", "data": data,
            "application_id": "1577053139000102973", "token": "interaction-token"}
    if dm:
        body["user"] = {"id": user_id, "username": "dmuser"}
    else:
        body["guild_id"] = "500000000000000005"
        body["member"] = {"user": {"id": user_id, "username": f"user{user_id[-2:]}", "global_name": f"Organizer {user_id[-2:]}"},
                          "roles": [ROLE_ID] if roles is None else roles, "permissions": "0"}
    return body


def command(name: str, options: dict, user_id=ORGANIZER, roles=None, dm=False, organizer=None,
            organizer_nick="Melty NA") -> dict:
    opts = [{"name": k, "type": 3, "value": v} for k, v in options.items()]
    data = {"name": name, "options": opts}
    if organizer:
        opts.append({"name": "organizer", "type": 6, "value": organizer})
        data["resolved"] = {"users": {organizer: {"id": organizer, "username": "someuser", "global_name": "Some Global"}},
                            "members": {organizer: {"nick": organizer_nick}}}
    return _body(user_id, data, 2, roles, dm)


def modal_submit(custom_id: str, values: dict, user_id=ORGANIZER, roles=None) -> dict:
    # Label components, the shape Discord sends back for the modals Teatime sends.
    data = {"custom_id": custom_id, "components": [
        {"type": 18, "id": i, "component": {"type": 4, "id": i + 10, "custom_id": k, "value": v}}
        for i, (k, v) in enumerate(values.items())
    ]}
    return _body(user_id, data, 5, roles)


def button(custom_id: str, user_id=ORGANIZER, roles=None) -> dict:
    return _body(user_id, {"custom_id": custom_id, "component_type": 2}, 3, roles)


def autocomplete(name: str, focused: str, typed: str, user_id=ORGANIZER, roles=None) -> dict:
    data = {"name": name, "options": [{"name": focused, "type": 3, "value": typed, "focused": True}]}
    return _body(user_id, data, 4, roles)


def modal_fields(response: dict) -> dict:
    """{custom_id: label component} of a modal response."""
    return {c["component"]["custom_id"]: c for c in response["data"]["components"]}


class _AWSServices:
    def __init__(self, table, queue):
        self.dynamodb_table = table
        self.deferred_worker_sqs_queue = queue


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
        self.queue = boto3.resource("sqs", region_name="us-east-1").create_queue(QueueName="test-queue")
        self.aws = _AWSServices(self.table, self.queue)
        self.set_config(ROLE_ID, ADMIN)
        # An organizer PROFILE item as Teatime 1.1.3 and earlier wrote it. Old ones
        # are still in the live table, under the same PK as their owner's events.
        self.table.put_item(Item=OLD_PROFILE)

    def set_config(self, role_id, admin_ids):
        """The two values the Lambda reads from its environment (config.env)."""
        for name, value in (("ORGANIZER_ROLE_ID", role_id), ("ADMIN_DISCORD_IDS", admin_ids)):
            patcher = patch.object(constants, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_command(self, name, options, **kwargs):
        return bot.process_bot_command(command(name, options, **kwargs), self.aws)

    def submit(self, custom_id, values, **kwargs):
        return bot.process_modal_submit(modal_submit(custom_id, values, **kwargs), self.aws)

    def press(self, custom_id, **kwargs):
        return bot.process_component(button(custom_id, **kwargs), self.aws)

    def events(self):
        return [i for i in self.table.scan()["Items"] if i["SK"].startswith("EVENT#")]

    def items(self):
        return sorted((i["PK"], i["SK"], tuple(sorted(i.items()))) for i in self.table.scan()["Items"])

    def queued(self):
        """The jobs queued since the last call, taken off the queue."""
        messages = self.queue.receive_messages(MaxNumberOfMessages=10)
        for m in messages:
            m.delete()
        return [json.loads(m.body) for m in messages]

    def add(self, event_type="online", details=None, region="north-america", user_id=ORGANIZER, organizer=DEFAULT):
        """Adds through the command and its modal. An online event names NAMED
        as its organizer unless told otherwise; a major or regional names nobody."""
        if organizer is DEFAULT:
            organizer = NAMED if event_type == "online" else None
        modal = self.run_command("event-add", {"type": event_type, "region": region}, user_id=user_id, organizer=organizer)
        self.assertEqual(modal["type"], DiscordCallbackType.MODAL, modal)
        default = ONLINE_DETAILS if event_type == "online" else MAJOR_DETAILS
        return self.submit(modal["data"]["custom_id"], default if details is None else details, user_id=user_id)

    def ref(self, user_id=ORGANIZER, index=0):
        mine = sorted((e for e in self.events() if e["PK"] == f"ORG#d{user_id}"), key=lambda e: e["name"])
        return f"d{user_id}|{mine[index]['event_id']}"

    def assert_private(self, response):
        self.assertEqual(response["data"]["flags"] & 64, 64)
        self.assertEqual(response["data"]["allowed_mentions"], {"parse": []})


class TestAddOnline(EventTestCase):
    def test_add_online_saves_the_design_record_and_replies_with_edit_details(self):
        response = self.add()

        self.assertEqual(response["type"], DiscordCallbackType.MESSAGE_WITH_SOURCE)
        self.assert_private(response)
        content = response["data"]["content"]
        self.assertIn("Saved: Melty Mondays (North America, Online)", content)
        self.assertIn("Organized by Melty NA · Every Monday", content)
        self.assertIn("https://<site>/events/", content)

        [saved] = self.events()
        self.assertEqual(saved["PK"], f"ORG#d{ORGANIZER}")
        self.assertEqual(saved["SK"], f"EVENT#{saved['event_id']}")
        self.assertRegex(saved["event_id"], r"^[a-z0-9]{6}$")
        expected = {"owner_id": f"d{ORGANIZER}", "type": "online", "region": "north-america",
                    "organizer_discord_id": NAMED, "organizer_name": "Melty NA", **ONLINE_DETAILS}
        self.assertEqual({k: saved[k] for k in expected}, expected)
        for absent in ("start_at", "end_at", *LEGACY_FIELDS):
            self.assertNotIn(absent, saved)
        self.assertEqual(saved["created_at"], saved["updated_at"])

        [row] = response["data"]["components"]
        [edit_button] = row["components"]
        self.assertEqual(edit_button["label"], "Edit details")
        self.assertEqual(edit_button["custom_id"], f"event-details|d{ORGANIZER}|{saved['event_id']}")
        self.assertEqual(self.queued(), [])

    def test_an_online_event_with_a_start_gg_link_looks_up_its_images(self):
        for link, slug, short_name in (("https://start.gg/tournament/Melty-Mondays/details", "melty-mondays", None),
                                       ("https://www.start.gg/midweekmelty", None, "midweekmelty")):
            with self.subTest(link=link):
                response = self.add(details={**ONLINE_DETAILS, "event_url": link})
                self.assertEqual(response["data"]["content"], bot_messages.SAVING)
                [job] = self.queued()
                details = job["details"]
                self.assertEqual(job["command_name"], "startgg-lookup")
                self.assertEqual((details["event_type"], details["slug"], details["short_name"]),
                                 ("online", slug, short_name))
                # The reply the worker finishes already carries the frequency.
                self.assertEqual(details["head"],
                                 "Saved: Melty Mondays (North America, Online)\nOrganized by Melty NA · Every Monday")

    def test_an_online_event_with_another_link_replies_at_once(self):
        for link in ("https://challonge.com/melty-mondays", "https://www.start.gg/league/melty-league/details", ""):
            with self.subTest(link=link):
                response = self.add(details={**ONLINE_DETAILS, "event_url": link})
                self.assertIn("Organized by Melty NA · Every Monday", response["data"]["content"])
                self.assertEqual(self.queued(), [])

    def test_online_modal_has_the_five_design_fields(self):
        modal = self.run_command("event-add", {"type": "online", "region": "emea"}, organizer=NAMED)
        self.assertEqual(modal["data"]["title"], "New online event")
        fields = modal_fields(modal)
        self.assertEqual(list(fields), ["name", "frequency", "description", "event_url", "community_url"])
        self.assertEqual(fields["frequency"]["description"],
                         "How often this event runs (e.g. First Wed. of the month, Biweekly, etc.)")
        self.assertTrue(fields["frequency"]["component"]["required"])
        self.assertFalse(fields["event_url"]["component"]["required"])

    def test_the_caller_can_name_themselves_as_organizer(self):
        self.add(organizer=ORGANIZER)
        [saved] = self.events()
        self.assertEqual((saved["organizer_discord_id"], saved["organizer_name"]), (ORGANIZER, "Melty NA"))
        self.assertEqual(saved["PK"], f"ORG#d{ORGANIZER}")

    def test_online_without_an_organizer_gets_a_private_reply_and_no_form(self):
        response = self.run_command("event-add", {"type": "online", "region": "emea"})
        self.assertEqual(response["type"], DiscordCallbackType.MESSAGE_WITH_SOURCE)
        self.assertEqual(response["data"]["content"], bot_messages.ORGANIZER_REQUIRED)
        self.assert_private(response)
        self.assertEqual(self.events(), [])

    def test_organizer_option_without_resolved_user_is_refused(self):
        body = command("event-add", {"type": "online", "region": "emea"}, organizer=NAMED)
        del body["data"]["resolved"]
        response = bot.process_bot_command(body, self.aws)
        self.assertIn("Pick the organizer", response["data"]["content"])

    def test_adding_writes_only_event_records(self):
        self.add()
        self.add()
        items = self.table.scan()["Items"]
        self.assertIn(OLD_PROFILE, items)  # the seeded one, untouched
        keys = [(i["PK"], i["SK"][:len("EVENT#")]) for i in items if i != OLD_PROFILE]
        self.assertEqual(keys, [(f"ORG#d{ORGANIZER}", "EVENT#")] * 2)

    def test_bad_choices_get_a_private_reply_and_no_modal(self):
        for options, expected in (({"type": "weekly", "region": "emea"}, "type"),
                                  ({"type": "online", "region": "moon"}, "region")):
            with self.subTest(options=options):
                response = self.run_command("event-add", options)
                self.assertEqual(response["type"], DiscordCallbackType.MESSAGE_WITH_SOURCE)
                self.assertIn(expected, response["data"]["content"])
                self.assert_private(response)
        self.assertEqual(self.events(), [])

    def test_bad_link_is_dropped_with_the_reason_and_the_rest_is_saved(self):
        response = self.add(details={**ONLINE_DETAILS, "event_url": "http://www.start.gg/tournament/x",
                                     "community_url": "https://evil.example/x"})
        content = response["data"]["content"]
        self.assertIn("I left out the event link: it must start with `https://`.", content)
        self.assertIn("I left out the community link: `evil.example` isn't on the list", content)
        self.assertIn("components", response["data"])
        [saved] = self.events()
        self.assertNotIn("event_url", saved)
        self.assertNotIn("community_url", saved)
        self.assertEqual(saved["name"], "Melty Mondays")

    def test_startgg_link_is_trimmed_to_the_tournament(self):
        self.add(details={**ONLINE_DETAILS, "event_url": "https://start.gg/tournament/Melty-Mondays/register?x=1"})
        self.assertEqual(self.events()[0]["event_url"], "https://www.start.gg/tournament/melty-mondays")

    def test_over_cap_or_missing_required_field_saves_nothing(self):
        cases = {
            "name": ("x" * 81, "longer than 80"),
            "frequency": ("x" * 61, "longer than 60"),
            "description": ("x" * 501, "longer than 500"),
        }
        for field, (value, expected) in cases.items():
            with self.subTest(field=field):
                response = self.add(details={**ONLINE_DETAILS, field: value})
                self.assertIn(expected, response["data"]["content"])
        for field, expected in (("name", "Event name is required"), ("frequency", "Frequency is required")):
            with self.subTest(field=field):
                response = self.add(details={**ONLINE_DETAILS, field: "   "})
                self.assertIn(expected, response["data"]["content"])
        self.assertEqual(self.events(), [])

    def test_text_is_stored_as_plain_text(self):
        self.add(details={**ONLINE_DETAILS, "name": "Melty​  \x07Mondays\n", "description": "line one\nline two\x00"})
        [saved] = self.events()
        self.assertEqual(saved["name"], "Melty Mondays")
        self.assertEqual(saved["description"], "line one\nline two")

    def test_reply_pings_nobody(self):
        response = self.add(details={**ONLINE_DETAILS, "name": "@everyone night"})
        self.assertEqual(response["data"]["allowed_mentions"], {"parse": []})

    def test_edited_custom_id_on_submit_is_checked_again(self):
        response = self.submit(f"event-new|x|0|{ORGANIZER}|Name", ONLINE_DETAILS)
        self.assertIn("type", response["data"]["content"])
        response = self.submit(f"event-new|o|9|{ORGANIZER}|Name", ONLINE_DETAILS)
        self.assertIn("region", response["data"]["content"])
        response = self.submit("event-new|o|0|notanid|Name", ONLINE_DETAILS)
        self.assertIn("organizer", response["data"]["content"])
        response = self.submit("event-new|o|0||", ONLINE_DETAILS)
        self.assertIn("organizer", response["data"]["content"])
        response = self.submit("event-new|o|0", ONLINE_DETAILS)
        self.assertEqual(response["data"]["content"], bot_messages.STALE_INTERACTION)
        self.assertEqual(self.events(), [])

    def test_organizer_name_with_the_separator_survives_the_round_trip(self):
        modal = self.run_command("event-add", {"type": "online", "region": "emea"}, organizer=NAMED,
                                 organizer_nick="Melty | NA")
        self.submit(modal["data"]["custom_id"], ONLINE_DETAILS)
        self.assertEqual(self.events()[0]["organizer_name"], "Melty | NA")


class TestAddDated(EventTestCase):
    def test_major_modal_has_the_four_design_fields(self):
        modal = self.run_command("event-add", {"type": "major", "region": "north-america"})
        self.assertEqual(modal["data"]["title"], "New major")
        fields = modal_fields(modal)
        self.assertEqual(list(fields), ["name", "event_url", "description", "community_url"])
        self.assertEqual(fields["event_url"]["description"], "e.g. https://www.start.gg/tournament/frosty-faustings-xix-2027")
        self.assertTrue(fields["event_url"]["component"]["required"])
        regional = self.run_command("event-add", {"type": "regional", "region": "asia"})
        self.assertEqual(regional["data"]["title"], "New regional")

    def test_major_saves_without_dates_and_hands_the_lookup_to_the_worker(self):
        response = self.add("major")
        self.assertEqual(response["data"]["content"], bot_messages.SAVING)
        self.assert_private(response)
        self.assertNotIn("components", response["data"])

        [saved] = self.events()
        self.assertEqual(saved["type"], "major")
        self.assertEqual(saved["event_url"], "https://www.start.gg/tournament/frosty-faustings-xix-2027")
        for absent in ("start_at", "end_at", "frequency", "description", "community_url", *ORGANIZER_FIELDS):
            self.assertNotIn(absent, saved)

        [job] = self.queued()
        self.assertEqual(job["command_name"], "startgg-lookup")
        self.assertEqual(job["event_body"]["token"], "interaction-token")
        details = job["details"]
        self.assertEqual((details["owner_id"], details["event_id"]), (f"d{ORGANIZER}", saved["event_id"]))
        self.assertEqual(details["slug"], "frosty-faustings-xix-2027")
        self.assertEqual(details["event_url"], saved["event_url"])
        self.assertEqual(details["head"], "Saved: Frosty Faustings XIX (North America, Major)")
        self.assertIn("https://<site>/events/", details["tail"])
        self.assertNotIn(bot_messages.ORGANIZER_NOT_LISTED, details["tail"])
        self.assertEqual(details["components"][0]["components"][0]["custom_id"], f"event-details|{self.ref()}")
        self.assertEqual((details["start_at"], details["end_at"]), (None, None))

    def test_a_startgg_short_link_goes_to_the_worker_to_be_resolved(self):
        response = self.add("regional", details={**MAJOR_DETAILS, "event_url": "https://www.start.gg/House-Party/details"})
        self.assertEqual(response["data"]["content"], bot_messages.SAVING)
        [saved] = self.events()
        self.assertEqual(saved["event_url"], "https://www.start.gg/house-party")
        [job] = self.queued()
        details = job["details"]
        self.assertEqual((details["slug"], details["short_name"]), (None, "house-party"))
        self.assertEqual(details["event_url"], saved["event_url"])

    def test_a_tournament_link_sends_no_short_name(self):
        self.add("major")
        [job] = self.queued()
        self.assertIsNone(job["details"]["short_name"])

    def test_non_startgg_link_saves_without_dates_and_says_why(self):
        response = self.add("regional", details={**MAJOR_DETAILS, "event_url": "https://challonge.com/abc"})
        self.assertIn("isn't a start.gg tournament", response["data"]["content"])
        self.assertEqual(response["data"]["components"][0]["components"][0]["label"], "Edit details")
        [saved] = self.events()
        self.assertEqual(saved["event_url"], "https://challonge.com/abc")
        self.assertNotIn("start_at", saved)
        self.assertEqual(self.queued(), [])

    def test_disallowed_link_on_a_major_is_dropped_and_saved_without_dates(self):
        response = self.add("major", details={**MAJOR_DETAILS, "event_url": "https://evil.example/tournament/x"})
        content = response["data"]["content"]
        self.assertIn("I left out the event link", content)
        self.assertIn("isn't a start.gg tournament", content)
        self.assertNotIn("event_url", self.events()[0])
        self.assertEqual(self.queued(), [])

    def test_major_without_a_link_saves_nothing(self):
        response = self.add("major", details={**MAJOR_DETAILS, "event_url": ""})
        self.assertIn("Event link is required", response["data"]["content"])
        self.assertEqual(self.events(), [])

    def test_an_organizer_given_for_a_major_or_regional_is_not_saved_and_the_reply_says_so(self):
        response = self.add("major", organizer=NAMED)
        self.assertEqual(response["data"]["content"], bot_messages.SAVING)
        [job] = self.queued()
        self.assertIn(bot_messages.ORGANIZER_NOT_LISTED, job["details"]["tail"])
        self.assertEqual(job["details"]["head"], "Saved: Frosty Faustings XIX (North America, Major)")
        response = self.add("regional", details={**MAJOR_DETAILS, "name": "Regional", "event_url": "https://challonge.com/abc"},
                            organizer=NAMED)
        self.assertIn(bot_messages.ORGANIZER_NOT_LISTED, response["data"]["content"])
        self.assertNotIn("Organized by", response["data"]["content"])
        for saved in self.events():
            for absent in ORGANIZER_FIELDS:
                self.assertNotIn(absent, saved)

    def test_failed_dispatch_still_answers_with_the_saved_event(self):
        with patch.object(event_commands.deferred_dispatch, "dispatch", side_effect=RuntimeError("sqs down")):
            response = self.add("major")
        self.assertIn(bot_messages.LOOKUP_FAILED, response["data"]["content"])
        self.assertEqual(len(self.events()), 1)


class TestAccess(EventTestCase):
    def test_missing_or_empty_config_refuses_everyone_including_admins(self):
        cases = {"both missing": (None, None), "both empty": ("", ""), "role missing": (None, ADMIN),
                 "admins empty": (ROLE_ID, " , "), "not ids": ("organizers", "noah")}
        for case, (role_id, admin_ids) in cases.items():
            self.set_config(role_id, admin_ids)
            for user_id in (ORGANIZER, ADMIN):
                with self.subTest(case=case, user=user_id):
                    response = self.run_command("event-add", {"type": "online", "region": "emea"}, user_id=user_id)
                    self.assertEqual(response["data"]["content"], bot_messages.NOT_SET_UP)
                    self.assert_private(response)
        self.assertEqual(self.events(), [])

    def test_caller_without_the_role_is_refused_everywhere(self):
        self.add()
        ref = self.ref()
        before = self.items()
        refusals = [
            self.run_command("event-add", {"type": "online", "region": "emea"}, user_id=OTHER, roles=[]),
            self.run_command("event-list", {}, user_id=OTHER, roles=["111"]),
            self.run_command("event-edit", {"event": ref}, user_id=OTHER, roles=[]),
            self.submit(f"event-new|o|0|{OTHER}|Other", ONLINE_DETAILS, user_id=OTHER, roles=[]),
            self.press(f"event-remove|{ref}", user_id=OTHER, roles=[]),
        ]
        for response in refusals:
            self.assertEqual(response["data"]["content"], bot_messages.REQUIRE_ORGANIZER_ROLE)
        self.assertEqual(self.items(), before)

    def test_dm_is_refused_even_for_an_admin(self):
        response = self.run_command("event-list", {}, user_id=ADMIN, dm=True)
        self.assertEqual(response["data"]["content"], bot_messages.REQUIRE_ORGANIZER_ROLE)

    def test_admin_passes_without_the_role(self):
        modal = self.run_command("event-add", {"type": "online", "region": "emea"}, user_id=ADMIN, roles=[], organizer=NAMED)
        response = self.submit(modal["data"]["custom_id"], ONLINE_DETAILS, user_id=ADMIN, roles=[])
        self.assertIn("Saved", response["data"]["content"])

    def test_config_comes_from_the_environment_variables_terraform_sets(self):
        self.addCleanup(importlib.reload, constants)
        with patch.dict(os.environ, {"ORGANIZER_ROLE_ID": ROLE_ID, "ADMIN_DISCORD_IDS": f"{OTHER},{ADMIN}"}):
            importlib.reload(constants)
        for user_id in (OTHER, ADMIN):
            with self.subTest(user=user_id):
                response = self.run_command("event-list", {}, user_id=user_id, roles=[])
                self.assertEqual(response["data"]["content"], bot_messages.NO_EVENTS)

    def test_admins_are_a_comma_separated_list(self):
        self.set_config(f" {ROLE_ID} ", f"{OTHER}, {ADMIN} ,")
        self.assertIn("Saved", self.add()["data"]["content"])
        for user_id in (OTHER, ADMIN):
            with self.subTest(user=user_id):
                response = self.run_command("event-list", {}, user_id=user_id, roles=[])
                self.assertNotEqual(response["data"]["content"], bot_messages.REQUIRE_ORGANIZER_ROLE)
        refused = self.run_command("event-list", {}, user_id=NAMED, roles=[])
        self.assertEqual(refused["data"]["content"], bot_messages.REQUIRE_ORGANIZER_ROLE)

    def test_pick_list_shows_only_the_callers_events(self):
        self.add()
        self.add(user_id=OTHER, details={**ONLINE_DETAILS, "name": "Other Fridays"})
        response = bot.process_input_autocomplete(autocomplete("event-edit", "event", ""), self.aws)
        self.assertEqual([c["name"] for c in response["data"]["choices"]], ["Melty Mondays (North America, Online)"])
        self.assertEqual(response["data"]["choices"][0]["value"], self.ref())

    def test_admin_pick_list_shows_every_event(self):
        self.add()
        self.add(user_id=OTHER, details={**ONLINE_DETAILS, "name": "Other Fridays"})
        response = bot.process_input_autocomplete(autocomplete("event-edit", "event", "", user_id=ADMIN, roles=[]), self.aws)
        self.assertEqual(len(response["data"]["choices"]), 2)

    def test_pick_list_is_empty_for_a_caller_without_the_role(self):
        self.add()
        response = bot.process_input_autocomplete(autocomplete("event-edit", "event", "", roles=[]), self.aws)
        self.assertEqual(response["data"]["choices"], [])

    def test_someone_elses_event_cannot_be_edited_removed_or_opened(self):
        self.add(user_id=OTHER)
        theirs = self.ref(user_id=OTHER)
        before = self.items()
        attempts = [
            self.run_command("event-edit", {"event": theirs}),
            self.run_command("event-edit", {"event": theirs, "region": "asia"}),
            self.run_command("event-remove", {"event": theirs}),
            self.submit(f"event-save|{theirs}|o|0|{ORGANIZER}|Me", {**ONLINE_DETAILS, "name": "Hijacked"}),
            self.press(f"event-details|{theirs}"),
            self.press(f"event-remove|{theirs}"),
        ]
        for response in attempts:
            self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.items(), before)

    def test_naming_someone_as_organizer_gives_them_no_rights(self):
        self.add(organizer=NAMED)
        response = self.run_command("event-edit", {"event": self.ref()}, user_id=NAMED)
        self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)

    def test_admin_can_edit_and_remove_anyones_event(self):
        self.add(user_id=OTHER)
        theirs = self.ref(user_id=OTHER)
        modal = self.run_command("event-edit", {"event": theirs}, user_id=ADMIN, roles=[])
        response = self.submit(modal["data"]["custom_id"], {**ONLINE_DETAILS, "name": "Renamed"}, user_id=ADMIN, roles=[])
        self.assertIn("Saved: Renamed", response["data"]["content"])
        self.assertEqual(self.events()[0]["PK"], f"ORG#d{OTHER}")
        response = self.press(f"event-remove|{theirs}", user_id=ADMIN, roles=[])
        self.assertEqual(response["data"]["content"], "Removed Renamed.")
        self.assertEqual(self.events(), [])


class TestEdit(EventTestCase):
    def edit(self, options=None, details=None, **kwargs):
        modal = self.run_command("event-edit", {"event": self.ref(), **(options or {})}, **kwargs)
        self.assertEqual(modal["type"], DiscordCallbackType.MODAL, modal)
        return modal, self.submit(modal["data"]["custom_id"], details or {})

    def test_edit_opens_the_prefilled_modal(self):
        self.add()
        response = self.run_command("event-edit", {"event": self.ref()})
        self.assertEqual(response["type"], DiscordCallbackType.MODAL)
        self.assertEqual(response["data"]["title"], "Edit online event")
        self.assertEqual(response["data"]["custom_id"], f"event-save|{self.ref()}|o|0|{NAMED}|Melty NA")
        values = {k: f["component"].get("value") for k, f in modal_fields(response).items()}
        self.assertEqual(values, ONLINE_DETAILS)

    def test_edit_submit_replaces_the_text_fields(self):
        self.add()
        created = self.events()[0]["created_at"]
        _, response = self.edit(details={"name": "Melty Tuesdays", "frequency": "Biweekly", "description": "",
                                         "event_url": "", "community_url": ""})
        self.assertIn("Saved: Melty Tuesdays", response["data"]["content"])
        [saved] = self.events()
        self.assertEqual((saved["name"], saved["frequency"]), ("Melty Tuesdays", "Biweekly"))
        for cleared in ("description", "event_url", "community_url"):
            self.assertNotIn(cleared, saved)
        self.assertEqual(saved["created_at"], created)

    def test_region_and_organizer_options_are_saved_on_submit(self):
        self.add()
        modal = self.run_command("event-edit", {"event": self.ref(), "region": "asia"}, organizer=OTHER,
                                 organizer_nick="Melty Asia")
        self.assertEqual(self.events()[0]["region"], "north-america")  # nothing saved until Submit
        self.submit(modal["data"]["custom_id"], ONLINE_DETAILS)
        [saved] = self.events()
        self.assertEqual((saved["region"], saved["organizer_discord_id"], saved["organizer_name"]), ("asia", OTHER, "Melty Asia"))

    def test_an_online_event_keeps_its_organizer_when_none_is_given(self):
        self.add()
        self.edit(details={**ONLINE_DETAILS, "name": "Melty Tuesdays"})
        [saved] = self.events()
        self.assertEqual((saved["organizer_discord_id"], saved["organizer_name"]), (NAMED, "Melty NA"))

    def test_changing_online_to_major_switches_the_modal_drops_the_organizer_and_looks_up_dates(self):
        self.add()
        modal, response = self.edit({"type": "major"}, {"name": "Melty Major", "event_url": MAJOR_DETAILS["event_url"]})
        self.assertEqual(list(modal_fields(modal)), ["name", "event_url", "description", "community_url"])
        self.assertEqual(modal["data"]["title"], "Edit major")
        self.assertEqual(response["data"]["content"], bot_messages.SAVING)
        [saved] = self.events()
        self.assertEqual(saved["type"], "major")
        for absent in ("frequency", *ORGANIZER_FIELDS):
            self.assertNotIn(absent, saved)
        [job] = self.queued()
        self.assertNotIn(bot_messages.ORGANIZER_NOT_LISTED, job["details"]["tail"])

    def test_an_organizer_given_when_editing_a_major_is_not_saved_and_the_reply_says_so(self):
        self.add("regional", details={**MAJOR_DETAILS, "event_url": "https://challonge.com/abc"})
        _, response = self.edit({"region": "asia"}, {**MAJOR_DETAILS, "event_url": "https://challonge.com/abc"},
                                organizer=NAMED)
        self.assertIn(bot_messages.ORGANIZER_NOT_LISTED, response["data"]["content"])
        [saved] = self.events()
        self.assertEqual(saved["region"], "asia")
        for absent in ORGANIZER_FIELDS:
            self.assertNotIn(absent, saved)

    def test_changing_major_to_online_on_the_same_link_drops_the_dates_and_looks_up_images_only(self):
        self._major_with_dates()
        _, response = self.edit({"type": "online"}, {**ONLINE_DETAILS, "event_url": MAJOR_DETAILS["event_url"]},
                                organizer=NAMED)
        self.assertEqual(response["data"]["content"], bot_messages.SAVING)
        [saved] = self.events()
        for absent in ("start_at", "end_at"):
            self.assertNotIn(absent, saved)
        # The images are the link's, which didn't change.
        self.assertEqual((saved["icon_url"], saved["banner_url"]), (ICON, BANNER))
        [job] = self.queued()
        self.assertEqual(job["details"]["event_type"], "online")
        self.assertEqual(job["details"]["slug"], "frosty-faustings-xix-2027")

    def test_changing_major_to_online_on_another_link_drops_the_dates_and_images(self):
        self._major_with_dates()
        modal, response = self.edit({"type": "online"}, ONLINE_DETAILS, organizer=NAMED)
        self.assertEqual(modal["data"]["title"], "Edit online event")
        [saved] = self.events()
        self.assertEqual((saved["type"], saved["frequency"]), ("online", "Every Monday"))
        self.assertEqual((saved["organizer_discord_id"], saved["organizer_name"]), (NAMED, "Melty NA"))
        for absent in ("start_at", "end_at", *IMAGE_FIELDS):
            self.assertNotIn(absent, saved)
        self.assertEqual(self.queued(), [])

    def test_changing_major_to_online_without_an_organizer_changes_nothing(self):
        self.add("major")
        before = self.items()
        response = self.run_command("event-edit", {"event": self.ref(), "type": "online"})
        self.assertEqual(response["type"], DiscordCallbackType.MESSAGE_WITH_SOURCE)
        self.assertEqual(response["data"]["content"], bot_messages.ORGANIZER_REQUIRED)
        self.assert_private(response)
        self.assertEqual(self.items(), before)

    def _major_with_dates(self):
        """A major as the worker leaves it: dates and both images (as the live
        Frosty item has them)."""
        self.add("major")
        self.table.update_item(Key={"PK": f"ORG#d{ORGANIZER}", "SK": f"EVENT#{self.ref().split('|')[1]}"},
                               UpdateExpression="SET start_at = :s, end_at = :e, icon_url = :i, banner_url = :b",
                               ExpressionAttributeValues={":s": START_AT, ":e": END_AT, ":i": ICON, ":b": BANNER})
        self.queue.purge()

    def test_editing_a_major_with_dates_keeps_them_and_its_images_and_still_looks_them_up(self):
        self._major_with_dates()
        _, response = self.edit(details={**MAJOR_DETAILS, "name": "Frosty Faustings XIX Renamed"})
        self.assertEqual(response["data"]["content"], bot_messages.SAVING)
        [saved] = self.events()
        self.assertEqual(saved["name"], "Frosty Faustings XIX Renamed")
        self.assertEqual((saved["start_at"], saved["end_at"]), (START_AT, END_AT))
        self.assertEqual((saved["icon_url"], saved["banner_url"]), (ICON, BANNER))
        [job] = self.queued()
        self.assertEqual(job["details"]["slug"], "frosty-faustings-xix-2027")
        # The dates it keeps if the lookup fails, for the worker's reply.
        self.assertEqual((job["details"]["start_at"], job["details"]["end_at"]), (START_AT, END_AT))
        self.assertNotIn("images.start.gg", json.dumps(job["details"]))

    def test_changing_a_majors_link_clears_its_dates_and_images_and_looks_them_up_again(self):
        self._major_with_dates()
        _, response = self.edit(details={**MAJOR_DETAILS, "event_url": "https://www.start.gg/tournament/evo-2027"})
        self.assertEqual(response["data"]["content"], bot_messages.SAVING)
        [saved] = self.events()
        for absent in ("start_at", "end_at", *IMAGE_FIELDS):
            self.assertNotIn(absent, saved)
        [job] = self.queued()
        self.assertEqual(job["details"]["slug"], "evo-2027")
        self.assertEqual((job["details"]["start_at"], job["details"]["end_at"]), (None, None))

    def test_changing_a_majors_link_off_startgg_clears_its_dates_and_images(self):
        self._major_with_dates()
        _, response = self.edit(details={**MAJOR_DETAILS, "event_url": "https://tonamel.com/competition/x"})
        self.assertIn("isn't a start.gg tournament", response["data"]["content"])
        for absent in ("start_at", "end_at", *IMAGE_FIELDS):
            self.assertNotIn(absent, self.events()[0])
        self.assertEqual(self.queued(), [])

    def test_edit_details_button_opens_the_modal(self):
        self.add()
        response = self.press(f"event-details|{self.ref()}")
        self.assertEqual(response["type"], DiscordCallbackType.MODAL)
        self.assertTrue(response["data"]["custom_id"].startswith(f"event-save|{self.ref()}|o|0|"))

    def test_bad_link_on_edit_is_dropped_with_the_reason(self):
        self.add()
        _, response = self.edit(details={**ONLINE_DETAILS, "event_url": "https://start.gg.evil.example/x"})
        self.assertIn("I left out the event link", response["data"]["content"])
        self.assertNotIn("event_url", self.events()[0])

    def test_bad_choice_on_edit_opens_no_modal(self):
        self.add()
        before = self.items()
        for options in ({"type": "weekly"}, {"region": "moon"}):
            with self.subTest(options=options):
                response = self.run_command("event-edit", {"event": self.ref(), **options})
                self.assertEqual(response["type"], DiscordCallbackType.MESSAGE_WITH_SOURCE)
        self.assertEqual(self.items(), before)


class TestLegacyItems(EventTestCase):
    """Items Teatime 1.1.1 wrote: the owner in `organizer_id`, a `host_*` pair
    on every type, and no `owner_id`. Ownership comes from the key, so they
    work as they are; the old attributes are ignored and gone on the next save."""
    def put_legacy(self, event_type, event_id, owner=ORGANIZER, **extra):
        item = {"PK": f"ORG#d{owner}", "SK": f"EVENT#{event_id}", "event_id": event_id,
                "organizer_id": f"d{owner}", "type": event_type, "region": "north-america",
                "name": f"Legacy {event_type}", "host_discord_id": owner, "host_name": "Old Host",
                "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z", **extra}
        self.table.put_item(Item=item)
        return f"d{owner}|{event_id}"

    def test_the_owner_lists_picks_and_removes_them(self):
        ref = self.put_legacy("online", "old001", frequency="Weekly")
        self.assertIn("- Legacy online (North America, Online): Weekly", self.run_command("event-list", {})["data"]["content"])
        choices = bot.process_input_autocomplete(autocomplete("event-edit", "event", ""), self.aws)["data"]["choices"]
        self.assertEqual([c["value"] for c in choices], [ref])
        self.assertEqual(self.press(f"event-remove|{ref}")["data"]["content"], "Removed Legacy online.")

    def test_someone_else_still_cannot_touch_them(self):
        ref = self.put_legacy("online", "old001", owner=OTHER, frequency="Weekly")
        before = self.items()
        for response in (self.run_command("event-edit", {"event": ref}), self.press(f"event-remove|{ref}")):
            self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.items(), before)

    def test_an_online_one_needs_an_organizer_before_it_can_be_edited(self):
        ref = self.put_legacy("online", "old001", frequency="Weekly")
        before = self.items()
        for response in (self.run_command("event-edit", {"event": ref}), self.press(f"event-details|{ref}")):
            self.assertEqual(response["data"]["content"], bot_messages.ORGANIZER_REQUIRED)
        self.assertEqual(self.items(), before)
        modal = self.run_command("event-edit", {"event": ref}, organizer=NAMED)
        self.submit(modal["data"]["custom_id"], ONLINE_DETAILS)
        [saved] = self.events()
        self.assertEqual((saved["owner_id"], saved["organizer_discord_id"], saved["organizer_name"]),
                         (f"d{ORGANIZER}", NAMED, "Melty NA"))
        for gone in LEGACY_FIELDS:
            self.assertNotIn(gone, saved)

    def test_a_major_saves_without_its_old_host(self):
        ref = self.put_legacy("major", "old002", event_url="https://challonge.com/abc")
        modal = self.run_command("event-edit", {"event": ref})
        response = self.submit(modal["data"]["custom_id"], {**MAJOR_DETAILS, "event_url": "https://challonge.com/abc"})
        self.assertNotIn("Old Host", response["data"]["content"])
        [saved] = self.events()
        self.assertEqual(saved["owner_id"], f"d{ORGANIZER}")
        for gone in (*LEGACY_FIELDS, *ORGANIZER_FIELDS):
            self.assertNotIn(gone, saved)


class TestRemoveAndList(EventTestCase):
    def test_remove_asks_first_then_removes_on_the_button(self):
        self.add()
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
        self.add()
        before = self.items()
        response = self.press("event-cancel")
        self.assertEqual(response["data"]["content"], bot_messages.REMOVE_CANCELLED)
        self.assertEqual(self.items(), before)

    def test_list_shows_only_the_callers_events(self):
        self.add()
        self.add("major")
        self.add(user_id=OTHER, details={**ONLINE_DETAILS, "name": "Other Fridays"})
        content = self.run_command("event-list", {})["data"]["content"]
        self.assertIn("- Melty Mondays (North America, Online): Every Monday", content)
        self.assertIn("- Frosty Faustings XIX (North America, Major): no dates yet", content)
        self.assertNotIn("Other Fridays", content)

    def test_list_with_no_events(self):
        self.assertEqual(self.run_command("event-list", {})["data"]["content"], bot_messages.NO_EVENTS)

    def test_old_profile_items_are_skipped_by_the_list_and_both_pick_lists(self):
        self.assertIn(OLD_PROFILE, self.table.scan()["Items"])
        self.add()
        content = self.run_command("event-list", {})["data"]["content"]
        self.assertEqual(content, "Your events:\n- Melty Mondays (North America, Online): Every Monday")
        for user_id, roles in ((ORGANIZER, None), (ADMIN, [])):
            with self.subTest(user=user_id):
                response = bot.process_input_autocomplete(
                    autocomplete("event-edit", "event", "", user_id=user_id, roles=roles), self.aws)
                self.assertEqual([c["value"] for c in response["data"]["choices"]], [self.ref()])


class TestBadPaths(EventTestCase):
    def test_unknown_or_malformed_event_ids_change_nothing(self):
        self.add()
        before = self.items()
        for ref in (f"d{ORGANIZER}|nosuch", "garbage", f"d{ORGANIZER}|../x", "", f"d{ORGANIZER}|a|b"):
            with self.subTest(ref=ref):
                for response in (self.run_command("event-edit", {"event": ref}),
                                 self.run_command("event-remove", {"event": ref})):
                    self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.items(), before)

    def test_stale_remove_button_for_a_removed_event(self):
        self.add()
        ref = self.ref()
        self.press(f"event-remove|{ref}")
        response = self.press(f"event-remove|{ref}")
        self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(response["type"], DiscordCallbackType.UPDATE_MESSAGE)

    def test_stale_edit_details_button_for_a_removed_event(self):
        self.add()
        ref = self.ref()
        self.press(f"event-remove|{ref}")
        response = self.press(f"event-details|{ref}")
        self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)

    def test_modal_submit_for_a_deleted_event_does_not_recreate_it(self):
        self.add()
        ref = self.ref()
        modal = self.run_command("event-edit", {"event": ref})
        self.press(f"event-remove|{ref}")
        response = self.submit(modal["data"]["custom_id"], ONLINE_DETAILS)
        self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.events(), [])

    def test_event_removed_between_read_and_save_is_not_recreated(self):
        self.add()
        ref = self.ref()
        organizer_id, event_id = ref.split("|")
        modal = self.run_command("event-edit", {"event": ref})
        real_get = event_commands.db_helper.get_event_or_fail

        def get_then_delete(*args):
            found = real_get(*args)
            self.table.delete_item(Key={"PK": f"ORG#{organizer_id}", "SK": f"EVENT#{event_id}"})
            return found

        with patch.object(event_commands.db_helper, "get_event_or_fail", side_effect=get_then_delete):
            response = self.submit(modal["data"]["custom_id"], ONLINE_DETAILS)
        self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.events(), [])

    def test_unknown_button_or_modal_prefix_changes_nothing(self):
        self.add()
        ref = self.ref()
        before = self.items()
        # Well-formed apart from the prefix, so a wrong route would get further than a shape check.
        for response in (self.press("note-delete|x"), self.submit("something-else", ONLINE_DETAILS),
                         self.press(f"event-detail|{ref}"),
                         self.submit(f"event-saved|{ref}|o|0|{ORGANIZER}|Me", ONLINE_DETAILS)):
            self.assertEqual(response["data"]["content"], bot_messages.STALE_INTERACTION)
            self.assert_private(response)
        self.assertEqual(self.items(), before)

    def test_modal_custom_id_sent_as_a_button_changes_nothing(self):
        self.add()
        before = self.items()
        response = self.press(f"event-new|o|0|{ORGANIZER}|Name")
        self.assertEqual(response["data"]["content"], bot_messages.STALE_INTERACTION)
        self.assertEqual(self.items(), before)

    def test_unknown_option_changes_nothing(self):
        self.add()
        before = self.items()
        response = self.run_command("event-edit", {"event": self.ref(), "colour": "red"})
        self.assertEqual(response["data"]["content"], bot_messages.UNKNOWN_OPTION)
        self.assert_private(response)
        self.assertEqual(self.items(), before)


if __name__ == "__main__":
    unittest.main()
