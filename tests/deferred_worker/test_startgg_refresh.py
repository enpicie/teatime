"""The scheduled start.gg refresh (docs/events-design.md, "The weekly refresh"): one run
over a table of records of every kind, start.gg mocked at requests.post (the
API) and requests.get (the website's short-link redirect), DynamoDB and
Secrets Manager moto. No network, and no waiting: the pacing is recorded."""
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import boto3
import requests
from moto import mock_aws

import commands.event.event_helper as event_helper
import startgg_refresh
import tests.record_invariant as record_invariant
import worker_messages
import worker_startgg_api

OWNER = "100000000000000001"
TOKEN = "startgg-test-token"
NOW = datetime.now(timezone.utc)
PAST_END = (NOW - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
FUTURE_START = (NOW + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
FUTURE_END = (NOW + timedelta(days=31)).strftime("%Y-%m-%dT%H:%M:%SZ")
START, END = 1802617200, 1802840400  # 14 Feb 2027 15:00 UTC to 17 Feb 2027 05:00 UTC
START_AT, END_AT = "2027-02-14T15:00:00Z", "2027-02-17T05:00:00Z"
ICON = "https://images.start.gg/images/tournament/1/icon.png"


CONFIG_ITEM = {"PK": "CONFIG", "SK": "CONFIG", "organizer_role_id": "1577712795540004914",
               "admin_discord_ids": ["221877940508557313"]}


def _record(event_id, kind, event_type, event_url, **extra):
    """A clean record as the bot writes one (the record invariant)."""
    item = {"PK": f"ORG#d{OWNER}", "SK": f"EVENT#{event_id}", "event_id": event_id, "owner_id": f"d{OWNER}",
            "kind": kind, "type": event_type, "games": ["aacc"], "region": "north-america",
            "name": f"Name of {event_id}", "organizer_discord_id": OWNER, "organizer_name": "Melty NA",
            "event_url": event_url, "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z",
            **extra}
    if kind == "series":
        item.setdefault("frequency", "Weekly")
    if (kind, event_type) == ("standalone", "online"):
        item.setdefault("timezone", "America/New_York")
    return item


def _answer(tournament) -> Mock:
    response = Mock(ok=True, status_code=200)
    response.raise_for_status.return_value = None
    response.json.return_value = {"data": {"tournament": tournament}}
    return response


def _tournament(slug, start=START, end=END, short_slug=None):
    return {"slug": f"tournament/{slug}", "shortSlug": short_slug, "startAt": start, "endAt": end,
            "images": [{"url": ICON, "type": "profile"}]}


class RefreshCase(unittest.TestCase):
    def setUp(self):
        aws_mock = mock_aws()
        aws_mock.start()
        self.addCleanup(aws_mock.stop)
        self.table = boto3.resource("dynamodb", region_name="us-east-1").create_table(
            TableName="test-table",
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"}, {"AttributeName": "SK", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        self.secrets = boto3.client("secretsmanager", region_name="us-east-1")
        self.secrets.create_secret(Name="test-startgg-secret", SecretString=TOKEN)
        for name in ("_startgg_api_token", "_secretsmanager_client"):
            patcher = patch.object(worker_startgg_api, name, None)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.mock_post = self.patch(worker_startgg_api.requests, "post")
        self.mock_post.side_effect = self.api
        self.mock_get = self.patch(worker_startgg_api.requests, "get")
        self.mock_get.side_effect = self.website
        self.waits = []
        self.patch(startgg_refresh, "_wait").side_effect = self.waits.append
        # What start.gg knows: slug (or short name) -> tournament; short name -> redirect slug.
        self.tournaments = {}
        self.redirects = {}
        self.on_request = {}  # slug -> something to do when start.gg is asked for it

    def patch(self, target, name):
        patcher = patch.object(target, name)
        mock = patcher.start()
        self.addCleanup(patcher.stop)
        return mock

    def api(self, url, json=None, **kwargs):
        slug = json["variables"]["slug"]
        if slug in self.on_request:
            self.on_request[slug]()
        answer = self.tournaments.get(slug)
        if isinstance(answer, Exception):
            raise answer
        return _answer(answer)

    def website(self, url, **kwargs):
        short_name = url.rsplit("/", 1)[1]
        if short_name in self.redirects:
            return Mock(status_code=307, headers={"Location": f"/tournament/{self.redirects[short_name]}/details"})
        return Mock(status_code=404, headers={})

    def put(self, *records):
        for record in records:
            self.table.put_item(Item=record)

    def stored(self, event_id):
        return self.table.get_item(Key={"PK": f"ORG#d{OWNER}", "SK": f"EVENT#{event_id}"}).get("Item")

    def run_refresh(self):
        with self.assertLogs(level="INFO") as logs:
            counts = startgg_refresh.run(self.table)
        self.logs = logs.output
        return counts


class TestARun(RefreshCase):
    def setUp(self):
        super().setUp()
        self.put(
            _record("series", "series", "online", "https://www.start.gg/midweekmelty"),
            _record("srtour", "series", "online", "https://www.start.gg/tournament/melty-weekly-12"),
            _record("chall1", "series", "online", "https://challonge.com/melty"),
            _record("ended1", "standalone", "major", "https://www.start.gg/tournament/old-major",
                    start_at=PAST_END, end_at=PAST_END),
            _record("future", "standalone", "major", "https://www.start.gg/tournament/frosty-faustings-xix-2027",
                    start_at=FUTURE_START, end_at=FUTURE_END),
            _record("nodate", "standalone", "regional", "https://www.start.gg/house-party"),
            _record("online", "standalone", "online", "https://www.start.gg/tournament/lumina-cup",
                    start_at=FUTURE_START, end_at=FUTURE_END),
            _record("broken", "standalone", "regional", "https://www.start.gg/tournament/x") | {"kind": None},
            _record("fails1", "series", "online", "https://www.start.gg/tournament/flaky-weekly"),
        )
        self.table.update_item(Key={"PK": f"ORG#d{OWNER}", "SK": "EVENT#broken"}, UpdateExpression="REMOVE #k",
                               ExpressionAttributeNames={"#k": "kind"})
        self.table.put_item(Item={"PK": f"ORG#d{OWNER}", "SK": "PROFILE", "name": "old profile"})
        # The bot's config item: not an event, so neither refreshed, skipped nor counted.
        self.table.put_item(Item=CONFIG_ITEM)
        self.tournaments.update({
            "midweekmelty": _tournament("midweek-melting-50", short_slug="midweekmelty"),  # the API knows its shortSlug
            "melty-weekly-12": _tournament("melty-weekly-12"),
            "frosty-faustings-xix-2027": _tournament("frosty-faustings-xix-2027"),
            "house-party-eight-crazy-fights": _tournament("house-party-eight-crazy-fights"),
            "lumina-cup": _tournament("lumina-cup"),
            "flaky-weekly": requests.ConnectionError("down"),
        })
        self.redirects["house-party"] = "house-party-eight-crazy-fights"  # the API doesn't know it

    def test_it_refreshes_what_is_due_skips_the_rest_and_survives_a_failure(self):
        counts = self.run_refresh()
        self.assertEqual(counts, {"refreshed": 5, "unchanged": 0, "failed": 1, "changed": 0, "skipped": 3})
        for event_id in ("series", "srtour"):
            stored = self.stored(event_id)
            self.assertEqual(stored["current_dates"], {"aacc": {"start_at": START_AT, "end_at": END_AT}})
            self.assertNotIn("start_at", stored)
            self.assertEqual(stored["updated_at"], "2026-12-01T00:00:00Z")
        self.assertEqual(self.stored("series")["event_url"], "https://www.start.gg/midweekmelty")
        for event_id in ("future", "nodate", "online"):
            stored = self.stored(event_id)
            self.assertEqual((stored["start_at"], stored["end_at"]), (START_AT, END_AT))
        self.assertNotIn("current_dates", self.stored("future"))   # a major
        self.assertEqual(set(self.stored("online")["current_dates"]), {"aacc"})
        # A standalone short link becomes the tournament's link, as at save time.
        self.assertEqual(self.stored("nodate")["event_url"],
                         "https://www.start.gg/tournament/house-party-eight-crazy-fights")
        for event_id in ("chall1", "ended1", "broken", "fails1"):
            self.assertNotIn("synced_at", self.stored(event_id))
        for item in self.table.scan()["Items"]:
            if item["SK"].startswith("EVENT#") and item["event_id"] != "broken":
                with self.subTest(event_id=item["event_id"]):
                    record_invariant.assert_clean(self, item)

    def test_the_config_item_is_not_read_counted_or_written(self):
        counts = self.run_refresh()
        self.assertEqual(sum(counts.values()), 9)  # the nine EVENT# records, nothing else
        self.assertEqual(self.table.get_item(Key={"PK": "CONFIG", "SK": "CONFIG"})["Item"], CONFIG_ITEM)
        self.assertFalse(any("CONFIG" in line for line in self.logs))

    def test_it_is_paced_under_start_ggs_limit(self):
        self.run_refresh()
        # Six records due: a wait before each but the first, none for the three skipped.
        self.assertEqual(self.waits, [1.6] * 5)
        self.assertLessEqual(2 * 60 / 1.6, 80)

    def test_it_logs_one_summary_line_and_ids_only(self):
        self.run_refresh()
        summary = [line for line in self.logs if "[startgg_refresh] done" in line]
        self.assertEqual(len(summary), 1)
        self.assertIn("refreshed=5 unchanged=0 failed=1 changed=0 skipped=3", summary[0])
        self.assertTrue(any("failed event=fails1" in line for line in self.logs))
        text = "\n".join(self.logs)
        for secret_or_name in (TOKEN, "Name of", "Melty NA"):
            self.assertNotIn(secret_or_name, text)

    def test_a_second_run_counts_unchanged_records_and_still_stamps_them(self):
        self.run_refresh()
        first = self.stored("series")["synced_at"]
        with patch.object(startgg_refresh.startgg_lookup, "_now", return_value="2099-01-01T09:00:00Z"):
            counts = self.run_refresh()
        self.assertEqual((counts["refreshed"], counts["unchanged"]), (0, 5))
        self.assertNotEqual(self.stored("series")["synced_at"], first)
        self.assertEqual(self.stored("series")["synced_at"], "2099-01-01T09:00:00Z")
        self.assertEqual(self.stored("series")["updated_at"], "2026-12-01T00:00:00Z")


class TestBadPaths(RefreshCase):
    def setUp(self):
        super().setUp()
        self.put(_record("series", "series", "online", "https://www.start.gg/tournament/melty-weekly-12",
                         current_dates={"aacc": {"start_at": "2026-11-26T01:00:00Z", "end_at": "2026-11-26T05:00:00Z"}},
                         synced_at="2026-11-26T09:00:00Z"),
                 _record("major1", "standalone", "major", "https://www.start.gg/tournament/frosty-faustings-xix-2027",
                         start_at=FUTURE_START, end_at=FUTURE_END))
        self.before = {e: self.stored(e) for e in ("series", "major1")}

    def test_start_gg_down_for_the_whole_run_writes_nothing(self):
        self.mock_post.side_effect = requests.ConnectionError("down")
        counts = self.run_refresh()
        self.assertEqual((counts["failed"], counts["refreshed"]), (2, 0))
        self.assertEqual({e: self.stored(e) for e in self.before}, self.before)

    def test_a_missing_token_writes_nothing(self):
        self.secrets.delete_secret(SecretId="test-startgg-secret", ForceDeleteWithoutRecovery=True)
        counts = self.run_refresh()
        self.assertEqual(counts["failed"], 2)
        self.assertEqual({e: self.stored(e) for e in self.before}, self.before)
        self.assertTrue(any(worker_messages.STARTGG_NOT_SET_UP in line for line in self.logs))

    def test_a_short_link_neither_path_resolves_writes_nothing(self):
        self.table.update_item(Key={"PK": f"ORG#d{OWNER}", "SK": "EVENT#series"},
                               UpdateExpression="SET event_url = :u", ExpressionAttributeValues={":u": "https://www.start.gg/nowhere"})
        before = self.stored("series")
        self.tournaments["frosty-faustings-xix-2027"] = _tournament("frosty-faustings-xix-2027")
        counts = self.run_refresh()
        self.assertEqual((counts["failed"], counts["refreshed"]), (1, 1))
        self.assertEqual(self.stored("series"), before)

    def test_a_tournament_with_no_dates(self):
        self.tournaments["melty-weekly-12"] = _tournament("melty-weekly-12", start=None, end=None)
        self.tournaments["frosty-faustings-xix-2027"] = _tournament("frosty-faustings-xix-2027", start=None, end=None)
        counts = self.run_refresh()
        # The series loses its current_dates; the major's lookup fails and keeps its dates.
        self.assertEqual((counts["refreshed"], counts["failed"]), (1, 1))
        series = self.stored("series")
        self.assertNotIn("current_dates", series)
        self.assertNotEqual(series["synced_at"], "2026-11-26T09:00:00Z")
        self.assertEqual(self.stored("major1"), self.before["major1"])

    def test_a_record_changed_or_removed_mid_run_is_left_alone(self):
        def change_link():
            self.table.update_item(Key={"PK": f"ORG#d{OWNER}", "SK": "EVENT#series"},
                                   UpdateExpression="SET event_url = :u",
                                   ExpressionAttributeValues={":u": "https://www.start.gg/tournament/evo"})

        def remove():
            self.table.delete_item(Key={"PK": f"ORG#d{OWNER}", "SK": "EVENT#major1"})

        self.tournaments.update({"melty-weekly-12": _tournament("melty-weekly-12"),
                                 "frosty-faustings-xix-2027": _tournament("frosty-faustings-xix-2027")})
        self.on_request.update({"melty-weekly-12": change_link, "frosty-faustings-xix-2027": remove})
        counts = self.run_refresh()
        self.assertEqual(counts["changed"], 2)
        self.assertEqual(self.stored("series")["current_dates"]["aacc"]["start_at"], "2026-11-26T01:00:00Z")
        self.assertIsNone(self.stored("major1"))

    def test_an_unexpected_error_on_one_record_never_stops_the_run(self):
        real = startgg_refresh.startgg_lookup.refresh_event

        def boom_once(table, owner_id, event_id, *args, **kwargs):
            if event_id == "series":
                raise RuntimeError("boom")
            return real(table, owner_id, event_id, *args, **kwargs)

        self.tournaments["frosty-faustings-xix-2027"] = _tournament("frosty-faustings-xix-2027")
        with patch.object(startgg_refresh.startgg_lookup, "refresh_event", side_effect=boom_once):
            counts = self.run_refresh()
        self.assertEqual((counts["failed"], counts["refreshed"]), (1, 1))


class TestTheLiveTableAfterTheDeploy(RefreshCase):
    """The live table after 1.2.1's deploy: Midweek Melting as 1.2.0 left it
    (games both, the old current_start_at / current_end_at, read 2026-12-02),
    an online Type Lumina event, and a major, over Midweek Melting 50's shape."""
    def setUp(self):
        super().setUp()
        self.put(
            _record("1kroo9", "series", "online", "https://www.start.gg/midweekmelty", games=["aacc", "lumina"],
                    current_start_at="2026-12-03T01:30:00Z", current_end_at="2026-12-04T04:30:00Z",
                    synced_at="2026-12-02T09:00:00Z"),
            _record("lumcup", "standalone", "online", "https://www.start.gg/tournament/midweek-melting-50",
                    games=["lumina"]),
            _record("major1", "standalone", "major", "https://www.start.gg/tournament/midweek-melting-50"),
        )
        events = [{"startAt": 1796261400, "videogame": {"id": 22407}},   # 2026-12-03T01:30:00Z
                  {"startAt": 1796347800, "videogame": {"id": 36865}}]   # 2026-12-04T01:30:00Z
        midweek = {**_tournament("midweek-melting-50", start=1796261400, end=1796358600, short_slug="midweekmelty"),
                   "events": events}
        self.tournaments.update({"midweekmelty": midweek, "midweek-melting-50": midweek})

    def run_at(self, now):
        with patch.object(startgg_refresh.startgg_lookup, "_now", return_value=now):
            return self.run_refresh()

    def test_the_first_run_writes_current_dates_and_drops_the_old_attributes(self):
        counts = self.run_at("2026-12-02T12:00:00Z")
        self.assertEqual((counts["refreshed"], counts["failed"]), (3, 0))
        series = self.stored("1kroo9")
        self.assertEqual(series["current_dates"], {
            "aacc": {"start_at": "2026-12-03T01:30:00Z", "end_at": "2026-12-04T04:30:00Z"},
            "lumina": {"start_at": "2026-12-04T01:30:00Z", "end_at": "2026-12-04T04:30:00Z"},
        })
        for legacy in ("current_start_at", "current_end_at"):
            self.assertNotIn(legacy, series)
        lumcup = self.stored("lumcup")
        self.assertEqual((lumcup["start_at"], lumcup["end_at"]), ("2026-12-04T01:30:00Z", "2026-12-04T04:30:00Z"))
        self.assertEqual(lumcup["current_dates"],
                         {"lumina": {"start_at": "2026-12-04T01:30:00Z", "end_at": "2026-12-04T04:30:00Z"}})
        self.assertEqual((self.stored("major1")["start_at"], self.stored("major1")["end_at"]),
                         ("2026-12-03T01:30:00Z", "2026-12-04T04:30:00Z"))
        for event_id in ("1kroo9", "lumcup", "major1"):
            record_invariant.assert_clean(self, self.stored(event_id))

    def test_a_day_later_the_aacc_entry_is_its_most_recent_start(self):
        self.run_at("2026-12-03T12:00:00Z")
        self.assertEqual(self.stored("1kroo9")["current_dates"]["aacc"]["start_at"], "2026-12-03T01:30:00Z")
        self.assertEqual(self.stored("1kroo9")["current_dates"]["lumina"]["start_at"], "2026-12-04T01:30:00Z")

    def test_the_old_attributes_dont_get_the_record_skipped(self):
        import startgg_refresh as job
        self.assertTrue(job.is_complete(self.stored("1kroo9")))

    def test_a_failed_lookup_leaves_the_old_attributes_for_the_next_success(self):
        self.tournaments["midweekmelty"] = requests.ConnectionError("down")
        self.run_at("2026-12-02T12:00:00Z")
        self.assertEqual(self.stored("1kroo9")["current_end_at"], "2026-12-04T04:30:00Z")
        self.tournaments["midweekmelty"] = self.tournaments["midweek-melting-50"]
        self.run_at("2026-12-02T12:00:00Z")
        for legacy in ("current_start_at", "current_end_at"):
            self.assertNotIn(legacy, self.stored("1kroo9"))
        record_invariant.assert_clean(self, self.stored("1kroo9"))


class TestRegionTags(RefreshCase):
    """One tournament behind one short link with an NA and an EU Type Lumina
    bracket, and a series for each region with that link: the refresh passes
    each record's own region, so each follows its own bracket."""
    def setUp(self):
        super().setUp()
        link = "https://www.start.gg/meltymulti"
        self.put(_record("naser1", "series", "online", link, games=["lumina"], region="north-america"),
                 _record("euser1", "series", "online", link, games=["lumina"], region="emea"),
                 _record("asser1", "series", "online", link, games=["lumina"], region="asia"))
        events = [{"name": "Lumina NA", "startAt": 1796347800, "videogame": {"id": 36865}},   # 2026-12-04T01:30:00Z
                  {"name": "Lumina (EU)", "startAt": 1796410800, "videogame": {"id": 36865}}]  # 2026-12-04T19:00:00Z
        self.tournaments["meltymulti"] = {
            **_tournament("melty-multi-1", start=1796347800, end=1796428800, short_slug="meltymulti"), "events": events}

    def test_each_record_follows_its_own_regions_event(self):
        with patch.object(startgg_refresh.startgg_lookup, "_now", return_value="2026-12-02T12:00:00Z"):
            counts = self.run_refresh()
        self.assertEqual((counts["refreshed"], counts["failed"]), (3, 0))
        start = {event_id: self.stored(event_id)["current_dates"]["lumina"]["start_at"]
                 for event_id in ("naser1", "euser1", "asser1")}
        # Asia has no tagged event, so both count and the soonest wins.
        self.assertEqual(start, {"naser1": "2026-12-04T01:30:00Z", "euser1": "2026-12-04T19:00:00Z",
                                 "asser1": "2026-12-04T01:30:00Z"})
        for event_id in start:
            record_invariant.assert_clean(self, self.stored(event_id))

    def test_the_record_s_region_reaches_the_lookup(self):
        real = startgg_refresh.startgg_lookup.refresh_event
        seen = {}

        def spy(table, owner_id, event_id, kind, event_type, games, region, *args, **kwargs):
            seen[event_id] = region
            return real(table, owner_id, event_id, kind, event_type, games, region, *args, **kwargs)

        with patch.object(startgg_refresh.startgg_lookup, "refresh_event", side_effect=spy):
            self.run_refresh()
        self.assertEqual(seen, {"naser1": "north-america", "euser1": "emea", "asser1": "asia"})


def _entry(start, end=None):
    return {"start_at": start, "end_at": end or start}


PAST_START = (NOW - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
SERIES_LINK = "https://www.start.gg/tournament/melty-weekly-12"


class TestHourlyDue(unittest.TestCase):
    """Which records the hourly pass looks up (docs/events-design.md, "The hourly pass")."""
    now = NOW.strftime("%Y-%m-%dT%H:%M:%SZ")

    def due(self, item):
        return startgg_refresh.is_due_hourly(item, self.now)

    def series(self, **extra):
        return _record("s1", "series", "online", SERIES_LINK, **extra)

    def test_a_series_with_no_current_dates_is_due(self):
        self.assertTrue(self.due(self.series()))

    def test_a_series_whose_start_has_passed_or_is_now_is_due(self):
        for start in (PAST_START, self.now):
            with self.subTest(start=start):
                self.assertTrue(self.due(self.series(current_dates={"aacc": _entry(start)})))

    def test_a_series_with_only_future_starts_isnt_due(self):
        self.assertFalse(self.due(self.series(current_dates={"aacc": _entry(FUTURE_START)})))
        self.assertFalse(self.due(self.series(games=["aacc", "lumina"], current_dates={
            "aacc": _entry(FUTURE_START), "lumina": _entry(FUTURE_END)})))

    def test_one_game_past_and_one_future_is_due(self):
        self.assertTrue(self.due(self.series(games=["aacc", "lumina"], current_dates={
            "aacc": _entry(FUTURE_START), "lumina": _entry(PAST_START)})))

    def test_a_game_without_an_entry_or_an_entry_without_a_start_is_due(self):
        for current in ({"aacc": _entry(FUTURE_START)}, {"aacc": _entry(FUTURE_START), "lumina": {}},
                        {"aacc": _entry(FUTURE_START), "lumina": {"start_at": None}}, {}, "not a map"):
            with self.subTest(current=current):
                self.assertTrue(self.due(self.series(games=["aacc", "lumina"], current_dates=current)))

    def test_an_online_event_that_hasnt_ended_follows_its_current_dates(self):
        def online(**extra):
            return _record("o1", "standalone", "online", SERIES_LINK, **extra)
        self.assertTrue(self.due(online()))   # no dates yet
        self.assertTrue(self.due(online(start_at=PAST_START, end_at=FUTURE_END,
                                        current_dates={"aacc": _entry(PAST_START, FUTURE_END)})))
        self.assertFalse(self.due(online(start_at=FUTURE_START, end_at=FUTURE_END,
                                         current_dates={"aacc": _entry(FUTURE_START, FUTURE_END)})))

    def test_an_online_event_that_has_ended_isnt_due(self):
        self.assertFalse(self.due(_record("o1", "standalone", "online", SERIES_LINK, start_at=PAST_START,
                                          end_at=PAST_END, current_dates={"aacc": _entry(PAST_START, PAST_END)})))

    def test_majors_and_regionals_arent_due(self):
        for event_type in ("major", "regional"):
            with self.subTest(event_type=event_type):
                self.assertFalse(self.due(_record("m1", "standalone", event_type, SERIES_LINK)))
                self.assertFalse(self.due(_record("m1", "standalone", event_type, SERIES_LINK,
                                                  start_at=PAST_START, end_at=FUTURE_END)))

    def test_a_record_without_a_start_gg_link_isnt_due(self):
        for link in ("https://challonge.com/melty", "https://www.start.gg/league/melty/details"):
            with self.subTest(link=link):
                self.assertFalse(self.due(_record("s1", "series", "online", link)))
        no_link = self.series()
        del no_link["event_url"]
        self.assertFalse(self.due(no_link))

    def test_a_record_without_the_invariant_isnt_due(self):
        self.assertFalse(self.due(self.series(region="moon")))
        self.assertFalse(self.due({k: v for k, v in self.series().items() if k != "organizer_name"}))


class _RecordingTable:
    """The table, recording every update_item request."""
    def __init__(self, table):
        self.table = table
        self.updates = []

    def scan(self, **kwargs):
        return self.table.scan(**kwargs)

    def update_item(self, **kwargs):
        self.updates.append(kwargs)
        return self.table.update_item(**kwargs)


# A tournament whose only dates have passed: a series on it stays due every hour,
# and a lookup gives the same dates each time.
PAST_TS, PAST_END_TS = 1795654800, 1795669200   # 2026-11-26T01:00:00Z to 2026-11-26T05:00:00Z
PAST_AT, PAST_END_AT = "2026-11-26T01:00:00Z", "2026-11-26T05:00:00Z"
FAR_END_TS, FAR_END_AT = 4102444800, "2100-01-01T00:00:00Z"


class TestTheHourlyPass(RefreshCase):
    def setUp(self):
        super().setUp()
        self.tournaments.update({"melty-weekly-12": _tournament("melty-weekly-12"),
                                 "melty-weekly-11": _tournament("melty-weekly-11", start=PAST_TS, end=PAST_END_TS)})
        self.recording = _RecordingTable(self.table)

    def run_pass(self, pass_name="hourly"):
        with self.assertLogs(level="INFO") as logs:
            counts = startgg_refresh.run(self.recording, pass_name)
        self.logs = logs.output
        return counts

    def settled(self, event_id="done01", **extra):
        """A series on a finished tournament, already holding all a lookup would write."""
        return _record(event_id, "series", "online", "https://www.start.gg/tournament/melty-weekly-11",
                       **{"current_dates": {"aacc": _entry(PAST_AT, PAST_END_AT)}, "icon_url": ICON,
                          "synced_at": "2026-11-26T09:00:00Z", **extra})

    def test_records_that_arent_due_are_skipped_with_no_start_gg_request(self):
        self.put(_record("major1", "standalone", "major", SERIES_LINK),
                 _record("future", "series", "online", SERIES_LINK, current_dates={"aacc": _entry(FUTURE_START)}),
                 _record("chall1", "series", "online", "https://challonge.com/melty"),
                 _record("ended1", "standalone", "online", SERIES_LINK, start_at=PAST_START, end_at=PAST_END,
                         current_dates={"aacc": _entry(PAST_START, PAST_END)}))
        counts = self.run_pass()
        self.assertEqual(counts, {"refreshed": 0, "unchanged": 0, "failed": 0, "changed": 0, "skipped": 4})
        self.mock_post.assert_not_called()
        self.mock_get.assert_not_called()
        self.assertEqual(self.recording.updates, [])

    def test_an_unchanged_lookup_writes_nothing_not_even_synced_at(self):
        self.put(self.settled())
        before = self.stored("done01")
        counts = self.run_pass()
        self.assertEqual((counts["unchanged"], counts["refreshed"]), (1, 0))
        self.assertEqual(self.mock_post.call_count, 1)   # it was looked up
        self.assertEqual(self.recording.updates, [])
        self.assertEqual(self.stored("done01"), before)

    def test_the_weekly_run_still_writes_synced_at_on_the_same_unchanged_record(self):
        self.put(self.settled())
        counts = self.run_pass("weekly")
        self.assertEqual(counts["unchanged"], 1)
        self.assertEqual(len(self.recording.updates), 1)
        self.assertNotEqual(self.stored("done01")["synced_at"], "2026-11-26T09:00:00Z")

    def test_a_changed_lookup_writes_through_the_guarded_update(self):
        self.put(_record("moved1", "series", "online", SERIES_LINK, current_dates={"aacc": _entry(PAST_START)},
                         synced_at="2026-11-26T09:00:00Z"))
        counts = self.run_pass()
        self.assertEqual(counts["refreshed"], 1)
        stored = self.stored("moved1")
        self.assertEqual(stored["current_dates"], {"aacc": _entry(START_AT, END_AT)})
        self.assertNotEqual(stored["synced_at"], "2026-11-26T09:00:00Z")
        self.assertEqual(stored["updated_at"], "2026-12-01T00:00:00Z")
        [update] = self.recording.updates
        self.assertIn("attribute_exists(PK) AND #url = :url AND #kind = :kind AND #type = :type",
                      update["ConditionExpression"])
        record_invariant.assert_clean(self, stored)

    def test_a_series_with_no_current_dates_gets_them(self):
        self.put(_record("new001", "series", "online", SERIES_LINK))
        self.assertEqual(self.run_pass()["refreshed"], 1)
        self.assertEqual(self.stored("new001")["current_dates"], {"aacc": _entry(START_AT, END_AT)})

    def test_an_image_alone_counts_as_a_change(self):
        self.put(self.settled(icon_url="https://images.start.gg/images/tournament/1/old-icon.png"))
        self.assertEqual(self.run_pass()["refreshed"], 1)
        self.assertEqual(len(self.recording.updates), 1)
        self.assertEqual(self.stored("done01")["icon_url"], ICON)

    def test_a_hand_set_image_is_no_change(self):
        hand_set = "https://images.example.test/events/done01/icon-0123456789abcdef.png"
        self.put(self.settled(icon_url=hand_set))
        with patch.object(startgg_refresh.startgg_lookup.constants, "IMAGES_HOST", "images.example.test"):
            counts = self.run_pass()
        self.assertEqual(counts["unchanged"], 1)
        self.assertEqual(self.recording.updates, [])
        self.assertEqual(self.stored("done01")["icon_url"], hand_set)

    def test_an_online_events_short_link_rewritten_counts_as_a_change(self):
        # A long-running Online event whose dates already match: only the link changes.
        self.tournaments["lumina-league"] = _tournament("lumina-league", start=PAST_TS, end=FAR_END_TS)
        self.redirects["lumleague"] = "lumina-league"
        self.put(_record("onl001", "standalone", "online", "https://www.start.gg/lumleague", start_at=PAST_AT,
                         end_at=FAR_END_AT, current_dates={"aacc": _entry(PAST_AT, FAR_END_AT)}, icon_url=ICON))
        counts = self.run_pass()
        self.assertEqual(counts["refreshed"], 1)
        [update] = self.recording.updates
        self.assertEqual(self.stored("onl001")["event_url"], "https://www.start.gg/tournament/lumina-league")
        self.assertEqual((self.stored("onl001")["start_at"], self.stored("onl001")["end_at"]), (PAST_AT, FAR_END_AT))

    def test_it_is_paced_and_its_summary_names_the_pass(self):
        self.put(self.settled("done01"), self.settled("done02"),
                 _record("major1", "standalone", "major", SERIES_LINK))
        self.run_pass()
        self.assertEqual(self.waits, [startgg_refresh.PACE_SECONDS])
        [summary] = [line for line in self.logs if "[startgg_refresh] done" in line]
        self.assertIn("done pass=hourly refreshed=0 unchanged=2 failed=0 changed=0 skipped=1", summary)
        self.run_pass("weekly")
        [summary] = [line for line in self.logs if "[startgg_refresh] done" in line]
        self.assertIn("done pass=weekly ", summary)

    def test_a_failed_lookup_writes_nothing_and_counts_failed(self):
        self.put(_record("moved1", "series", "online", SERIES_LINK, current_dates={"aacc": _entry(PAST_START)}))
        self.tournaments["melty-weekly-12"] = requests.ConnectionError("down")
        counts = self.run_pass()
        self.assertEqual(counts["failed"], 1)
        self.assertEqual(self.recording.updates, [])


class _PagedTable:
    """The table, but every scan page holds at most two items, so a run spans pages."""
    def __init__(self, table):
        self.table = table
        self.pages = 0

    def scan(self, **kwargs):
        self.pages += 1
        return self.table.scan(Limit=2, **kwargs)

    def update_item(self, **kwargs):
        return self.table.update_item(**kwargs)


class TestPagedScan(RefreshCase):
    def test_a_scan_over_several_pages_reaches_every_record(self):
        ids = [f"page{i:02d}" for i in range(7)]
        self.put(*(_record(event_id, "series", "online", "https://www.start.gg/tournament/melty-weekly-12")
                   for event_id in ids))
        self.tournaments["melty-weekly-12"] = _tournament("melty-weekly-12")
        paged = _PagedTable(self.table)
        with self.assertLogs(level="INFO"):
            counts = startgg_refresh.run(paged)
        self.assertGreaterEqual(paged.pages, 4)
        self.assertEqual(counts["refreshed"], 7)
        for event_id in ids:
            self.assertEqual(self.stored(event_id)["current_dates"], {"aacc": {"start_at": START_AT, "end_at": END_AT}})


class TestHandlerAndMirrors(RefreshCase):
    def test_the_handler_runs_over_the_workers_table(self):
        services = Mock(dynamodb_table=self.table)
        with patch.object(startgg_refresh.aws_client, "get_aws_services", return_value=services), \
                self.assertLogs(level="INFO"):
            self.assertEqual(startgg_refresh.handler({"source": "aws.events"}, None)["refreshed"], 0)

    def test_the_handler_runs_the_hourly_pass_only_for_the_hourly_rules_input(self):
        services = Mock(dynamodb_table=self.table)
        cases = [({"pass": "hourly"}, "hourly"), ({"source": "aws.events", "detail-type": "Scheduled Event"}, "weekly"),
                 (None, "weekly"), ({}, "weekly"), ({"pass": "weekly"}, "weekly"), ({"pass": "Hourly"}, "weekly"),
                 ({"pass": ["hourly"]}, "weekly"), ("hourly", "weekly")]
        for event, pass_name in cases:
            with self.subTest(event=event), \
                    patch.object(startgg_refresh.aws_client, "get_aws_services", return_value=services), \
                    patch.object(startgg_refresh, "run", return_value={}) as run:
                startgg_refresh.handler(event, None)
                run.assert_called_once_with(self.table, pass_name)

    def test_its_complete_check_mirrors_the_bots(self):
        self.assertEqual(set(startgg_refresh.KIND_TYPE_PAIRS), set(event_helper.TYPE_LABELS))
        self.assertEqual({frozenset(g) for g in startgg_refresh.GAME_LISTS},
                         {frozenset(g.games) for g in event_helper.GAME_CHOICES.values()})
        self.assertEqual(list(startgg_refresh.REGIONS), list(event_helper.REGIONS))
        self.assertEqual(list(startgg_refresh.TIMEZONES), list(event_helper.TIMEZONES))

    def test_it_reads_start_gg_links_as_the_bot_stores_them(self):
        for typed in ("https://www.start.gg/tournament/Frosty-Faustings-XIX-2027/details", "https://start.gg/midweekmelty",
                      "https://www.start.gg/House-Party/details", "https://challonge.com/x",
                      "https://www.start.gg/league/melty/details", "https://www.start.gg/melty_weekly"):
            with self.subTest(typed=typed):
                stored = event_helper.normalize_event_url(typed)
                self.assertEqual(startgg_refresh.startgg_link(stored),
                                 (event_helper.startgg_slug(stored), event_helper.startgg_short_name(stored)))

    def test_the_cron_handler_is_in_the_worker_package(self):
        with open(startgg_refresh.__file__, encoding="utf-8") as module:
            self.assertIn("def handler(event, context):", module.read())
        self.assertEqual(json.loads(json.dumps(startgg_refresh.PACE_SECONDS)), 1.6)


if __name__ == "__main__":
    unittest.main()
