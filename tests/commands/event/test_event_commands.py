"""The series and event commands, forms and buttons, driven through bot.py
against a moto-backed table and queue, so dispatch, the access layers and the
bad-path defaults (docs/events-design.md, "Replies for every bad path") are exercised the way
Discord would reach them. After every test, every record the bot wrote is
checked against the record invariant ("The record invariant")."""
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

import boto3
from botocore.exceptions import ClientError, EndpointConnectionError
from moto import mock_aws

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")

import bot
import commands.event.event_commands as event_commands
import commands.event.event_helper as event_helper
import tests.record_invariant as record_invariant
import utils.bot_messages as bot_messages
from enums import DiscordCallbackType

ROLE_ID = "555000000000000000"
ORGANIZER = "100000000000000001"
OTHER = "200000000000000002"
ADMIN = "900000000000000009"
NICK = "Melty NA"  # the caller's server nickname, their display name
START_AT, END_AT = "2027-02-14T15:00:00Z", "2027-02-17T05:00:00Z"
ICON = "https://images.start.gg/images/tournament/953720/image-icon.jpg"
BANNER = "https://images.start.gg/images/tournament/953720/image-banner.jpg"
IMAGE_FIELDS = ("icon_url", "banner_url")
MAJOR_LINK = "https://www.start.gg/tournament/frosty-faustings-xix-2027"

# What an organizer enters in each form, by field key ("Forms").
SERIES_DETAILS = {"frequency": "Every Monday", "event_url": "https://challonge.com/melty-mondays",
                  "description": "Weekly netplay bracket, all levels welcome.",
                  "community_url": "https://discord.gg/example"}
ONLINE_DETAILS = {"event_url": "https://challonge.com/lumina-cup", "starts": "2027-01-15 19:00",
                  "ends": "2027-01-15 23:00", "timezone": "America/New_York", "description": ""}
MAJOR_DETAILS = {"event_url": f"{MAJOR_LINK}/details", "description": "", "community_url": ""}
DETAILS = {"online": ONLINE_DETAILS, "major": MAJOR_DETAILS, "regional": MAJOR_DETAILS}
CONFIG_KEY = {"PK": "CONFIG", "SK": "CONFIG"}
OLD_PROFILE = {"PK": f"ORG#d{ORGANIZER}", "SK": "PROFILE", "organizer_id": f"d{ORGANIZER}", "name": "melty-na"}


def _body(user_id: str, data: dict, interaction_type: int, roles=None, dm=False, nick=NICK) -> dict:
    body = {"type": interaction_type, "channel_id": "400000000000000004", "data": data,
            "application_id": "1577053139000102973", "token": "interaction-token"}
    if dm:
        body["user"] = {"id": user_id, "username": "dmuser"}
    else:
        body["guild_id"] = "500000000000000005"
        body["member"] = {"user": {"id": user_id, "username": f"user{user_id[-2:]}", "global_name": f"Global {user_id[-2:]}"},
                          "nick": nick, "roles": [ROLE_ID] if roles is None else roles, "permissions": "0"}
    return body


def command(name: str, options: dict, user_id=ORGANIZER, roles=None, dm=False) -> dict:
    data = {"name": name, "options": [{"name": k, "type": 3, "value": v} for k, v in options.items()]}
    return _body(user_id, data, 2, roles, dm)


def modal_submit(custom_id: str, values: dict, user_id=ORGANIZER, roles=None, nick=NICK) -> dict:
    """Label components, the shape Discord sends back: a text input's `value`,
    a select's `values` (Component Reference)."""
    def component(i, key, value):
        if key == event_helper.TIMEZONE:
            return {"type": 3, "id": i + 10, "custom_id": key, "values": [value] if value else []}
        return {"type": 4, "id": i + 10, "custom_id": key, "value": value}
    data = {"custom_id": custom_id, "components": [
        {"type": 18, "id": i, "component": component(i, k, v)} for i, (k, v) in enumerate(values.items())]}
    return _body(user_id, data, 5, roles, nick=nick)


def button(custom_id: str, user_id=ORGANIZER, roles=None) -> dict:
    return _body(user_id, {"custom_id": custom_id, "component_type": 2}, 3, roles)


def autocomplete(name: str, focused: str, typed: str, user_id=ORGANIZER, roles=None) -> dict:
    data = {"name": name, "options": [{"name": focused, "type": 3, "value": typed, "focused": True}]}
    return _body(user_id, data, 4, roles)


def modal_fields(response: dict) -> dict:
    """{field custom_id: label component} of a form."""
    return {c["component"]["custom_id"]: c for c in response["data"]["components"]}


def prefilled(response: dict) -> dict:
    """What a form shows when it opens: each text field's value, the select's default."""
    shown = {}
    for key, label in modal_fields(response).items():
        component = label["component"]
        if "options" in component:
            shown[key] = next((o["value"] for o in component["options"] if o.get("default")), "")
        else:
            shown[key] = component.get("value", "")
    return shown


def fill(response: dict, typed: dict) -> dict:
    """What Discord sends back on Submit for this form: each field, with what was entered."""
    return {key: typed.get(key, "") for key in modal_fields(response)}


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
        self.set_config(ROLE_ID, [ADMIN])
        self.table.put_item(Item=OLD_PROFILE)
        # Records a test puts by hand, which the invariant doesn't cover.
        self.seeded = set()
        self.addCleanup(self.check_every_record_the_bot_wrote)

    def check_every_record_the_bot_wrote(self):
        for item in self.events():
            if item["event_id"] not in self.seeded:
                with self.subTest(invariant=item["event_id"]):
                    record_invariant.assert_clean(self, item)

    def put_config(self, **attributes):
        """The config item as someone editing it by hand leaves it."""
        self.table.put_item(Item={**CONFIG_KEY, **attributes})

    def set_config(self, role_id, admin_ids):
        """A well-formed config item: the organizer role and the admins."""
        self.put_config(organizer_role_id=role_id, admin_discord_ids=list(admin_ids))

    def run_command(self, name, options, **kwargs):
        return bot.process_bot_command(command(name, options, **kwargs), self.aws)

    def submit(self, custom_id, values, **kwargs):
        return bot.process_modal_submit(modal_submit(custom_id, values, **kwargs), self.aws)

    def press(self, custom_id, **kwargs):
        return bot.process_component(button(custom_id, **kwargs), self.aws)

    def events(self):
        return [i for i in self.table.scan()["Items"] if i["SK"].startswith("EVENT#")]

    def items(self):
        return sorted(json.dumps(i, sort_keys=True, default=str) for i in self.table.scan()["Items"])

    def queued(self):
        """The jobs queued since the last call, taken off the queue."""
        messages = self.queue.receive_messages(MaxNumberOfMessages=10)
        for m in messages:
            m.delete()
        return [json.loads(m.body) for m in messages]

    def open_series(self, name="Melty Mondays", game="aacc", region="north-america", user_id=ORGANIZER, **kwargs):
        return self.run_command("series-add", {"name": name, "game": game, "region": region}, user_id=user_id, **kwargs)

    def open_event(self, event_type="online", name="Melty Mondays", game="aacc", region="north-america",
                   user_id=ORGANIZER, **kwargs):
        options = {"name": name, "type": event_type, "game": game, "region": region}
        return self.run_command("event-add", options, user_id=user_id, **kwargs)

    def add_series(self, details=None, user_id=ORGANIZER, nick=NICK, **kwargs):
        modal = self.open_series(user_id=user_id, **kwargs)
        self.assertEqual(modal["type"], DiscordCallbackType.MODAL, modal)
        return self.submit(modal["data"]["custom_id"], fill(modal, SERIES_DETAILS if details is None else details),
                           user_id=user_id, nick=nick)

    def add_event(self, event_type="online", details=None, user_id=ORGANIZER, **kwargs):
        modal = self.open_event(event_type, user_id=user_id, **kwargs)
        self.assertEqual(modal["type"], DiscordCallbackType.MODAL, modal)
        typed = DETAILS[event_type] if details is None else details
        return self.submit(modal["data"]["custom_id"], fill(modal, typed), user_id=user_id)

    def ref(self, user_id=ORGANIZER, index=0):
        mine = sorted((e for e in self.events() if e["PK"] == f"ORG#d{user_id}"), key=lambda e: e["name"])
        return f"d{user_id}|{mine[index]['event_id']}"

    def key(self, ref):
        owner_id, event_id = ref.split("|")
        return {"PK": f"ORG#{owner_id}", "SK": f"EVENT#{event_id}"}

    def put_by_hand(self, event_id, owner=ORGANIZER, **attributes):
        """A record written outside the bot: the live ones before migration, or a hand edit."""
        self.seeded.add(event_id)
        item = {"PK": f"ORG#d{owner}", "SK": f"EVENT#{event_id}", "event_id": event_id,
                "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z", **attributes}
        self.table.put_item(Item=item)
        return f"d{owner}|{event_id}"

    def choices(self, command_name, option, user_id=ORGANIZER, roles=None):
        response = bot.process_input_autocomplete(autocomplete(command_name, option, "", user_id=user_id, roles=roles), self.aws)
        return response["data"]["choices"]

    def assert_private(self, response):
        self.assertEqual(response["data"]["flags"] & 64, 64)
        self.assertEqual(response["data"]["allowed_mentions"], {"parse": []})


class TestSeries(EventTestCase):
    def test_add_saves_the_record_with_its_creator_as_organizer(self):
        response = self.add_series()
        self.assertEqual(response["type"], DiscordCallbackType.MESSAGE_WITH_SOURCE)
        self.assert_private(response)
        self.assertEqual(response["data"]["content"],
                         "Saved: Melty Mondays (North America, Online series, AACC)\nOrganized by Melty NA · Every Monday")
        [saved] = self.events()
        expected = {"owner_id": f"d{ORGANIZER}", "kind": "series", "type": "online", "games": ["aacc"],
                    "region": "north-america", "name": "Melty Mondays", "organizer_discord_id": ORGANIZER,
                    "organizer_name": NICK, "frequency": "Every Monday", "description": SERIES_DETAILS["description"],
                    "event_url": SERIES_DETAILS["event_url"], "community_url": SERIES_DETAILS["community_url"]}
        self.assertEqual({k: saved[k] for k in expected}, expected)
        self.assertEqual(saved["created_at"], saved["updated_at"])
        [row] = response["data"]["components"]
        self.assertEqual(row["components"][0]["custom_id"], f"event-details|d{ORGANIZER}|{saved['event_id']}")
        self.assertEqual(self.queued(), [])

    def test_the_form_and_its_id(self):
        modal = self.open_series(region="emea", game="both")
        self.assertEqual(modal["data"]["title"], "New online series")
        self.assertEqual(modal["data"]["custom_id"], "series-new|3|b|Melty Mondays")
        fields = modal_fields(modal)
        self.assertEqual(list(fields), ["frequency", "event_url", "description", "community_url"])
        self.assertEqual(fields["frequency"]["description"],
                         "How often this event runs (e.g. First Wed. of the month, Biweekly, etc.)")
        self.assertEqual([f["component"]["required"] for f in fields.values()], [True, False, False, False])

    def test_a_start_gg_link_hands_the_image_lookup_to_the_worker(self):
        for link, slug, short_name in (("https://start.gg/tournament/Melty-Mondays/details", "melty-mondays", None),
                                       ("https://www.start.gg/midweekmelty", None, "midweekmelty")):
            with self.subTest(link=link):
                self.assertEqual(self.add_series({**SERIES_DETAILS, "event_url": link})["data"]["content"],
                                 bot_messages.SAVING)
                [job] = self.queued()
                details = job["details"]
                self.assertEqual((details["kind"], details["event_type"], details["slug"], details["short_name"]),
                                 ("series", "online", slug, short_name))
                self.assertEqual(details["tail"], "")

    def test_the_job_carries_the_records_region_for_its_region_tags(self):
        for region in ("north-america", "emea", "asia"):
            with self.subTest(region=region):
                self.add_series({**SERIES_DETAILS, "event_url": "https://www.start.gg/meltymulti"}, region=region)
                [job] = self.queued()
                self.assertEqual(job["details"]["region"], region)

    def test_another_link_replies_at_once(self):
        for link in ("https://challonge.com/x", "https://www.start.gg/league/melty-league/details", ""):
            with self.subTest(link=link):
                self.assertIn("Every Monday", self.add_series({**SERIES_DETAILS, "event_url": link})["data"]["content"])
                self.assertEqual(self.queued(), [])

    def test_bad_choices_get_a_private_reply_and_no_form(self):
        for options, option in (({"region": "moon"}, "region"), ({"game": "twilumina"}, "game")):
            with self.subTest(options=options):
                response = self.open_series(**options)
                self.assertEqual(response["data"]["content"], bot_messages.PICK_FROM_LIST.format(option=option))
                self.assert_private(response)
        self.assertEqual(self.events(), [])

    def test_bad_links_are_dropped_with_the_reason(self):
        response = self.add_series({**SERIES_DETAILS, "event_url": "http://www.start.gg/tournament/x",
                                    "community_url": "https://evil.example/x"})
        content = response["data"]["content"]
        self.assertIn("I left out the event link: it must start with `https://`.", content)
        self.assertIn("I left out the community link: `evil.example` isn't on the list", content)
        [saved] = self.events()
        self.assertNotIn("event_url", saved)
        self.assertNotIn("community_url", saved)

    def test_over_cap_or_missing_required_field_saves_nothing(self):
        for key, value, expected in (("frequency", "x" * 61, "longer than 60"), ("description", "x" * 501, "longer than 500"),
                                     ("frequency", "   ", "Frequency is required")):
            with self.subTest(key=key, value=value[:3]):
                self.assertIn(expected, self.add_series({**SERIES_DETAILS, key: value})["data"]["content"])
        self.assertEqual(self.events(), [])

    def test_text_is_stored_as_plain_text_and_pings_nobody(self):
        response = self.add_series({**SERIES_DETAILS, "description": "line one\nline two\x00"},
                                   name="@everyone​  \x07night")
        self.assertEqual(response["data"]["allowed_mentions"], {"parse": []})
        [saved] = self.events()
        self.assertEqual((saved["name"], saved["description"]), ("@everyone night", "line one\nline two"))

    def test_edit_opens_the_filled_in_form_and_saves_it(self):
        self.add_series()
        created = self.events()[0]["created_at"]
        modal = self.run_command("series-edit", {"series": self.ref()})
        self.assertEqual(modal["data"]["title"], "Edit online series")
        self.assertEqual(modal["data"]["custom_id"], f"series-save|{self.ref()}")
        self.assertEqual(prefilled(modal), SERIES_DETAILS)
        response = self.submit(modal["data"]["custom_id"], fill(modal, {"frequency": "Biweekly"}))
        self.assertIn("Saved: Melty Mondays", response["data"]["content"])
        [saved] = self.events()
        self.assertEqual((saved["frequency"], saved["games"], saved["created_at"]), ("Biweekly", ["aacc"], created))
        for cleared in ("description", "event_url", "community_url"):
            self.assertNotIn(cleared, saved)

    def test_the_owner_saving_refreshes_the_organizer_name(self):
        self.add_series()
        modal = self.run_command("series-edit", {"series": self.ref()})
        self.submit(modal["data"]["custom_id"], fill(modal, SERIES_DETAILS), nick="Melty North America")
        [saved] = self.events()
        self.assertEqual((saved["organizer_discord_id"], saved["organizer_name"]), (ORGANIZER, "Melty North America"))

    def test_an_admin_saving_someone_elses_keeps_their_organizer(self):
        self.add_series(user_id=OTHER, nick="Other NA")
        modal = self.run_command("series-edit", {"series": self.ref(user_id=OTHER)}, user_id=ADMIN, roles=[])
        self.submit(modal["data"]["custom_id"], fill(modal, SERIES_DETAILS), user_id=ADMIN, roles=[], nick="Noah")
        [saved] = self.events()
        self.assertEqual((saved["PK"], saved["organizer_discord_id"], saved["organizer_name"]),
                         (f"ORG#d{OTHER}", OTHER, "Other NA"))

    def _series_synced(self):
        """A series as the refresh leaves it: images, current_dates, synced_at."""
        self.add_series({**SERIES_DETAILS, "event_url": "https://www.start.gg/midweekmelty"})
        self.queued()
        self.table.update_item(Key=self.key(self.ref()),
                               UpdateExpression="SET icon_url = :i, #dates = :d, synced_at = :t",
                               ExpressionAttributeNames={"#dates": "current_dates"},
                               ExpressionAttributeValues={":i": ICON, ":d": {"aacc": {"start_at": START_AT, "end_at": END_AT}},
                                                          ":t": "2026-12-02T09:00:00Z"})

    def test_saving_on_the_same_link_keeps_what_start_gg_said(self):
        self._series_synced()
        modal = self.run_command("series-edit", {"series": self.ref()})
        self.submit(modal["data"]["custom_id"], fill(modal, prefilled(modal)))
        [saved] = self.events()
        self.assertEqual((saved["current_dates"], saved["synced_at"], saved["icon_url"]),
                         ({"aacc": {"start_at": START_AT, "end_at": END_AT}}, "2026-12-02T09:00:00Z", ICON))

    def test_saving_a_series_1_2_0_left_with_the_old_current_attributes_drops_them(self):
        # Midweek Melting as 1.2.0 left it, saved before the first refresh after the 1.2.1 deploy.
        self.add_series({**SERIES_DETAILS, "event_url": "https://www.start.gg/midweekmelty"})
        self.queued()
        self.table.update_item(Key=self.key(self.ref()), UpdateExpression="SET current_start_at = :s, current_end_at = :e",
                               ExpressionAttributeValues={":s": START_AT, ":e": END_AT})
        self.assertEqual(len(self.choices("series-edit", "series")), 1)  # still editable
        modal = self.run_command("series-edit", {"series": self.ref()})
        self.submit(modal["data"]["custom_id"], fill(modal, prefilled(modal)))
        [saved] = self.events()
        for legacy in ("current_start_at", "current_end_at"):
            self.assertNotIn(legacy, saved)
        [job] = self.queued()
        self.assertEqual(job["details"]["games"], ["aacc"])

    def test_the_bot_never_names_current_dates_in_an_expression(self):
        # DynamoDB rejects a bare reserved word and moto doesn't, so the requests are read.
        sent = []

        class Recording:
            def __init__(self, table):
                self.table = table

            def __getattr__(self, method):
                def call(**kwargs):
                    sent.append(kwargs)
                    return getattr(self.table, method)(**kwargs)
                return call

        self.aws.dynamodb_table = Recording(self.table)
        self._series_synced()
        modal = self.run_command("series-edit", {"series": self.ref()})
        self.submit(modal["data"]["custom_id"], fill(modal, {**prefilled(modal), "event_url": "https://challonge.com/x"}))
        self.press(f"event-remove|{self.ref()}")
        expressions = [v for call in sent for k, v in call.items() if k.endswith("Expression") and isinstance(v, str)]
        self.assertTrue(expressions)
        for expression in expressions:
            self.assertNotRegex(expression, r"(?<![#\w])current")

    def test_changing_the_link_removes_what_start_gg_said(self):
        for link in ("https://www.start.gg/tournament/melty-weekly-12", "https://challonge.com/melty"):
            with self.subTest(link=link):
                for earlier in self.events():
                    self.table.delete_item(Key={"PK": earlier["PK"], "SK": earlier["SK"]})
                self._series_synced()
                modal = self.run_command("series-edit", {"series": self.ref()})
                self.submit(modal["data"]["custom_id"], fill(modal, {**prefilled(modal), "event_url": link}))
                [saved] = self.events()
                for absent in ("current_dates", "synced_at", "icon_url"):
                    self.assertNotIn(absent, saved)

    def test_the_edit_details_button_opens_the_series_form(self):
        self.add_series()
        response = self.press(f"event-details|{self.ref()}")
        self.assertEqual(response["data"]["custom_id"], f"series-save|{self.ref()}")

    def test_event_edit_on_a_series_points_to_series_edit(self):
        self.add_series()
        self.assertEqual(self.run_command("event-edit", {"event": self.ref()})["data"]["content"],
                         bot_messages.USE_SERIES_EDIT)


class TestNames(EventTestCase):
    def test_names_with_the_separator_accents_japanese_and_emoji_save_as_typed(self):
        names = ["Melty | Mondays", "Mêlée Fête", "メルティ杯 🍵"]
        for name in names:
            with self.subTest(name=name):
                self.assertIn(f"Saved: {name} (", self.add_series(name=name)["data"]["content"])
                self.assertIn(f"Saved: {name} (", self.add_event(name=name)["data"]["content"])
        self.assertEqual(sorted(e["name"] for e in self.events()), sorted(names * 2))

    def test_a_blank_name_opens_no_form(self):
        self.assertEqual(self.open_series(name="   ")["data"]["content"], bot_messages.NAME_BLANK)
        self.assertEqual(self.open_event(name="   ")["data"]["content"], bot_messages.NAME_BLANK)

    def test_a_name_too_long_for_the_form_opens_no_form(self):
        self.assertEqual(self.open_event(name="🍵" * 43)["data"]["content"], bot_messages.NAME_TOO_LONG_FOR_FORM)
        self.assertEqual(self.open_series(name="🍵" * 43)["data"]["content"], bot_messages.NAME_TOO_LONG_FOR_FORM)

    def test_an_edited_request_over_the_cap_opens_no_form(self):
        self.assertIn("longer than 80", self.open_event(name="x" * 81)["data"]["content"])


class TestGames(EventTestCase):
    def test_each_choice_is_stored_as_a_list_in_one_order(self):
        for game, stored, label in (("aacc", ["aacc"], "AACC"), ("lumina", ["lumina"], "Type Lumina"),
                                    ("both", ["aacc", "lumina"], "AACC + Type Lumina")):
            with self.subTest(game=game):
                response = self.add_series(name=f"Series {game}", game=game)
                self.assertIn(f"(North America, Online series, {label})", response["data"]["content"])
                [saved] = [e for e in self.events() if e["name"] == f"Series {game}"]
                self.assertEqual(saved["games"], stored)


class TestOnlineEvent(EventTestCase):
    def test_add_stores_typed_dates_in_utc_with_its_creator_as_organizer(self):
        response = self.add_event()
        self.assertEqual(response["data"]["content"],
                         "Saved: Melty Mondays (North America, Online event, AACC)\nOrganized by Melty NA"
                         " · <t:1800057600:f> to <t:1800072000:f>")
        [saved] = self.events()
        self.assertEqual((saved["kind"], saved["type"], saved["organizer_discord_id"], saved["organizer_name"]),
                         ("standalone", "online", ORGANIZER, NICK))
        self.assertEqual((saved["start_at"], saved["end_at"], saved["timezone"]),
                         ("2027-01-16T00:00:00Z", "2027-01-16T04:00:00Z", "America/New_York"))

    def test_the_form_has_a_time_zone_select_on_the_regions_zone_and_no_community_link(self):
        for region, zone in (("north-america", "America/New_York"), ("asia", "Asia/Tokyo")):
            with self.subTest(region=region):
                modal = self.open_event(region=region)
                self.assertEqual(modal["data"]["title"], "New online event")
                self.assertEqual(modal["data"]["custom_id"], f"event-new|o|{list(event_helper.REGIONS).index(region)}|a|Melty Mondays")
                fields = modal_fields(modal)
                self.assertEqual(list(fields), ["event_url", "starts", "ends", "timezone", "description"])
                self.assertEqual(prefilled(modal)["timezone"], zone)
                self.assertEqual(fields["timezone"]["component"]["type"], 3)
                self.assertFalse(any(f["component"]["required"] for k, f in fields.items() if k != "timezone"))

    def test_the_chosen_zone_reads_the_dates(self):
        self.add_event(details={**ONLINE_DETAILS, "timezone": "Asia/Tokyo"})
        self.assertEqual(self.events()[0]["start_at"], "2027-01-15T10:00:00Z")

    def test_a_zone_that_isnt_a_choice_saves_nothing(self):
        for zone in ("Mars/Base", ""):
            with self.subTest(zone=zone):
                response = self.add_event(details={**ONLINE_DETAILS, "timezone": zone})
                self.assertEqual(response["data"]["content"], bot_messages.PICK_FROM_LIST.format(option="time zone"))
        self.assertEqual(self.events(), [])

    def test_a_community_link_sent_anyway_is_never_stored(self):
        self.add_event(details={**ONLINE_DETAILS, "community_url": "https://discord.gg/x"})
        self.assertNotIn("community_url", self.events()[0])

    def test_typed_dates_with_a_start_gg_link_are_sent_for_the_lookup(self):
        self.assertEqual(self.add_event(details={**ONLINE_DETAILS, "event_url": f"{MAJOR_LINK}"})["data"]["content"],
                         bot_messages.SAVING)
        [job] = self.queued()
        self.assertEqual((job["details"]["kind"], job["details"]["start_at"]), ("standalone", "2027-01-16T00:00:00Z"))

    def test_bad_dates_are_noted_and_never_refuse_the_save(self):
        cases = {
            "no dates": ({"starts": "", "ends": ""}, bot_messages.NO_DATES, None),
            "a bad start": ({"starts": "soon"}, bot_messages.BAD_START.format(value="soon"), None),
            "a bad end": ({"ends": "late"}, bot_messages.BAD_END.format(value="late"), "2027-01-16T00:00:00Z"),
            "an end before the start": ({"ends": "2027-01-15 18:00"}, bot_messages.END_BEFORE_START, "2027-01-16T00:00:00Z"),
            "an end alone": ({"starts": ""}, bot_messages.END_WITHOUT_START, None),
            "year 1": ({"starts": "0001-01-01", "timezone": "Asia/Tokyo"}, bot_messages.BAD_START.format(value="0001-01-01"), None),
            "year 9999": ({"ends": "9999-12-31"}, bot_messages.BAD_END.format(value="9999-12-31"), "2027-01-16T00:00:00Z"),
        }
        for case, (typed, note, end_at) in cases.items():
            with self.subTest(case=case):
                response = self.add_event(name=case, details={**ONLINE_DETAILS, **typed})
                self.assertIn(note, response["data"]["content"])
                [saved] = [e for e in self.events() if e["name"] == case]
                self.assertEqual(saved.get("end_at"), end_at)

    def test_a_start_in_the_past_is_judged_against_now(self):
        yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
        response = self.add_event(details={**ONLINE_DETAILS, "starts": yesterday, "ends": "", "timezone": "UTC"})
        self.assertIn(bot_messages.START_PASSED, response["data"]["content"])

    def edit_form(self):
        modal = self.run_command("event-edit", {"event": self.ref()})
        self.assertEqual(modal["data"]["custom_id"], f"event-save|{self.ref()}|o")
        return modal

    def test_editing_shows_the_dates_as_typed_and_saving_them_unchanged_keeps_them(self):
        # The audit's case: added at 19:00 US Pacific.
        self.add_event(details={**ONLINE_DETAILS, "timezone": "America/Los_Angeles"})
        stored = self.events()[0]
        self.assertEqual((stored["start_at"], stored["timezone"]), ("2027-01-16T03:00:00Z", "America/Los_Angeles"))
        modal = self.edit_form()
        shown = prefilled(modal)
        self.assertEqual((shown["starts"], shown["ends"], shown["timezone"]),
                         ("2027-01-15 19:00", "2027-01-15 23:00", "America/Los_Angeles"))
        self.submit(modal["data"]["custom_id"], fill(modal, shown))
        [saved] = self.events()
        self.assertEqual((saved["start_at"], saved["end_at"], saved["timezone"]),
                         (stored["start_at"], stored["end_at"], "America/Los_Angeles"))

    def test_changing_the_zone_on_edit_reads_the_shown_times_in_the_new_zone(self):
        self.add_event(details={**ONLINE_DETAILS, "timezone": "America/Los_Angeles"})
        modal = self.edit_form()
        self.submit(modal["data"]["custom_id"], fill(modal, {**prefilled(modal), "timezone": "America/New_York"}))
        [saved] = self.events()
        self.assertEqual((saved["start_at"], saved["end_at"], saved["timezone"]),
                         ("2027-01-16T00:00:00Z", "2027-01-16T04:00:00Z", "America/New_York"))

    def test_start_gg_dates_show_in_the_stored_zone_and_survive_a_re_save(self):
        self.add_event(details={**ONLINE_DETAILS, "event_url": MAJOR_LINK, "starts": "", "ends": "",
                                "timezone": "Asia/Tokyo"})
        self.queued()
        # As the worker leaves it: start.gg's dates.
        self.table.update_item(Key=self.key(self.ref()), UpdateExpression="SET start_at = :s, end_at = :e",
                               ExpressionAttributeValues={":s": START_AT, ":e": END_AT})
        modal = self.edit_form()
        shown = prefilled(modal)
        self.assertEqual((shown["starts"], shown["ends"], shown["timezone"]),
                         ("2027-02-15 00:00", "2027-02-17 14:00", "Asia/Tokyo"))
        self.submit(modal["data"]["custom_id"], fill(modal, shown))
        [saved] = self.events()
        self.assertEqual((saved["start_at"], saved["end_at"], saved["timezone"]), (START_AT, END_AT, "Asia/Tokyo"))
        [job] = self.queued()
        self.assertEqual((job["details"]["start_at"], job["details"]["end_at"]), (START_AT, END_AT))

    def test_only_an_online_event_stores_a_zone(self):
        self.add_series()
        self.add_event("major", name="Major", details={**MAJOR_DETAILS, "timezone": "UTC"})
        for saved in self.events():
            self.assertNotIn("timezone", saved)

    def test_series_edit_on_an_event_points_to_event_edit(self):
        self.add_event()
        self.assertEqual(self.run_command("series-edit", {"series": self.ref()})["data"]["content"],
                         bot_messages.USE_EVENT_EDIT)


class TestMajorAndRegional(EventTestCase):
    def test_the_form_has_a_required_link_and_no_dates(self):
        for event_type in ("major", "regional"):
            with self.subTest(event_type=event_type):
                modal = self.open_event(event_type)
                self.assertEqual(modal["data"]["title"], f"New {event_type}")
                fields = modal_fields(modal)
                self.assertEqual(list(fields), ["event_url", "description", "community_url"])
                self.assertEqual([f["component"]["required"] for f in fields.values()], [True, False, False])

    def test_a_start_gg_link_goes_to_the_worker_and_the_creator_is_the_organizer(self):
        response = self.add_event("major")
        self.assertEqual(response["data"]["content"], bot_messages.SAVING)
        [saved] = self.events()
        self.assertEqual((saved["kind"], saved["type"], saved["event_url"]), ("standalone", "major", MAJOR_LINK))
        self.assertEqual((saved["organizer_discord_id"], saved["organizer_name"]), (ORGANIZER, NICK))
        self.assertNotIn("start_at", saved)
        [job] = self.queued()
        details = job["details"]
        self.assertEqual((details["kind"], details["event_type"], details["slug"]), ("standalone", "major", "frosty-faustings-xix-2027"))
        self.assertEqual(details["head"], "Saved: Melty Mondays (North America, Major, AACC)\nOrganized by Melty NA")
        self.assertEqual((details["start_at"], details["end_at"]), (None, None))

    def test_a_short_link_goes_to_the_worker_to_be_resolved(self):
        self.add_event("regional", details={**MAJOR_DETAILS, "event_url": "https://www.start.gg/House-Party/details"})
        self.assertEqual(self.events()[0]["event_url"], "https://www.start.gg/house-party")
        [job] = self.queued()
        self.assertEqual((job["details"]["slug"], job["details"]["short_name"]), (None, "house-party"))

    def test_a_link_that_isnt_start_gg_is_saved_without_dates_and_the_reply_says_why(self):
        for link, extra in (("https://tonamel.com/competition/x", None),
                            ("http://www.start.gg/tournament/x", "I left out the event link")):
            with self.subTest(link=link):
                response = self.add_event("major", name=link, details={**MAJOR_DETAILS, "event_url": link})
                content = response["data"]["content"]
                self.assertIn(bot_messages.NO_STARTGG_DATES, content)
                if extra:
                    self.assertIn(extra, content)
                self.assertEqual(response["data"]["components"][0]["components"][0]["label"], "Edit details")
        self.assertEqual(self.queued(), [])

    def test_a_missing_link_saves_nothing(self):
        self.assertIn("Event link is required", self.add_event("major", details={**MAJOR_DETAILS, "event_url": ""})
                      ["data"]["content"])
        self.assertEqual(self.events(), [])

    def test_typed_dates_sent_anyway_are_never_stored(self):
        self.add_event("major", details={**MAJOR_DETAILS, "starts": "2027-02-14 10:00", "timezone": "UTC"})
        self.assertNotIn("start_at", self.events()[0])

    def _major_with_dates(self):
        self.add_event("major")
        self.table.update_item(Key=self.key(self.ref()),
                               UpdateExpression="SET start_at = :s, end_at = :e, icon_url = :i, banner_url = :b",
                               ExpressionAttributeValues={":s": START_AT, ":e": END_AT, ":i": ICON, ":b": BANNER})
        self.queued()

    def test_editing_on_the_same_link_keeps_dates_and_images_and_looks_them_up_again(self):
        self._major_with_dates()
        modal = self.run_command("event-edit", {"event": self.ref()})
        self.assertEqual(modal["data"]["custom_id"], f"event-save|{self.ref()}|m")
        self.assertEqual(prefilled(modal)["event_url"], MAJOR_LINK)
        self.submit(modal["data"]["custom_id"], fill(modal, prefilled(modal)))
        saved = self.events()[0]
        self.assertEqual((saved["start_at"], saved["end_at"], saved["icon_url"]), (START_AT, END_AT, ICON))
        [job] = self.queued()
        self.assertEqual((job["details"]["start_at"], job["details"]["end_at"]), (START_AT, END_AT))

    def test_changing_the_link_clears_dates_and_images(self):
        self._major_with_dates()
        modal = self.run_command("event-edit", {"event": self.ref()})
        self.submit(modal["data"]["custom_id"], fill(modal, {"event_url": "https://www.start.gg/tournament/evo-2027"}))
        saved = self.events()[0]
        for absent in ("start_at", "end_at", *IMAGE_FIELDS):
            self.assertNotIn(absent, saved)
        [job] = self.queued()
        self.assertEqual(job["details"]["slug"], "evo-2027")

    def test_failed_dispatch_still_answers_with_the_saved_event(self):
        with patch.object(event_commands.deferred_dispatch, "dispatch", side_effect=RuntimeError("sqs down")):
            response = self.add_event("major")
        self.assertIn(bot_messages.LOOKUP_FAILED, response["data"]["content"])
        self.assertEqual(len(self.events()), 1)


class TestAccess(EventTestCase):
    def test_caller_without_the_role_is_refused_everywhere(self):
        self.add_series()
        ref = self.ref()
        before = self.items()
        refusals = [
            self.open_series(user_id=OTHER, roles=[]),
            self.open_event(user_id=OTHER, roles=[]),
            self.run_command("series-edit", {"series": ref}, user_id=OTHER, roles=[]),
            self.run_command("event-edit", {"event": ref}, user_id=OTHER, roles=[]),
            self.run_command("event-remove", {"event": ref}, user_id=OTHER, roles=["111"]),
            self.submit("series-new|0|a|Other", SERIES_DETAILS, user_id=OTHER, roles=[]),
            self.submit("event-new|o|0|a|Other", ONLINE_DETAILS, user_id=OTHER, roles=[]),
            self.press(f"event-remove|{ref}", user_id=OTHER, roles=[]),
        ]
        for response in refusals:
            self.assertEqual(response["data"]["content"], bot_messages.REQUIRE_ORGANIZER_ROLE)
        self.assertEqual(self.items(), before)

    def test_dm_is_refused_even_for_an_admin(self):
        response = self.open_series(user_id=ADMIN, dm=True)
        self.assertEqual(response["data"]["content"], bot_messages.REQUIRE_ORGANIZER_ROLE)

    def test_admin_passes_without_the_role(self):
        modal = self.open_series(user_id=ADMIN, roles=[])
        response = self.submit(modal["data"]["custom_id"], fill(modal, SERIES_DETAILS), user_id=ADMIN, roles=[])
        self.assertIn("Saved", response["data"]["content"])

    def test_pick_lists_show_the_callers_records_of_the_right_kind(self):
        self.add_series(name="A Series")
        self.add_event(name="B Event")
        self.add_series(user_id=OTHER, name="Other Series")
        self.assertEqual([c["name"] for c in self.choices("series-edit", "series")],
                         ["A Series (North America, Online series, AACC)"])
        self.assertEqual([c["name"] for c in self.choices("event-edit", "event")],
                         ["B Event (North America, Online event, AACC)"])
        self.assertEqual([c["name"] for c in self.choices("event-remove", "event")],
                         ["A Series (North America, Online series, AACC)", "B Event (North America, Online event, AACC)"])
        self.assertEqual(len(self.choices("event-remove", "event", user_id=ADMIN, roles=[])), 3)
        self.assertEqual(self.choices("event-remove", "event", roles=[]), [])

    def test_someone_elses_record_cannot_be_edited_removed_or_opened(self):
        self.add_series(user_id=OTHER)
        theirs = self.ref(user_id=OTHER)
        before = self.items()
        attempts = [
            self.run_command("series-edit", {"series": theirs}),
            self.run_command("event-remove", {"event": theirs}),
            self.submit(f"series-save|{theirs}", SERIES_DETAILS),
            self.press(f"event-details|{theirs}"),
            self.press(f"event-remove|{theirs}"),
        ]
        for response in attempts:
            self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.items(), before)

    def test_admin_can_edit_and_remove_anyones_record(self):
        self.add_event("regional", user_id=OTHER)
        theirs = self.ref(user_id=OTHER)
        modal = self.run_command("event-edit", {"event": theirs}, user_id=ADMIN, roles=[])
        response = self.submit(modal["data"]["custom_id"], fill(modal, {**MAJOR_DETAILS, "description": "New"}),
                               user_id=ADMIN, roles=[])
        self.assertEqual(response["data"]["content"], bot_messages.SAVING)
        self.assertEqual(self.events()[0]["description"], "New")
        self.assertEqual(self.press(f"event-remove|{theirs}", user_id=ADMIN, roles=[])["data"]["content"],
                         "Removed Melty Mondays.")


class TestConfigItem(EventTestCase):
    """Who may use the bot: the config item (PK=SK=CONFIG), read on every
    interaction that checks access, never cached, with no other source."""

    def assert_not_set_up(self, case=None, log=None):
        """Every kind of interaction answers "not set up" (autocomplete: no
        choices), for an organizer with the role and for an admin, and nothing
        is written; the log says what is wrong and names no id."""
        before = self.items()
        for user_id in (ORGANIZER, ADMIN):
            with self.subTest(case=case, user=user_id), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(self.open_series(user_id=user_id)["data"]["content"], bot_messages.NOT_SET_UP)
                self.assertEqual(self.submit("series-new|0|a|X", SERIES_DETAILS, user_id=user_id)["data"]["content"],
                                 bot_messages.NOT_SET_UP)
                self.assertEqual(self.press("event-cancel", user_id=user_id)["data"]["content"], bot_messages.NOT_SET_UP)
                self.assertEqual(self.choices("event-remove", "event", user_id=user_id), [])
                lines = [line for line in out.getvalue().splitlines() if line.startswith("[permissions]")]
                self.assertEqual(len(lines), 4)
                for line in lines:
                    self.assertTrue(line.startswith("[permissions] not set up: "), line)
                    if log:
                        self.assertIn(log, line)
                    for an_id in (ROLE_ID, ADMIN, ORGANIZER, OTHER):
                        self.assertNotIn(an_id, line)
        self.assertEqual(self.items(), before)

    def test_well_formed_role_holder_and_admin_pass_others_and_dms_dont(self):
        self.assertEqual(self.open_series()["type"], DiscordCallbackType.MODAL)
        self.assertEqual(self.open_series(user_id=ADMIN, roles=[])["type"], DiscordCallbackType.MODAL)
        self.assertEqual(self.open_series(user_id=OTHER, roles=[])["data"]["content"], bot_messages.REQUIRE_ORGANIZER_ROLE)
        self.assertEqual(self.open_series(user_id=OTHER, roles=["555000000000000001"])["data"]["content"],
                         bot_messages.REQUIRE_ORGANIZER_ROLE)
        self.assertEqual(self.open_series(user_id=ADMIN, dm=True)["data"]["content"], bot_messages.REQUIRE_ORGANIZER_ROLE)

    def test_missing_item_is_not_set_up(self):
        self.table.delete_item(Key=CONFIG_KEY)
        self.assert_not_set_up(log="config item missing")

    def test_each_malformed_item_is_not_set_up_and_grants_nothing(self):
        cases = {
            "role not digits": ({"organizer_role_id": "organizers"}, "organizer_role_id is not a Discord id"),
            "role 16 digits": ({"organizer_role_id": "1" * 16}, "organizer_role_id is not a Discord id"),
            "role 21 digits": ({"organizer_role_id": "1" * 21}, "organizer_role_id is not a Discord id"),
            "role with spaces": ({"organizer_role_id": f" {ROLE_ID} "}, "organizer_role_id is not a Discord id"),
            "role a number": ({"organizer_role_id": Decimal(ROLE_ID)}, "organizer_role_id is not a string"),
            "role missing": ({"organizer_role_id": None}, "organizer_role_id missing"),
            "admins missing": ({"admin_discord_ids": None}, "admin_discord_ids missing"),
            "admins empty": ({"admin_discord_ids": []}, "admin_discord_ids is empty"),
            "admins a string": ({"admin_discord_ids": ADMIN}, "admin_discord_ids is not a list or string set"),
            "admins comma-separated": ({"admin_discord_ids": f"{ADMIN},{OTHER}"},
                                       "admin_discord_ids is not a list or string set"),
            "admins a number set": ({"admin_discord_ids": {Decimal(ADMIN)}}, "admin_discord_ids has an entry"),
            "one admin a number": ({"admin_discord_ids": [ADMIN, Decimal(OTHER)]}, "admin_discord_ids has an entry"),
            "one bad admin entry": ({"admin_discord_ids": [ADMIN, "noah"]}, "admin_discord_ids has an entry"),
            "one bad entry in a set": ({"admin_discord_ids": {ADMIN, "12345"}}, "admin_discord_ids has an entry"),
        }
        for case, (change, log) in cases.items():
            item = {"organizer_role_id": ROLE_ID, "admin_discord_ids": [ADMIN], **change}
            self.put_config(**{k: v for k, v in item.items() if v is not None})
            self.assert_not_set_up(case, log)

    def test_admins_as_a_string_set_work_like_a_list(self):
        self.put_config(organizer_role_id=ROLE_ID, admin_discord_ids={ADMIN, OTHER})
        for user_id in (ADMIN, OTHER):
            with self.subTest(user=user_id):
                self.assertEqual(self.open_series(user_id=user_id, roles=[])["type"], DiscordCallbackType.MODAL)
        self.assertEqual(self.open_series(user_id=ORGANIZER)["type"], DiscordCallbackType.MODAL)
        self.assertEqual(self.open_series(user_id=ORGANIZER, roles=[])["data"]["content"],
                         bot_messages.REQUIRE_ORGANIZER_ROLE)

    def test_other_attributes_are_ignored(self):
        self.put_config(organizer_role_id=ROLE_ID, admin_discord_ids=[ADMIN], note="set by Noah",
                        admins=["123"], organizer_role_ids=[OTHER], updated=Decimal(3))
        self.assertEqual(self.open_series(user_id=ADMIN, roles=[])["type"], DiscordCallbackType.MODAL)
        self.assertEqual(self.open_series(user_id=OTHER, roles=[])["data"]["content"], bot_messages.REQUIRE_ORGANIZER_ROLE)

    def test_a_read_error_is_not_set_up_not_the_general_error(self):
        errors = {"ClientError": ClientError({"Error": {"Code": "ProvisionedThroughputExceededException",
                                                        "Message": "slow down"}}, "GetItem"),
                  "BotoCoreError": EndpointConnectionError(endpoint_url="https://dynamodb.us-east-2.amazonaws.com")}
        for name, error in errors.items():
            with patch.object(self.table, "get_item", side_effect=error):
                self.assert_not_set_up(name, f"config item unreadable ({type(error).__name__})")

    def test_an_edit_applies_to_the_very_next_interaction(self):
        self.assertEqual(self.open_series()["type"], DiscordCallbackType.MODAL)
        # The organizer role changes: the old role holder is refused, the new one passes.
        new_role = "1577712795540004914"
        self.set_config(new_role, [ADMIN])
        self.assertEqual(self.open_series()["data"]["content"], bot_messages.REQUIRE_ORGANIZER_ROLE)
        self.assertEqual(self.open_series(roles=[new_role])["type"], DiscordCallbackType.MODAL)
        # The admin list is replaced.
        self.set_config(new_role, [OTHER])
        self.assertEqual(self.open_series(user_id=ADMIN, roles=[])["data"]["content"], bot_messages.REQUIRE_ORGANIZER_ROLE)
        self.assertEqual(self.open_series(user_id=OTHER, roles=[])["type"], DiscordCallbackType.MODAL)
        # Removed: not set up at once; put back: works at once.
        self.table.delete_item(Key=CONFIG_KEY)
        self.assertEqual(self.open_series(roles=[new_role])["data"]["content"], bot_messages.NOT_SET_UP)
        self.set_config(new_role, [OTHER])
        self.assertEqual(self.open_series(roles=[new_role])["type"], DiscordCallbackType.MODAL)

    def test_every_interaction_reads_the_item_once_consistently(self):
        self.add_series()
        ref = self.ref()
        interactions = {
            "command": lambda: self.run_command("event-remove", {"event": ref}),
            "autocomplete": lambda: self.choices("event-remove", "event"),
            "button": lambda: self.press("event-cancel"),
            "form submit": lambda: self.submit("series-new|0|a|Another", SERIES_DETAILS),
        }
        for name, interact in interactions.items():
            with self.subTest(interaction=name), patch.object(self.table, "get_item", wraps=self.table.get_item) as spy:
                interact()
                config_reads = [c for c in spy.call_args_list if c.kwargs.get("Key") == CONFIG_KEY]
                self.assertEqual(len(config_reads), 1)
                self.assertIs(config_reads[0].kwargs.get("ConsistentRead"), True)

    def test_pick_lists_and_owner_queries_ignore_the_config_item(self):
        self.add_series(name="A Series")
        self.add_event(name="B Event")
        self.add_series(user_id=OTHER, name="Other Series")
        self.assertIn(CONFIG_KEY, [{"PK": i["PK"], "SK": i["SK"]} for i in self.table.scan()["Items"]])
        everything = ["A Series (North America, Online series, AACC)", "B Event (North America, Online event, AACC)",
                      "Other Series (North America, Online series, AACC)"]
        # The admin's lists scan the whole table; an organizer's query their own records.
        self.assertEqual([c["name"] for c in self.choices("event-remove", "event", user_id=ADMIN, roles=[])], everything)
        self.assertEqual(len(self.choices("series-edit", "series", user_id=ADMIN, roles=[])), 2)
        self.assertEqual(len(self.choices("event-edit", "event", user_id=ADMIN, roles=[])), 1)
        self.assertEqual([c["name"] for c in self.choices("event-remove", "event")], everything[:2])
        # The invariant check after each test covers EVENT# items only; the config item is untouched.
        self.assertEqual(len(self.events()), 3)
        self.assertEqual(self.table.get_item(Key=CONFIG_KEY)["Item"],
                         {**CONFIG_KEY, "organizer_role_id": ROLE_ID, "admin_discord_ids": [ADMIN]})


class TestRecordsNotMigrated(EventTestCase):
    """The three live records as they are before migration (read 2026-12-02):
    no kind or games, and the offline two no organizer ("The record invariant")."""
    def setUp(self):
        super().setUp()
        self.series = self.put_by_hand("1kroo9", type="online", region="north-america", name="Midweek Melting",
                                       frequency="Biweekly", event_url="https://www.start.gg/midweekmelty",
                                       organizer_discord_id="221877940508557313", organizer_name="enpicie")
        self.major = self.put_by_hand("36rlch", type="major", region="north-america", name="Frosty Faustings 2027",
                                      event_url=MAJOR_LINK, start_at="2027-01-28T18:00:00Z", end_at="2027-02-01T04:00:00Z")

    def test_they_are_left_out_of_the_edit_pick_lists_and_listed_for_removal(self):
        self.assertEqual(self.choices("series-edit", "series"), [])
        self.assertEqual(self.choices("event-edit", "event"), [])
        self.assertEqual(len(self.choices("event-remove", "event")), 2)

    def test_every_way_to_edit_one_says_so_and_changes_nothing(self):
        before = self.items()
        for response in (self.run_command("series-edit", {"series": self.series}),
                         self.run_command("event-edit", {"event": self.major}),
                         self.press(f"event-details|{self.series}"),
                         self.submit(f"series-save|{self.series}", SERIES_DETAILS),
                         self.submit(f"event-save|{self.major}|m", MAJOR_DETAILS)):
            self.assertEqual(response["data"]["content"], bot_messages.NOT_MIGRATED)
        self.assertEqual(self.items(), before)

    def test_one_can_still_be_removed(self):
        self.assertEqual(self.press(f"event-remove|{self.major}")["data"]["content"], "Removed Frosty Faustings 2027.")

    def test_an_online_event_without_a_stored_zone_is_one_of_them(self):
        ref = self.put_by_hand("zone00", kind="standalone", type="online", games=["aacc"], region="north-america",
                               name="No Zone Cup", organizer_discord_id=ORGANIZER, organizer_name=NICK,
                               start_at="2027-01-16T00:00:00Z", end_at="2027-01-16T00:00:00Z")
        self.assertEqual(self.choices("event-edit", "event"), [])
        before = self.items()
        for response in (self.run_command("event-edit", {"event": ref}), self.press(f"event-details|{ref}"),
                         self.submit(f"event-save|{ref}|o", ONLINE_DETAILS)):
            self.assertEqual(response["data"]["content"], bot_messages.NOT_MIGRATED)
        self.assertEqual(self.items(), before)
        self.assertEqual(self.press(f"event-remove|{ref}")["data"]["content"], "Removed No Zone Cup.")



class TestRemove(EventTestCase):
    def test_remove_asks_first_then_removes_on_the_button(self):
        self.add_event("major")
        question = self.run_command("event-remove", {"event": self.ref()})
        self.assertEqual(question["data"]["content"], "Remove Melty Mondays?")
        remove_button, cancel_button = question["data"]["components"][0]["components"]
        self.assertEqual((remove_button["label"], remove_button["style"]), ("Remove", 4))
        response = self.press(remove_button["custom_id"])
        self.assertEqual((response["type"], response["data"]["content"]),
                         (DiscordCallbackType.UPDATE_MESSAGE, "Removed Melty Mondays."))
        self.assertEqual(self.events(), [])

    def test_cancel_changes_nothing(self):
        self.add_series()
        before = self.items()
        self.assertEqual(self.press("event-cancel")["data"]["content"], bot_messages.REMOVE_CANCELLED)
        self.assertEqual(self.items(), before)


class TestBadPaths(EventTestCase):
    def test_unknown_or_malformed_refs_change_nothing(self):
        self.add_series()
        before = self.items()
        for ref in (f"d{ORGANIZER}|nosuch", "garbage", f"d{ORGANIZER}|../x", "", f"d{ORGANIZER}|a|b", "d1|abcdef"):
            with self.subTest(ref=ref):
                for response in (self.run_command("series-edit", {"series": ref}),
                                 self.run_command("event-edit", {"event": ref}),
                                 self.run_command("event-remove", {"event": ref})):
                    self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.items(), before)

    def test_stale_buttons_and_forms_for_a_removed_record(self):
        self.add_series()
        ref = self.ref()
        modal = self.run_command("series-edit", {"series": ref})
        self.press(f"event-remove|{ref}")
        self.assertEqual(self.press(f"event-remove|{ref}")["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.press(f"event-details|{ref}")["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.submit(modal["data"]["custom_id"], fill(modal, SERIES_DETAILS))["data"]["content"],
                         bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.events(), [])

    def test_removed_between_read_and_save_is_not_recreated(self):
        self.add_series()
        ref = self.ref()
        modal = self.run_command("series-edit", {"series": ref})
        real_get = event_commands.db_helper.get_event_or_fail

        def get_then_delete(*args):
            found = real_get(*args)
            self.table.delete_item(Key=self.key(ref))
            return found

        with patch.object(event_commands.db_helper, "get_event_or_fail", side_effect=get_then_delete):
            response = self.submit(modal["data"]["custom_id"], fill(modal, SERIES_DETAILS))
        self.assertEqual(response["data"]["content"], bot_messages.EVENT_NOT_FOUND)
        self.assertEqual(self.events(), [])

    def test_a_form_for_a_record_whose_type_changed_by_hand_saves_nothing(self):
        self.add_event("major")
        ref = self.ref()
        modal = self.run_command("event-edit", {"event": ref})
        self.table.update_item(Key=self.key(ref), UpdateExpression="SET #t = :t", ExpressionAttributeNames={"#t": "type"},
                               ExpressionAttributeValues={":t": "regional"})
        before = self.items()
        self.assertEqual(self.submit(modal["data"]["custom_id"], fill(modal, MAJOR_DETAILS))["data"]["content"],
                         bot_messages.FORM_OUT_OF_DATE)
        self.assertEqual(self.submit(f"series-save|{ref}", SERIES_DETAILS)["data"]["content"],
                         bot_messages.FORM_OUT_OF_DATE)
        self.assertEqual(self.items(), before)

    def test_tampered_and_old_forms_save_nothing(self):
        self.add_series()
        ref = self.ref()
        before = self.items()
        cases = {
            "event-new|x|0|a|Name": bot_messages.PICK_FROM_LIST.format(option="type"),
            "series-new|9|a|Name": bot_messages.PICK_FROM_LIST.format(option="region"),
            "series-new|0|a|  ": bot_messages.NAME_BLANK,
            # Forms from 1.1.8, left open over the release.
            f"event-new|o|0|{ORGANIZER}|Melty NA": bot_messages.STALE_INTERACTION,
            f"event-new|o|0|{ORGANIZER}|Melty | NA": bot_messages.STALE_INTERACTION,
            f"event-save|{ref}|o|0|{ORGANIZER}|Me": bot_messages.STALE_INTERACTION,
        }
        for custom_id, expected in cases.items():
            with self.subTest(custom_id=custom_id):
                self.assertEqual(self.submit(custom_id, SERIES_DETAILS)["data"]["content"], expected)
        self.assertEqual(self.items(), before)

    def test_unknown_button_or_form_prefix_changes_nothing(self):
        self.add_series()
        ref = self.ref()
        before = self.items()
        for response in (self.press("note-delete|x"), self.submit("something-else", {}),
                         self.press(f"event-detail|{ref}"), self.submit(f"series-saved|{ref}", SERIES_DETAILS),
                         self.press("series-new|0|a|Name")):
            self.assertEqual(response["data"]["content"], bot_messages.STALE_INTERACTION)
            self.assert_private(response)
        self.assertEqual(self.items(), before)

    def test_unknown_option_changes_nothing(self):
        self.add_series()
        response = self.run_command("series-edit", {"series": self.ref(), "colour": "red"})
        self.assertEqual(response["data"]["content"], bot_messages.UNKNOWN_OPTION)


if __name__ == "__main__":
    unittest.main()
