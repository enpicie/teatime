"""The event commands, forms and buttons, driven through bot.py against a
moto-backed table and queue, so dispatch, the access layers and the bad-path
defaults (docs/events-design.md, section 3.7) are exercised the way Discord
would reach them."""
import importlib
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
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
START_AT, END_AT = "2027-02-14T15:00:00Z", "2027-02-17T05:00:00Z"
ICON = "https://images.start.gg/images/tournament/953720/image-icon.jpg"
BANNER = "https://images.start.gg/images/tournament/953720/image-banner.jpg"
IMAGE_FIELDS = ("icon_url", "banner_url")
MAJOR_LINK = "https://www.start.gg/tournament/frosty-faustings-xix-2027"

# What an organizer types in each form, by field key (section 3.4).
SERIES_DETAILS = {"frequency": "Every Monday", "event_url": "https://challonge.com/melty-mondays",
                  "description": "Weekly netplay bracket, all levels welcome.", "community_url": "https://discord.gg/example"}
EVENT_DETAILS = {"event_url": "https://challonge.com/lumina-cup", "starts": "2027-01-15 19:00", "ends": "2027-01-15 23:00",
                 "description": "", "community_url": ""}
MAJOR_DETAILS = {"event_url": f"{MAJOR_LINK}/details", "starts": "", "ends": "", "description": "", "community_url": ""}
DETAILS = {"online-series": SERIES_DETAILS, "online": EVENT_DETAILS, "major": MAJOR_DETAILS, "regional": MAJOR_DETAILS}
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
    # Label components, the shape Discord sends back for the forms Teatime sends.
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
    """{field key: label component} of a form, keyed by the part of each field id before `|`."""
    return {c["component"]["custom_id"].split("|", 1)[0]: c for c in response["data"]["components"]}


def fill(response: dict, typed: dict) -> dict:
    """What Discord sends back on Submit: each field's own custom_id and what was typed in it."""
    return {c["component"]["custom_id"]: typed.get(key, "") for key, c in modal_fields(response).items()}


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
        return sorted((i["PK"], i["SK"], json.dumps(i, sort_keys=True, default=str)) for i in self.table.scan()["Items"])

    def queued(self):
        """The jobs queued since the last call, taken off the queue."""
        messages = self.queue.receive_messages(MaxNumberOfMessages=10)
        for m in messages:
            m.delete()
        return [json.loads(m.body) for m in messages]

    def open_add(self, choice="online-series", name="Melty Mondays", game="aacc", region="north-america",
                 user_id=ORGANIZER, organizer=DEFAULT, **options):
        """The /event-add reply. An online series names NAMED as its organizer
        unless told otherwise; the other types name nobody."""
        if organizer is DEFAULT:
            organizer = NAMED if choice == "online-series" else None
        opts = {"name": name, "type": choice, "game": game, "region": region, **options}
        return self.run_command("event-add", opts, user_id=user_id, organizer=organizer)

    def add(self, choice="online-series", details=None, user_id=ORGANIZER, **kwargs):
        """Adds through the command and its form."""
        modal = self.open_add(choice, user_id=user_id, **kwargs)
        self.assertEqual(modal["type"], DiscordCallbackType.MODAL, modal)
        typed = DETAILS[choice] if details is None else details
        return self.submit(modal["data"]["custom_id"], fill(modal, typed), user_id=user_id)

    def ref(self, user_id=ORGANIZER, index=0):
        mine = sorted((e for e in self.events() if e["PK"] == f"ORG#d{user_id}"), key=lambda e: e["name"])
        return f"d{user_id}|{mine[index]['event_id']}"

    def key(self, ref):
        owner_id, event_id = ref.split("|")
        return {"PK": f"ORG#{owner_id}", "SK": f"EVENT#{event_id}"}

    def assert_private(self, response):
        self.assertEqual(response["data"]["flags"] & 64, 64)
        self.assertEqual(response["data"]["allowed_mentions"], {"parse": []})


class TestAddSeries(EventTestCase):
    def test_add_saves_the_design_record_and_replies_with_edit_details(self):
        response = self.add()

        self.assertEqual(response["type"], DiscordCallbackType.MESSAGE_WITH_SOURCE)
        self.assert_private(response)
        self.assertEqual(response["data"]["content"],
                         "Saved: Melty Mondays (North America, Online series, AACC)\nOrganized by Melty NA · Every Monday")

        [saved] = self.events()
        self.assertEqual(saved["PK"], f"ORG#d{ORGANIZER}")
        self.assertEqual(saved["SK"], f"EVENT#{saved['event_id']}")
        self.assertRegex(saved["event_id"], r"^[a-z0-9]{6}$")
        expected = {"owner_id": f"d{ORGANIZER}", "kind": "series", "type": "online", "games": ["aacc"],
                    "region": "north-america", "name": "Melty Mondays", "organizer_discord_id": NAMED,
                    "organizer_name": "Melty NA", "frequency": "Every Monday",
                    "description": SERIES_DETAILS["description"], "event_url": SERIES_DETAILS["event_url"],
                    "community_url": SERIES_DETAILS["community_url"]}
        self.assertEqual({k: saved[k] for k in expected}, expected)
        for absent in ("start_at", "end_at", *LEGACY_FIELDS):
            self.assertNotIn(absent, saved)
        self.assertEqual(saved["created_at"], saved["updated_at"])

        [row] = response["data"]["components"]
        [edit_button] = row["components"]
        self.assertEqual(edit_button["label"], "Edit details")
        self.assertEqual(edit_button["custom_id"], f"event-details|d{ORGANIZER}|{saved['event_id']}")
        self.assertEqual(self.queued(), [])

    def test_the_series_form_carries_the_name_and_organizer_in_its_field_ids(self):
        modal = self.open_add(region="emea")
        self.assertEqual(modal["data"]["title"], "New online series")
        self.assertEqual(modal["data"]["custom_id"], f"event-new|s|3|a|--|{NAMED}")
        ids = [c["component"]["custom_id"] for c in modal["data"]["components"]]
        self.assertEqual(ids, ["frequency", "event_url", "description|Melty Mondays", "community_url|Melty NA"])
        fields = modal_fields(modal)
        self.assertEqual(fields["frequency"]["description"],
                         "How often this event runs (e.g. First Wed. of the month, Biweekly, etc.)")
        self.assertTrue(fields["frequency"]["component"]["required"])
        self.assertFalse(fields["event_url"]["component"]["required"])

    def test_a_start_gg_link_hands_the_image_lookup_to_the_worker(self):
        for link, slug, short_name in (("https://start.gg/tournament/Melty-Mondays/details", "melty-mondays", None),
                                       ("https://www.start.gg/midweekmelty", None, "midweekmelty")):
            with self.subTest(link=link):
                response = self.add(details={**SERIES_DETAILS, "event_url": link})
                self.assertEqual(response["data"]["content"], bot_messages.SAVING)
                [job] = self.queued()
                details = job["details"]
                self.assertEqual(job["command_name"], "startgg-lookup")
                self.assertEqual((details["kind"], details["event_type"], details["slug"], details["short_name"]),
                                 ("series", "online", slug, short_name))
                self.assertEqual(details["head"],
                                 "Saved: Melty Mondays (North America, Online series, AACC)\nOrganized by Melty NA · Every Monday")
                self.assertEqual(details["tail"], "")

    def test_another_link_replies_at_once(self):
        for link in ("https://challonge.com/melty-mondays", "https://www.start.gg/league/melty-league/details", ""):
            with self.subTest(link=link):
                response = self.add(details={**SERIES_DETAILS, "event_url": link})
                self.assertIn("Organized by Melty NA · Every Monday", response["data"]["content"])
                self.assertEqual(self.queued(), [])

    def test_the_caller_can_name_themselves_as_organizer(self):
        self.add(organizer=ORGANIZER)
        [saved] = self.events()
        self.assertEqual((saved["organizer_discord_id"], saved["organizer_name"]), (ORGANIZER, "Melty NA"))

    def test_a_series_without_an_organizer_gets_a_private_reply_and_no_form(self):
        response = self.open_add(organizer=None)
        self.assertEqual(response["type"], DiscordCallbackType.MESSAGE_WITH_SOURCE)
        self.assertEqual(response["data"]["content"], bot_messages.ORGANIZER_REQUIRED)
        self.assert_private(response)
        self.assertEqual(self.events(), [])

    def test_organizer_option_without_resolved_user_is_refused(self):
        body = command("event-add", {"name": "M", "type": "online-series", "game": "aacc", "region": "emea"},
                       organizer=NAMED)
        del body["data"]["resolved"]
        self.assertEqual(bot.process_bot_command(body, self.aws)["data"]["content"], bot_messages.PICK_ORGANIZER)

    def test_a_time_zone_given_for_a_series_is_noted_as_unused(self):
        response = self.add(timezone="Asia/Tokyo")
        self.assertIn(bot_messages.TIMEZONE_UNUSED, response["data"]["content"])
        self.assertNotIn("start_at", self.events()[0])

    def test_adding_writes_only_event_records(self):
        self.add()
        self.add()
        items = self.table.scan()["Items"]
        self.assertIn(OLD_PROFILE, items)  # the seeded one, untouched
        keys = [(i["PK"], i["SK"][:len("EVENT#")]) for i in items if i != OLD_PROFILE]
        self.assertEqual(keys, [(f"ORG#d{ORGANIZER}", "EVENT#")] * 2)

    def test_bad_choices_get_a_private_reply_and_no_form(self):
        for options, option in (({"type": "weekly"}, "type"), ({"region": "moon"}, "region"),
                                ({"game": "twilumina"}, "game"), ({"timezone": "Mars/Base"}, "time zone")):
            with self.subTest(options=options):
                response = self.open_add(**options)
                self.assertEqual(response["data"]["content"], bot_messages.PICK_FROM_LIST.format(option=option))
                self.assert_private(response)
        self.assertEqual(self.events(), [])

    def test_bad_link_is_dropped_with_the_reason_and_the_rest_is_saved(self):
        response = self.add(details={**SERIES_DETAILS, "event_url": "http://www.start.gg/tournament/x",
                                     "community_url": "https://evil.example/x"})
        content = response["data"]["content"]
        self.assertIn("I left out the event link: it must start with `https://`.", content)
        self.assertIn("I left out the community link: `evil.example` isn't on the list", content)
        self.assertIn("components", response["data"])
        [saved] = self.events()
        self.assertNotIn("event_url", saved)
        self.assertNotIn("community_url", saved)

    def test_startgg_link_is_trimmed_to_the_tournament(self):
        self.add(details={**SERIES_DETAILS, "event_url": "https://start.gg/tournament/Melty-Mondays/register?x=1"})
        self.assertEqual(self.events()[0]["event_url"], "https://www.start.gg/tournament/melty-mondays")

    def test_over_cap_or_missing_required_field_saves_nothing(self):
        for key, value, expected in (("frequency", "x" * 61, "longer than 60"), ("description", "x" * 501, "longer than 500"),
                                     ("frequency", "   ", "Frequency is required")):
            with self.subTest(key=key, value=value[:5]):
                response = self.add(details={**SERIES_DETAILS, key: value})
                self.assertIn(expected, response["data"]["content"])
        self.assertEqual(self.events(), [])

    def test_text_is_stored_as_plain_text(self):
        self.add(name="Melty​  \x07Mondays", details={**SERIES_DETAILS, "description": "line one\nline two\x00"})
        [saved] = self.events()
        self.assertEqual(saved["name"], "Melty Mondays")
        self.assertEqual(saved["description"], "line one\nline two")

    def test_reply_pings_nobody(self):
        response = self.add(name="@everyone night")
        self.assertEqual(response["data"]["allowed_mentions"], {"parse": []})


class TestNames(EventTestCase):
    def test_names_with_the_separator_accents_japanese_and_emoji_save_as_typed(self):
        names = ["Melty | Mondays", "Mêlée Fête", "メルティ杯 🍵"]
        for name in names:
            with self.subTest(name=name):
                self.assertIn(f"Saved: {name} (", self.add(name=name)["data"]["content"])
        self.assertEqual(sorted(e["name"] for e in self.events()), sorted(names))

    def test_an_organizer_name_with_the_separator_survives(self):
        modal = self.run_command("event-add", {"name": "M", "type": "online-series", "game": "aacc", "region": "emea"},
                                 organizer=NAMED, organizer_nick="Melty | NA")
        self.submit(modal["data"]["custom_id"], fill(modal, SERIES_DETAILS))
        self.assertEqual(self.events()[0]["organizer_name"], "Melty | NA")

    def test_a_blank_name_opens_no_form(self):
        response = self.open_add(name="   ")
        self.assertEqual(response["data"]["content"], bot_messages.NAME_BLANK)

    def test_a_name_too_long_for_the_form_opens_no_form(self):
        response = self.open_add(name="🍵" * 80)
        self.assertEqual(response["data"]["content"], bot_messages.NAME_TOO_LONG_FOR_FORM)
        self.assertEqual(self.events(), [])

    def test_an_edited_request_over_the_cap_opens_no_form(self):
        response = self.open_add(name="x" * 81)
        self.assertIn("longer than 80", response["data"]["content"])

    def test_the_name_option_is_required_on_add_and_optional_on_edit(self):
        from commands.command_map import command_map
        for command_name, required in (("event-add", True), ("event-edit", False)):
            [name] = [p.to_dict() for p in command_map[command_name]["params"] if p.name == "name"]
            self.assertEqual((name["required"], name["min_length"], name["max_length"]), (required, 1, 80))


class TestGames(EventTestCase):
    def test_each_choice_is_stored_as_a_list_in_one_order(self):
        for game, stored, label in (("aacc", ["aacc"], "AACC"), ("lumina", ["lumina"], "Type Lumina"),
                                    ("both", ["aacc", "lumina"], "AACC + Type Lumina")):
            with self.subTest(game=game):
                response = self.add(name=f"Event {game}", game=game)
                self.assertIn(f"(North America, Online series, {label})", response["data"]["content"])
                [saved] = [e for e in self.events() if e["name"] == f"Event {game}"]
                self.assertEqual(saved["games"], stored)


class TestAddStandalone(EventTestCase):
    def test_an_online_event_needs_no_organizer_and_stores_typed_dates_in_utc(self):
        response = self.add("online")
        content = response["data"]["content"]
        self.assertEqual(content, "Saved: Melty Mondays (North America, Online event, AACC)"
                                  " · <t:1800057600:f> to <t:1800072000:f>")
        [saved] = self.events()
        self.assertEqual((saved["kind"], saved["type"]), ("standalone", "online"))
        self.assertEqual((saved["start_at"], saved["end_at"]), ("2027-01-16T00:00:00Z", "2027-01-16T04:00:00Z"))
        for absent in ("frequency", "timezone", *ORGANIZER_FIELDS):
            self.assertNotIn(absent, saved)

    def test_an_online_event_keeps_an_organizer_given(self):
        response = self.add("online", organizer=NAMED)
        self.assertIn("\nOrganized by Melty NA · <t:", response["data"]["content"])
        saved = self.events()[0]
        self.assertEqual((saved["organizer_discord_id"], saved["organizer_name"]), (NAMED, "Melty NA"))

    def test_the_standalone_form_names_the_zone_of_its_dates(self):
        for options, region, label in (({}, "north-america", "US Eastern"), ({}, "asia", "Japan"),
                                       ({"timezone": "Europe/London"}, "asia", "UK")):
            with self.subTest(options=options, region=region):
                modal = self.open_add("regional", region=region, **options)
                self.assertEqual(modal["data"]["title"], "New regional")
                ids = [c["component"]["custom_id"] for c in modal["data"]["components"]]
                self.assertEqual(ids, ["event_url", "starts", "ends", "description|Melty Mondays", "community_url|"])
                fields = modal_fields(modal)
                self.assertEqual(fields["starts"]["description"],
                                 f"YYYY-MM-DD HH:MM, 24-hour, {label} time. Leave empty with a start.gg link")
                self.assertEqual(fields["event_url"]["description"], "A start.gg tournament link fills in the dates for you")
                self.assertFalse(any(f["component"]["required"] for f in fields.values()))
        self.assertEqual(self.open_add("online")["data"]["title"], "New online event")
        self.assertEqual(self.open_add("major")["data"]["title"], "New major")

    def test_a_time_zone_option_changes_how_dates_are_read(self):
        self.add("online", timezone="Asia/Tokyo")
        self.assertEqual(self.events()[0]["start_at"], "2027-01-15T10:00:00Z")

    def test_a_time_zone_given_where_start_gg_supplies_the_dates_gets_no_note(self):
        self.add("major", timezone="Asia/Tokyo")
        [job] = self.queued()
        self.assertNotIn(bot_messages.TIMEZONE_UNUSED, job["details"]["tail"])

    def test_a_major_with_a_start_gg_link_and_no_dates_goes_to_the_worker(self):
        response = self.add("major")
        self.assertEqual(response["data"]["content"], bot_messages.SAVING)
        self.assert_private(response)
        [saved] = self.events()
        self.assertEqual((saved["kind"], saved["type"], saved["event_url"]), ("standalone", "major", MAJOR_LINK))
        for absent in ("start_at", "end_at", "frequency", "description", "community_url", *ORGANIZER_FIELDS):
            self.assertNotIn(absent, saved)
        [job] = self.queued()
        details = job["details"]
        self.assertEqual(job["event_body"]["token"], "interaction-token")
        self.assertEqual((details["owner_id"], details["event_id"]), (f"d{ORGANIZER}", saved["event_id"]))
        self.assertEqual((details["kind"], details["event_type"], details["slug"]),
                         ("standalone", "major", "frosty-faustings-xix-2027"))
        self.assertEqual(details["head"], "Saved: Melty Mondays (North America, Major, AACC)")
        self.assertEqual(details["tail"], "")
        self.assertEqual(details["components"][0]["components"][0]["custom_id"], f"event-details|{self.ref()}")
        self.assertEqual((details["start_at"], details["end_at"]), (None, None))

    def test_typed_dates_with_a_start_gg_link_are_saved_and_sent_for_the_reply(self):
        self.add("major", details={**MAJOR_DETAILS, "starts": "2027-02-14 10:00"})
        [saved] = self.events()
        self.assertEqual(saved["start_at"], START_AT)
        [job] = self.queued()
        self.assertEqual(job["details"]["start_at"], START_AT)

    def test_a_short_link_goes_to_the_worker_to_be_resolved(self):
        response = self.add("regional", details={**MAJOR_DETAILS, "event_url": "https://www.start.gg/House-Party/details"})
        self.assertEqual(response["data"]["content"], bot_messages.SAVING)
        self.assertEqual(self.events()[0]["event_url"], "https://www.start.gg/house-party")
        [job] = self.queued()
        self.assertEqual((job["details"]["slug"], job["details"]["short_name"]), (None, "house-party"))

    def test_a_major_with_no_link_and_no_dates_is_saved_and_the_reply_says_why(self):
        response = self.add("major", details={**MAJOR_DETAILS, "event_url": ""})
        self.assertIn(bot_messages.NO_DATES, response["data"]["content"])
        self.assertEqual(response["data"]["components"][0]["components"][0]["label"], "Edit details")
        self.assertNotIn("start_at", self.events()[0])
        self.assertEqual(self.queued(), [])

    def test_a_major_on_tonamel_with_typed_dates_is_listed(self):
        response = self.add("major", details={**MAJOR_DETAILS, "event_url": "https://tonamel.com/competition/x",
                                              "starts": "2027-02-14", "ends": "2027-02-16"})
        self.assertNotIn("No dates", response["data"]["content"])
        saved = self.events()[0]
        self.assertEqual((saved["start_at"], saved["end_at"]), ("2027-02-14T05:00:00Z", "2027-02-17T04:59:00Z"))

    def test_bad_dates_are_noted_and_never_refuse_the_save(self):
        cases = {
            "a bad start": ({"starts": "soon"}, bot_messages.BAD_START.format(value="soon"), None),
            "a bad end": ({"ends": "late"}, bot_messages.BAD_END.format(value="late"), "2027-01-16T00:00:00Z"),
            "an end before the start": ({"ends": "2027-01-15 18:00"}, bot_messages.END_BEFORE_START, "2027-01-16T00:00:00Z"),
            "an end alone": ({"starts": ""}, bot_messages.END_WITHOUT_START, None),
            "a past start": ({"starts": "2020-01-15 19:00", "ends": ""}, bot_messages.START_PASSED, "2020-01-16T00:00:00Z"),
        }
        for case, (typed, note, end_at) in cases.items():
            with self.subTest(case=case):
                response = self.add("online", name=case, details={**EVENT_DETAILS, **typed})
                self.assertIn(note, response["data"]["content"])
                [saved] = [e for e in self.events() if e["name"] == case]
                self.assertEqual(saved.get("end_at"), end_at)

    def test_an_organizer_given_for_a_major_or_regional_is_not_saved_and_the_reply_says_so(self):
        response = self.add("major", organizer=NAMED)
        [job] = self.queued()
        self.assertIn(bot_messages.ORGANIZER_NOT_LISTED, job["details"]["tail"])
        response = self.add("regional", name="Regional", organizer=NAMED,
                            details={**MAJOR_DETAILS, "event_url": "https://challonge.com/abc"})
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
                    response = self.open_add(user_id=user_id)
                    self.assertEqual(response["data"]["content"], bot_messages.NOT_SET_UP)
                    self.assert_private(response)
        self.assertEqual(self.events(), [])

    def test_caller_without_the_role_is_refused_everywhere(self):
        self.add()
        ref = self.ref()
        before = self.items()
        refusals = [
            self.run_command("event-add", {"name": "x", "type": "online", "game": "aacc", "region": "emea"},
                             user_id=OTHER, roles=[]),
            self.run_command("event-list", {}, user_id=OTHER, roles=["111"]),
            self.run_command("event-edit", {"event": ref}, user_id=OTHER, roles=[]),
            self.submit(f"event-new|o|0|a|--|{OTHER}", {"description|Other": "", "community_url|Other": ""}, user_id=OTHER, roles=[]),
            self.press(f"event-remove|{ref}", user_id=OTHER, roles=[]),
        ]
        for response in refusals:
            self.assertEqual(response["data"]["content"], bot_messages.REQUIRE_ORGANIZER_ROLE)
        self.assertEqual(self.items(), before)

    def test_dm_is_refused_even_for_an_admin(self):
        response = self.run_command("event-list", {}, user_id=ADMIN, dm=True)
        self.assertEqual(response["data"]["content"], bot_messages.REQUIRE_ORGANIZER_ROLE)

    def test_admin_passes_without_the_role(self):
        modal = self.run_command("event-add", {"name": "M", "type": "online-series", "game": "aacc", "region": "emea"},
                                 user_id=ADMIN, roles=[], organizer=NAMED)
        response = self.submit(modal["data"]["custom_id"], fill(modal, SERIES_DETAILS), user_id=ADMIN, roles=[])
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
        self.add(user_id=OTHER, name="Other Fridays")
        response = bot.process_input_autocomplete(autocomplete("event-edit", "event", ""), self.aws)
        self.assertEqual([c["name"] for c in response["data"]["choices"]],
                         ["Melty Mondays (North America, Online series, AACC)"])
        self.assertEqual(response["data"]["choices"][0]["value"], self.ref())

    def test_admin_pick_list_shows_every_event(self):
        self.add()
        self.add(user_id=OTHER, name="Other Fridays")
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
            self.submit(f"event-save|{theirs}|s|0|a|--|{ORGANIZER}",
                        {"frequency": "Weekly", "description|Hijacked": "", "community_url|Me": ""}),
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
        modal = self.run_command("event-edit", {"event": theirs, "name": "Renamed"}, user_id=ADMIN, roles=[])
        response = self.submit(modal["data"]["custom_id"], fill(modal, SERIES_DETAILS), user_id=ADMIN, roles=[])
        self.assertIn("Saved: Renamed", response["data"]["content"])
        self.assertEqual(self.events()[0]["PK"], f"ORG#d{OTHER}")
        response = self.press(f"event-remove|{theirs}", user_id=ADMIN, roles=[])
        self.assertEqual(response["data"]["content"], "Removed Renamed.")
        self.assertEqual(self.events(), [])


class TestEdit(EventTestCase):
    def edit(self, options=None, details=None, **kwargs):
        modal = self.run_command("event-edit", {"event": self.ref(), **(options or {})}, **kwargs)
        self.assertEqual(modal["type"], DiscordCallbackType.MODAL, modal)
        return modal, self.submit(modal["data"]["custom_id"], fill(modal, details or {}))

    def test_edit_opens_the_prefilled_form(self):
        self.add()
        response = self.run_command("event-edit", {"event": self.ref()})
        self.assertEqual(response["data"]["title"], "Edit online series")
        self.assertEqual(response["data"]["custom_id"], f"event-save|{self.ref()}|s|0|a|--|{NAMED}")
        values = {k: f["component"].get("value") for k, f in modal_fields(response).items()}
        self.assertEqual(values, SERIES_DETAILS)

    def test_edit_submit_replaces_the_text_fields_and_keeps_the_rest(self):
        self.add()
        created = self.events()[0]["created_at"]
        _, response = self.edit(details={"frequency": "Biweekly"})
        self.assertIn("Saved: Melty Mondays", response["data"]["content"])
        [saved] = self.events()
        self.assertEqual((saved["frequency"], saved["games"], saved["organizer_discord_id"]), ("Biweekly", ["aacc"], NAMED))
        for cleared in ("description", "event_url", "community_url"):
            self.assertNotIn(cleared, saved)
        self.assertEqual(saved["created_at"], created)

    def test_options_are_saved_on_submit_only(self):
        self.add()
        modal = self.run_command("event-edit", {"event": self.ref(), "region": "asia", "name": "Melty Tuesdays",
                                                "game": "both"}, organizer=OTHER, organizer_nick="Melty Asia")
        self.assertEqual(self.events()[0]["region"], "north-america")  # nothing saved until Submit
        self.submit(modal["data"]["custom_id"], fill(modal, SERIES_DETAILS))
        [saved] = self.events()
        self.assertEqual((saved["region"], saved["name"], saved["games"], saved["organizer_discord_id"],
                          saved["organizer_name"]), ("asia", "Melty Tuesdays", ["aacc", "lumina"], OTHER, "Melty Asia"))

    def test_changing_a_series_to_a_major_switches_the_form_and_drops_frequency_and_organizer(self):
        self.add()
        modal, response = self.edit({"type": "major"}, {"event_url": MAJOR_LINK})
        self.assertEqual(list(modal_fields(modal)), ["event_url", "starts", "ends", "description", "community_url"])
        self.assertEqual(modal["data"]["title"], "Edit major")
        self.assertEqual(response["data"]["content"], bot_messages.SAVING)
        [saved] = self.events()
        self.assertEqual((saved["kind"], saved["type"]), ("standalone", "major"))
        for absent in ("frequency", *ORGANIZER_FIELDS):
            self.assertNotIn(absent, saved)
        [job] = self.queued()
        self.assertNotIn(bot_messages.ORGANIZER_NOT_LISTED, job["details"]["tail"])

    def test_changing_a_major_to_a_series_without_an_organizer_changes_nothing(self):
        self.add("major")
        before = self.items()
        response = self.run_command("event-edit", {"event": self.ref(), "type": "online-series"})
        self.assertEqual(response["data"]["content"], bot_messages.ORGANIZER_REQUIRED)
        self.assert_private(response)
        self.assertEqual(self.items(), before)

    def test_changing_a_major_to_a_series_drops_its_dates(self):
        self.add("major", details={**MAJOR_DETAILS, "event_url": "https://challonge.com/x", "starts": "2027-02-14 10:00"})
        _, response = self.edit({"type": "online-series"}, SERIES_DETAILS, organizer=NAMED)
        [saved] = self.events()
        self.assertEqual((saved["kind"], saved["frequency"]), ("series", "Every Monday"))
        for absent in ("start_at", "end_at"):
            self.assertNotIn(absent, saved)

    def test_an_online_event_without_an_organizer_can_become_a_major(self):
        self.add("online")
        _, response = self.edit({"type": "major"}, EVENT_DETAILS)
        self.assertIn("Saved: Melty Mondays (North America, Major, AACC)", response["data"]["content"])

    def test_re_saving_unchanged_dates_in_another_zone_keeps_them(self):
        self.add("online")
        stored = self.events()[0]
        modal = self.run_command("event-edit", {"event": self.ref(), "timezone": "Europe/Paris"})
        fields = modal_fields(modal)
        self.assertEqual((fields["starts"]["component"]["value"], fields["ends"]["component"]["value"]),
                         ("2027-01-16 01:00", "2027-01-16 05:00"))
        self.assertIn("Central Europe", fields["starts"]["description"])
        prefilled = {k: f["component"].get("value", "") for k, f in fields.items()}
        self.submit(modal["data"]["custom_id"], fill(modal, prefilled))
        [saved] = self.events()
        self.assertEqual((saved["start_at"], saved["end_at"]), (stored["start_at"], stored["end_at"]))

    def _major_with_dates(self):
        """A major as the worker leaves it: dates and both images."""
        self.add("major")
        self.table.update_item(Key=self.key(self.ref()),
                               UpdateExpression="SET start_at = :s, end_at = :e, icon_url = :i, banner_url = :b",
                               ExpressionAttributeValues={":s": START_AT, ":e": END_AT, ":i": ICON, ":b": BANNER})
        self.queued()

    def test_editing_a_major_keeps_its_images_and_looks_it_up_again(self):
        self._major_with_dates()
        modal = self.run_command("event-edit", {"event": self.ref(), "name": "Renamed"})
        prefilled = {k: f["component"].get("value", "") for k, f in modal_fields(modal).items()}
        self.assertEqual(prefilled["starts"], "2027-02-14 10:00")
        self.submit(modal["data"]["custom_id"], fill(modal, prefilled))
        saved = self.events()[0]
        self.assertEqual((saved["start_at"], saved["end_at"]), (START_AT, END_AT))
        self.assertEqual((saved["icon_url"], saved["banner_url"]), (ICON, BANNER))
        jobs = self.queued()
        self.assertEqual(jobs[-1]["details"]["slug"], "frosty-faustings-xix-2027")
        self.assertNotIn("images.start.gg", json.dumps(jobs[-1]["details"]))

    def test_changing_a_majors_link_clears_its_images(self):
        self._major_with_dates()
        _, response = self.edit(details={**MAJOR_DETAILS, "event_url": "https://www.start.gg/tournament/evo-2027"})
        self.assertEqual(response["data"]["content"], bot_messages.SAVING)
        saved = self.events()[0]
        for absent in ("start_at", *IMAGE_FIELDS):
            self.assertNotIn(absent, saved)
        [job] = self.queued()
        self.assertEqual(job["details"]["slug"], "evo-2027")

    def test_edit_details_button_opens_the_form(self):
        self.add()
        response = self.press(f"event-details|{self.ref()}")
        self.assertEqual(response["type"], DiscordCallbackType.MODAL)
        self.assertEqual(response["data"]["custom_id"], f"event-save|{self.ref()}|s|0|a|--|{NAMED}")

    def test_bad_choice_on_edit_opens_no_form(self):
        self.add()
        before = self.items()
        for options in ({"type": "weekly"}, {"region": "moon"}, {"game": "x"}, {"timezone": "x"}, {"name": " "}):
            with self.subTest(options=options):
                response = self.run_command("event-edit", {"event": self.ref(), **options})
                self.assertEqual(response["type"], DiscordCallbackType.MESSAGE_WITH_SOURCE)
        self.assertEqual(self.items(), before)


class TestRecordsToFix(EventTestCase):
    """Records with no or unknown kind, type, games or region: the three live
    events before migration, or a hand edit (section 2.7)."""
    def put(self, event_id="old001", owner=ORGANIZER, **attributes):
        item = {"PK": f"ORG#d{owner}", "SK": f"EVENT#{event_id}", "event_id": event_id, "type": "online",
                "region": "north-america", "name": "Midweek Melting", "frequency": "Weekly",
                "organizer_discord_id": NAMED, "organizer_name": "Melty NA",
                "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z", **attributes}
        self.table.put_item(Item=item)
        return f"d{owner}|{event_id}"

    def test_the_owner_still_lists_picks_and_removes_them(self):
        ref = self.put()
        self.assertIn("- Midweek Melting (North America, online, no game): Weekly",
                      self.run_command("event-list", {})["data"]["content"])
        choices = bot.process_input_autocomplete(autocomplete("event-edit", "event", ""), self.aws)["data"]["choices"]
        self.assertEqual([c["value"] for c in choices], [ref])
        self.assertEqual(self.press(f"event-remove|{ref}")["data"]["content"], "Removed Midweek Melting.")

    def test_editing_one_asks_for_each_missing_option_in_turn_and_changes_nothing(self):
        ref = self.put()
        before = self.items()
        for options, field in (({}, "type"), ({"type": "online-series"}, "game")):
            with self.subTest(options=options):
                response = self.run_command("event-edit", {"event": ref, **options})
                self.assertEqual(response["data"]["content"], bot_messages.NEEDS_OPTION.format(field=field, option=field))
        self.assertEqual(self.press(f"event-details|{ref}")["data"]["content"],
                         bot_messages.NEEDS_OPTION.format(field="type", option="type"))
        self.put(event_id="old002", kind="series", games=["aacc"], region="moon")
        response = self.run_command("event-edit", {"event": f"d{ORGANIZER}|old002"})
        self.assertEqual(response["data"]["content"], bot_messages.NEEDS_OPTION.format(field="region", option="region"))
        self.assertEqual(len(self.items()), len(before) + 1)

    def test_the_options_fix_it(self):
        ref = self.put(organizer_id=f"d{ORGANIZER}", host_name="Old Host")
        modal = self.run_command("event-edit", {"event": ref, "type": "online-series", "game": "aacc"})
        self.submit(modal["data"]["custom_id"], fill(modal, SERIES_DETAILS))
        [saved] = self.events()
        self.assertEqual((saved["kind"], saved["games"], saved["organizer_discord_id"]), ("series", ["aacc"], NAMED))
        for gone in LEGACY_FIELDS:
            self.assertNotIn(gone, saved)

    def test_someone_else_still_cannot_touch_them(self):
        ref = self.put(owner=OTHER)
        before = self.items()
        for response in (self.run_command("event-edit", {"event": ref}), self.press(f"event-remove|{ref}")):
            self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.items(), before)


class TestRemoveAndList(EventTestCase):
    def test_remove_asks_first_then_removes_on_the_button(self):
        self.add()
        question = self.run_command("event-remove", {"event": self.ref()})
        self.assertEqual(question["data"]["content"], "Remove Melty Mondays?")
        remove_button, cancel_button = question["data"]["components"][0]["components"]
        self.assertEqual((remove_button["label"], remove_button["style"]), ("Remove", 4))
        response = self.press(remove_button["custom_id"])
        self.assertEqual(response["type"], DiscordCallbackType.UPDATE_MESSAGE)
        self.assertEqual(response["data"]["content"], "Removed Melty Mondays.")
        self.assertEqual(response["data"]["components"], [])
        self.assertEqual(self.events(), [])

    def test_cancel_changes_nothing(self):
        self.add()
        before = self.items()
        self.assertEqual(self.press("event-cancel")["data"]["content"], bot_messages.REMOVE_CANCELLED)
        self.assertEqual(self.items(), before)

    def test_list_shows_only_the_callers_events_with_their_type_and_games(self):
        self.add()
        self.add("major", name="Frosty Faustings XIX", game="both")
        self.add(user_id=OTHER, name="Other Fridays")
        content = self.run_command("event-list", {})["data"]["content"]
        self.assertEqual(content, "Your events:\n"
                                  "- Frosty Faustings XIX (North America, Major, AACC + Type Lumina): no dates yet\n"
                                  "- Melty Mondays (North America, Online series, AACC): Every Monday")

    def test_list_with_no_events(self):
        self.assertEqual(self.run_command("event-list", {})["data"]["content"], bot_messages.NO_EVENTS)


class TestBadPaths(EventTestCase):
    def test_unknown_or_malformed_event_ids_change_nothing(self):
        self.add()
        before = self.items()
        for ref in (f"d{ORGANIZER}|nosuch", "garbage", f"d{ORGANIZER}|../x", "", f"d{ORGANIZER}|a|b", "d1|abcdef"):
            with self.subTest(ref=ref):
                for response in (self.run_command("event-edit", {"event": ref}),
                                 self.run_command("event-remove", {"event": ref})):
                    self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.items(), before)

    def test_stale_buttons_for_a_removed_event(self):
        self.add()
        ref = self.ref()
        self.press(f"event-remove|{ref}")
        response = self.press(f"event-remove|{ref}")
        self.assertEqual((response["type"], response["data"]["content"]),
                         (DiscordCallbackType.UPDATE_MESSAGE, bot_messages.EVENT_NOT_FOUND))
        self.assertEqual(self.press(f"event-details|{ref}")["data"]["content"], bot_messages.EVENT_NOT_FOUND)

    def test_a_form_submitted_for_a_removed_event_does_not_recreate_it(self):
        self.add()
        ref = self.ref()
        modal = self.run_command("event-edit", {"event": ref})
        self.press(f"event-remove|{ref}")
        response = self.submit(modal["data"]["custom_id"], fill(modal, SERIES_DETAILS))
        self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.events(), [])

    def test_event_removed_between_read_and_save_is_not_recreated(self):
        self.add()
        ref = self.ref()
        modal = self.run_command("event-edit", {"event": ref})
        real_get = event_commands.db_helper.get_event_or_fail

        def get_then_delete(*args):
            found = real_get(*args)
            self.table.delete_item(Key=self.key(ref))
            return found

        with patch.object(event_commands.db_helper, "get_event_or_fail", side_effect=get_then_delete):
            response = self.submit(modal["data"]["custom_id"], fill(modal, SERIES_DETAILS))
        self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.events(), [])

    def test_tampered_forms_save_nothing(self):
        self.add()
        ref = self.ref()
        before = self.items()
        cases = {
            "a bad type code": (f"event-new|x|0|a|--|{NAMED}", bot_messages.PICK_FROM_LIST.format(option="type")),
            "a series without its organizer": ("event-new|s|0|a|--|", bot_messages.ORGANIZER_REQUIRED),
            "a 1.1.8 new form": (f"event-new|o|0|{NAMED}|Name", bot_messages.STALE_INTERACTION),
            "a 1.1.8 edit form": (f"event-save|{ref}|o|0|{NAMED}|Me", bot_messages.STALE_INTERACTION),
            "a 1.1.8 form with | in its organizer": (f"event-new|o|0|{NAMED}|Melty | NA", bot_messages.STALE_INTERACTION),
        }
        for case, (custom_id, expected) in cases.items():
            with self.subTest(case=case):
                response = self.submit(custom_id, {"frequency": "Weekly", "description|Name": "", "community_url|Melty NA": ""})
                self.assertEqual(response["data"]["content"], expected)
        response = self.submit(f"event-new|s|0|a|--|{NAMED}", {"frequency": "Weekly", "description": "", "community_url": ""})
        self.assertEqual(response["data"]["content"], bot_messages.STALE_INTERACTION)
        self.assertEqual(self.items(), before)

    def test_unknown_button_or_modal_prefix_changes_nothing(self):
        self.add()
        ref = self.ref()
        before = self.items()
        # Well-formed apart from the prefix, so a wrong route would get further than a shape check.
        for response in (self.press("note-delete|x"), self.submit("something-else", {}),
                         self.press(f"event-detail|{ref}"),
                         self.submit(f"event-saved|{ref}|s|0|a|--|{NAMED}", {"description|M": "", "community_url|N": ""})):
            self.assertEqual(response["data"]["content"], bot_messages.STALE_INTERACTION)
            self.assert_private(response)
        self.assertEqual(self.items(), before)

    def test_a_form_custom_id_sent_as_a_button_changes_nothing(self):
        self.add()
        before = self.items()
        response = self.press(f"event-new|s|0|a|--|{NAMED}")
        self.assertEqual(response["data"]["content"], bot_messages.STALE_INTERACTION)
        self.assertEqual(self.items(), before)

    def test_unknown_option_changes_nothing(self):
        self.add()
        before = self.items()
        response = self.run_command("event-edit", {"event": self.ref(), "colour": "red"})
        self.assertEqual(response["data"]["content"], bot_messages.UNKNOWN_OPTION)
        self.assertEqual(self.items(), before)

    def test_a_year_at_the_end_of_the_calendar_is_a_bad_date_not_an_error(self):
        for starts, ends, zone in (("0001-01-01", "", "Asia/Tokyo"), ("2027-01-15", "9999-12-31", "America/New_York")):
            with self.subTest(starts=starts, ends=ends):
                response = self.add("online", name=starts + ends, timezone=zone,
                                    details={**EVENT_DETAILS, "starts": starts, "ends": ends})
                self.assertNotEqual(response["data"]["content"], bot_messages.GENERAL_ERROR)
                note = bot_messages.BAD_START.format(value=starts) if starts.startswith("0001") \
                    else bot_messages.BAD_END.format(value=ends)
                self.assertIn(note, response["data"]["content"])

    def test_a_short_organizer_id_is_refused(self):
        response = self.open_add(organizer="1234567890")
        self.assertEqual(response["data"]["content"], bot_messages.PICK_ORGANIZER)

    def test_a_start_in_the_past_is_judged_against_now(self):
        yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
        response = self.add("online", details={**EVENT_DETAILS, "starts": yesterday, "ends": ""}, timezone="UTC")
        self.assertIn(bot_messages.START_PASSED, response["data"]["content"])


if __name__ == "__main__":
    unittest.main()
