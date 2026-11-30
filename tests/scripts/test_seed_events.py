"""scripts/seed_events.py, run through main() on a file against a moto table
named as prod's, with start.gg mocked at requests.post. No network."""
import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import boto3
import requests
from moto import mock_aws

# The worker's modules read their env at import; its test package sets that env,
# so load it first whichever test directory runs first.
import tests.deferred_worker  # noqa: F401
import worker_constants
import worker_messages
import worker_startgg_api
from database.models.bot_config import BotConfig

ROOT_DIR = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("seed_events", ROOT_DIR / "scripts" / "seed_events.py")
seed_events = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(seed_events)

ROLE = "1577055175468654673"
ADMIN = "900000000000000009"
OWNER = "100000000000000001"
HOST = "300000000000000003"
CONFIG = {"organizer_role_id": ROLE, "admin_discord_ids": [ADMIN]}
MAJOR_URL = "https://www.start.gg/tournament/frosty-faustings-xix-2027"


def online(**changes) -> dict:
    return {"owner_discord_id": OWNER, "type": "online", "region": "north-america", "name": "Melty Mondays",
            "host_discord_id": HOST, "host_name": "Melty NA", "frequency": "Every Monday",
            "description": "Weekly netplay bracket.", "event_url": "https://www.start.gg/tournament/melty-mondays",
            "community_url": "https://discord.gg/example", **changes}


def major(**changes) -> dict:
    return {"owner_discord_id": OWNER, "type": "major", "region": "north-america", "name": "Frosty Faustings XIX",
            "host_discord_id": HOST, "host_name": "Melty NA", "event_url": MAJOR_URL + "/details", **changes}


def _ts(*args) -> int:
    return int(datetime(*args, tzinfo=timezone.utc).timestamp())


def _startgg_answer(tournament) -> Mock:
    response = Mock(ok=True, status_code=200)
    response.raise_for_status.return_value = None
    response.json.return_value = {"data": {"tournament": tournament}}
    return response


FEB_14_TO_16 = _startgg_answer({"startAt": _ts(2027, 2, 14, 15), "endAt": _ts(2027, 2, 16, 15), "timezone": "UTC"})


class TestSeedEvents(unittest.TestCase):
    def setUp(self):
        aws_mock = mock_aws()
        aws_mock.start()
        self.addCleanup(aws_mock.stop)
        # Prod's table name and region, so main() runs exactly as Noah runs it. Mirrors terraform/infra/dynamodb.tf.
        self.table = boto3.resource("dynamodb", region_name=seed_events.AWS_REGION).create_table(
            TableName=seed_events.TABLE_NAME,
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"}, {"AttributeName": "SK", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        self.secrets = boto3.client("secretsmanager", region_name=seed_events.AWS_REGION)
        self.secrets.create_secret(Name=seed_events.STARTGG_SECRET_NAME, SecretString="startgg-test-token")
        # main() points the worker's module-level settings at prod; put them back after each test.
        for module, name in ((worker_startgg_api, "_startgg_api_token"), (worker_startgg_api, "_secretsmanager_client"),
                             (worker_constants, "AWS_REGION"), (worker_constants, "STARTGG_SECRET_NAME")):
            patcher = patch.object(module, name, None if name.startswith("_") else getattr(module, name))
            patcher.start()
            self.addCleanup(patcher.stop)
        post_patcher = patch.object(worker_startgg_api.requests, "post", return_value=FEB_14_TO_16)
        self.mock_post = post_patcher.start()
        self.addCleanup(post_patcher.stop)
        env_patcher = patch.dict(os.environ)
        env_patcher.start()
        self.addCleanup(env_patcher.stop)
        os.environ.pop(seed_events.STARTGG_TOKEN_ENV, None)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "events.json"

    def run_seed(self, data, apply=True, raw=None):
        self.path.write_text(raw if raw is not None else json.dumps(data), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = seed_events.main([str(self.path)] + (["--apply"] if apply else []))
        return code, out.getvalue()

    def items(self):
        return self.table.scan()["Items"]

    def events(self, discord_id=OWNER):
        return [i for i in self.items() if i["PK"] == f"ORG#d{discord_id}" and i["SK"].startswith("EVENT#")]

    def profile(self, discord_id=OWNER):
        return self.table.get_item(Key={"PK": f"ORG#d{discord_id}", "SK": "PROFILE"}).get("Item")

    # --- config ---------------------------------------------------------------
    def test_config_is_written_as_the_bot_reads_it(self):
        code, _ = self.run_seed({"config": CONFIG, "events": []})
        self.assertEqual(code, 0)
        record = self.table.get_item(Key={"PK": "CONFIG", "SK": "CONFIG"})["Item"]
        self.assertEqual(BotConfig.from_dynamodb(record), BotConfig(organizer_role_id=ROLE, admin_discord_ids=[ADMIN]))

    def test_bad_config_is_refused_and_the_placeholder_never_lands(self):
        for config in ({"organizer_role_id": ROLE, "admin_discord_ids": ["<your Discord user id>"]},
                       {"organizer_role_id": ROLE, "admin_discord_ids": []},
                       {"organizer_role_id": "role", "admin_discord_ids": [ADMIN]}):
            with self.subTest(config=config):
                code, out = self.run_seed({"config": config, "events": [online()]})
                self.assertEqual(code, 1)
                self.assertIn("REFUSED CONFIG", out)
                self.assertIsNone(self.table.get_item(Key={"PK": "CONFIG", "SK": "CONFIG"}).get("Item"))
                self.assertEqual(len(self.events()), 1)  # the event still went in

    # --- ownership ------------------------------------------------------------
    def test_event_is_written_under_its_owner_with_a_profile(self):
        self.run_seed({"events": [online()]})
        [event] = self.events()
        self.assertEqual(event["organizer_id"], f"d{OWNER}")
        self.assertEqual(event["SK"], f"EVENT#{event['event_id']}")
        self.assertEqual(self.profile()["discord_user_id"], OWNER)
        self.assertEqual(self.profile()["organizer_id"], f"d{OWNER}")

    def test_owner_defaults_to_the_first_admin(self):
        no_owner = online()
        del no_owner["owner_discord_id"]
        self.run_seed({"config": {"organizer_role_id": ROLE, "admin_discord_ids": [ADMIN, OWNER]}, "events": [no_owner]})
        self.assertEqual(len(self.events(ADMIN)), 1)
        self.assertEqual(self.events(OWNER), [])

    def test_owner_defaults_to_the_saved_configs_first_admin_when_the_file_has_none(self):
        self.table.put_item(Item={"PK": "CONFIG", "SK": "CONFIG", **CONFIG})
        no_owner = online(owner_discord_id="")
        self.run_seed({"events": [no_owner]})
        self.assertEqual(len(self.events(ADMIN)), 1)

    def test_no_owner_and_no_admin_is_refused(self):
        no_owner = online()
        del no_owner["owner_discord_id"]
        code, out = self.run_seed({"events": [no_owner]})
        self.assertEqual(code, 1)
        self.assertIn("no `owner_discord_id`", out)
        self.assertEqual(self.items(), [])

    def test_profile_is_created_once_and_never_overwritten(self):
        self.table.put_item(Item={"PK": f"ORG#d{ADMIN}", "SK": "PROFILE", "organizer_id": f"d{ADMIN}",
                                  "name": "noah", "discord_user_id": ADMIN})
        code, out = self.run_seed({"events": [online(), major(), online(owner_discord_id=ADMIN)]})
        self.assertEqual(code, 0)
        self.assertEqual(out.count(f"created ORG#d{OWNER} / PROFILE"), 1)
        self.assertEqual(self.profile()["name"], seed_events.PROFILE_NAME)
        self.assertNotIn(f"ORG#d{ADMIN} / PROFILE", out)
        self.assertEqual(self.profile(ADMIN)["name"], "noah")

    # --- the bot's rules ------------------------------------------------------
    def test_the_bots_rules_are_applied(self):
        code, out = self.run_seed({"events": [online(
            name="  Melty   Mondays\x07 ", host_name=" Melty ​ NA ",
            event_url="https://start.gg/tournament/Melty-Mondays/events/main",
            community_url="https://evil.example.com/invite")]})
        self.assertEqual(code, 0)
        [event] = self.events()
        self.assertEqual(event["name"], "Melty Mondays")
        self.assertEqual(event["host_name"], "Melty NA")
        self.assertEqual(event["event_url"], "https://www.start.gg/tournament/melty-mondays")
        self.assertNotIn("community_url", event)
        self.assertIn("problem: I left out the community link: `evil.example.com` isn't on the list", out)

    def test_rule_breaks_are_refused(self):
        cases = {
            "type": online(type="weekly"),
            "region": online(region="europe"),
            "host id": online(host_discord_id="Melty NA"),
            "id as a number": online(host_discord_id=int(HOST)),
            "owner id": online(owner_discord_id="<owner>"),
            "name cap": online(name="x" * 81),
            "frequency": online(frequency=""),
            "major without a link": major(event_url=""),
            "text as a number": online(description=5),
            "host name": online(host_name=" "),
            "not an object": "Melty Mondays",
        }
        for case, entry in cases.items():
            with self.subTest(case=case):
                code, out = self.run_seed({"events": [entry]})
                self.assertEqual(code, 1)
                self.assertIn("REFUSED event 1", out)
                self.assertEqual(self.items(), [])

    # --- start.gg dates -------------------------------------------------------
    def test_major_gets_its_dates_from_startgg(self):
        code, _ = self.run_seed({"events": [major()]})
        self.assertEqual(code, 0)
        [event] = self.events()
        self.assertEqual((event["start_date"], event["end_date"]), ("2027-02-14", "2027-02-16"))
        self.assertEqual(event["event_url"], MAJOR_URL)
        self.assertEqual(self.mock_post.call_args.kwargs["json"]["variables"], {"slug": "frosty-faustings-xix-2027"})
        self.assertEqual(self.mock_post.call_args.kwargs["headers"]["Authorization"], "Bearer startgg-test-token")

    def test_token_from_the_environment_is_used_instead_of_the_secret(self):
        self.secrets.delete_secret(SecretId=seed_events.STARTGG_SECRET_NAME, ForceDeleteWithoutRecovery=True)
        os.environ[seed_events.STARTGG_TOKEN_ENV] = " env-token "
        self.run_seed({"events": [major()]})
        self.assertEqual(self.mock_post.call_args.kwargs["headers"]["Authorization"], "Bearer env-token")
        self.assertEqual(self.events()[0]["start_date"], "2027-02-14")

    def test_failed_lookup_saves_without_dates_and_says_why(self):
        self.mock_post.return_value = None
        self.mock_post.side_effect = requests.ConnectionError("down")
        code, out = self.run_seed({"events": [major()]})
        self.assertEqual(code, 0)
        [event] = self.events()
        self.assertNotIn("start_date", event)
        self.assertIn(f"problem: no dates: {worker_messages.STARTGG_UNAVAILABLE}", out)

    def test_non_startgg_link_saves_without_dates_and_says_why(self):
        code, out = self.run_seed({"events": [major(event_url="https://challonge.com/ff19")]})
        self.assertEqual(code, 0)
        self.assertNotIn("start_date", self.events()[0])
        self.assertIn("problem: no dates: the event link isn't a start.gg tournament", out)
        self.mock_post.assert_not_called()

    def test_failed_refresh_keeps_the_saved_dates_on_the_same_link(self):
        self.run_seed({"events": [major()]})
        self.mock_post.return_value = None
        self.mock_post.side_effect = requests.ConnectionError("down")
        code, out = self.run_seed({"events": [major(description="Now with a description.")]})
        [event] = self.events()
        self.assertEqual((event["start_date"], event["end_date"]), ("2027-02-14", "2027-02-16"))
        self.assertEqual(event["description"], "Now with a description.")
        self.assertIn("problem: dates not refreshed", out)

    def test_failed_lookup_on_a_new_link_drops_the_old_dates(self):
        self.run_seed({"events": [major()]})
        self.mock_post.return_value = None
        self.mock_post.side_effect = requests.ConnectionError("down")
        self.run_seed({"events": [major(event_url="https://www.start.gg/tournament/frosty-faustings-xx-2028")]})
        self.assertNotIn("start_date", self.events()[0])

    # --- safe to run twice ----------------------------------------------------
    def test_rerun_updates_in_place_instead_of_duplicating(self):
        self.run_seed({"config": CONFIG, "events": [online(), major()]})
        before = {e["name"]: e for e in self.events()}
        code, out = self.run_seed({"config": CONFIG, "events": [
            online(name="MELTY MONDAYS", description="New text."), major()]})
        self.assertEqual(code, 0)
        after = {e["name"]: e for e in self.events()}
        self.assertEqual(len(after), 2)
        self.assertEqual(after["MELTY MONDAYS"]["event_id"], before["Melty Mondays"]["event_id"])
        self.assertEqual(after["MELTY MONDAYS"]["created_at"], before["Melty Mondays"]["created_at"])
        self.assertEqual(after["MELTY MONDAYS"]["description"], "New text.")
        self.assertEqual(out.count("updated ORG#"), 2)

    def test_type_change_on_rerun_clears_the_other_types_fields(self):
        self.run_seed({"events": [online(name="Frosty Faustings XIX")]})
        self.run_seed({"events": [major()]})
        [event] = self.events()
        self.assertNotIn("frequency", event)
        self.assertEqual(event["type"], "major")
        self.run_seed({"events": [online(name="Frosty Faustings XIX")]})
        [event] = self.events()
        self.assertNotIn("start_date", event)

    def test_same_owner_and_name_twice_in_the_file_is_refused(self):
        code, out = self.run_seed({"events": [online(), online(name="melty mondays", frequency="Biweekly")]})
        self.assertEqual(code, 1)
        self.assertIn("REFUSED event 2", out)
        [event] = self.events()
        self.assertEqual(event["frequency"], "Every Monday")

    def test_two_saved_events_with_the_name_are_refused_not_guessed(self):
        for event_id in ("aaaaaa", "bbbbbb"):
            self.table.put_item(Item={"PK": f"ORG#d{OWNER}", "SK": f"EVENT#{event_id}", "event_id": event_id,
                                      "organizer_id": f"d{OWNER}", "type": "online", "name": "Melty Mondays"})
        code, out = self.run_seed({"events": [online()]})
        self.assertEqual(code, 1)
        self.assertIn("can't tell which to update", out)
        self.assertEqual(len(self.events()), 2)

    # --- dry run --------------------------------------------------------------
    def test_dry_run_prints_everything_and_writes_nothing(self):
        code, out = self.run_seed({"config": CONFIG, "events": [
            online(community_url="http://discord.gg/x"), major(), online(type="weekly", name="Bad")]}, apply=False)
        self.assertEqual(code, 1)
        self.assertEqual(self.items(), [])
        self.assertIn("would write CONFIG / CONFIG", out)
        self.assertEqual(out.count(f"would create ORG#d{OWNER} / PROFILE"), 1)
        self.assertEqual(out.count(f"would create ORG#d{OWNER} / EVENT#<new>"), 2)
        self.assertIn('"start_date": "2027-02-14"', out)
        self.assertIn("problem: I left out the community link: it must start with `https://`", out)
        self.assertIn("REFUSED event 3 ('Bad')", out)
        self.assertIn("Dry run: nothing written.", out)

    def test_dry_run_after_a_seed_says_update(self):
        self.run_seed({"events": [online()]})
        before = self.items()
        code, out = self.run_seed({"events": [online(description="Changed.")]}, apply=False)
        self.assertEqual(code, 0)
        self.assertIn(f"would update ORG#d{OWNER} / EVENT#{self.events()[0]['event_id']}", out)
        self.assertEqual(self.items(), before)

    # --- one bad record never stops the rest ----------------------------------
    def test_one_bad_record_does_not_stop_the_rest(self):
        code, out = self.run_seed({"config": {"organizer_role_id": ROLE, "admin_discord_ids": ["x"]}, "events": [
            online(region="mars"), online(), major()]})
        self.assertEqual(code, 1)
        self.assertIn("REFUSED CONFIG", out)
        self.assertIn("REFUSED event 1", out)
        self.assertEqual(sorted(e["name"] for e in self.events()), ["Frosty Faustings XIX", "Melty Mondays"])
        self.assertIn("2 refused", out)

    def test_an_aws_error_on_one_record_does_not_stop_the_rest(self):
        real_put = seed_events.db_helper.put_new_event
        calls = []

        def flaky_put(event, table):
            calls.append(event.name)
            if len(calls) == 1:
                raise seed_events.ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "PutItem")
            return real_put(event, table)

        with patch.object(seed_events.db_helper, "put_new_event", side_effect=flaky_put):
            code, out = self.run_seed({"events": [online(), major()]})
        self.assertEqual(code, 1)
        self.assertIn("REFUSED event 1", out)
        self.assertEqual([e["name"] for e in self.events()], ["Frosty Faustings XIX"])

    # --- the run's own bad paths ----------------------------------------------
    def test_no_time_zone_data_stops_before_anything_is_read_or_written(self):
        with patch.object(seed_events.zoneinfo, "available_timezones", return_value=set()):
            code, out = self.run_seed({"config": CONFIG, "events": [online()]})
        self.assertEqual(code, 2)
        self.assertIn("PYTHONTZPATH", out)
        self.assertEqual(self.items(), [])

    def test_unreadable_file_writes_nothing(self):
        for raw in ("{not json", "[]"):
            with self.subTest(raw=raw):
                code, _ = self.run_seed(None, raw=raw)
                self.assertEqual(code, 2)
                self.assertEqual(self.items(), [])

    def test_file_saved_with_a_bom_is_read(self):
        code, _ = self.run_seed(None, raw="﻿" + json.dumps({"events": [online()]}))
        self.assertEqual(code, 0)
        self.assertEqual(len(self.events()), 1)

    # --- the example file -----------------------------------------------------
    def test_example_file_writes_nothing_until_it_is_filled_in(self):
        example = (ROOT_DIR / "seed" / "events.example.json").read_text(encoding="utf-8")
        code, out = self.run_seed(None, raw=example)
        self.assertEqual(code, 1)
        self.assertEqual(self.items(), [])
        self.assertEqual(out.count("REFUSED"), 4)

        filled = json.loads(example)
        filled["config"]["admin_discord_ids"] = [ADMIN]
        for event in filled["events"]:
            event["host_discord_id"] = HOST
            event.pop("owner_discord_id", None)
        code, out = self.run_seed(filled)
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(e["type"] for e in self.events(ADMIN)), ["major", "online", "regional"])


if __name__ == "__main__":
    unittest.main()
