"""The worker half of saving an event with a start.gg link: start.gg is mocked at
requests.post, DynamoDB and Secrets Manager are moto. No network. Where the
worker writes a record, the record invariant is checked on the result (the
test, not the worker, imports it from src/)."""
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import boto3
import requests
from moto import mock_aws

import startgg_lookup
import worker_messages
import tests.record_invariant as record_invariant
import worker_startgg_api

ORG, EVENT_ID = "d100000000000000001", "k7q2mz"
URL = "https://www.start.gg/tournament/frosty-faustings-xix-2027"
# A save note the bot passes on; the reply ends with it.
TAIL = "I left out the community link: it has spaces in it."
DETAILS = {
    "owner_id": ORG, "event_id": EVENT_ID, "kind": "standalone", "event_type": "major", "event_url": URL, "slug": "frosty-faustings-xix-2027",
    "head": "Saved: Frosty Faustings XIX (North America, Major, AACC)",
    "tail": TAIL,
    "components": [{"type": 1, "components": [{"type": 2, "custom_id": f"event-details|{ORG}|{EVENT_ID}"}]}],
}


ICON = "https://images.start.gg/images/tournament/953720/image-2816b1594ed3a99465656ebed8add8cc.jpg"
BANNER = "https://images.start.gg/images/tournament/953720/image-d6eb32305ed2ed4ebfdaea9f48d45cdd.jpg"
OLD_ICON = "https://images.start.gg/images/tournament/953720/image-old-icon.jpg"
OLD_BANNER = "https://images.start.gg/images/tournament/953720/image-old-banner.jpg"
# start.gg's images as the live answer for Frosty gave them (2026-12-01).
IMAGES = [{"url": ICON, "type": "profile", "width": 1800, "height": 1800},
          {"url": BANNER, "type": "banner", "width": 1600, "height": 800}]


def _ts(*args) -> int:
    return int(datetime(*args, tzinfo=timezone.utc).timestamp())


def _startgg_answer(tournament) -> Mock:
    response = Mock(ok=True, status_code=200)
    response.raise_for_status.return_value = None
    response.json.return_value = {"data": {"tournament": tournament}}
    return response


class _AWSServices:
    def __init__(self, table):
        self.dynamodb_table = table


class _WorkerCase(unittest.TestCase):
    """One saved major, moto for AWS, start.gg mocked; no tests of its own."""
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
        # A clean major, as the bot saves one (docs/events-design.md, section 2.7).
        self.table.put_item(Item={"PK": f"ORG#{ORG}", "SK": f"EVENT#{EVENT_ID}", "event_id": EVENT_ID,
                                  "owner_id": ORG, "kind": "standalone", "type": "major", "games": ["aacc"],
                                  "region": "north-america", "name": "Frosty Faustings XIX", "event_url": URL,
                                  "organizer_discord_id": ORG[1:], "organizer_name": "Melty NA",
                                  "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z"})
        boto3.client("secretsmanager", region_name="us-east-1").create_secret(
            Name="test-startgg-secret", SecretString="startgg-test-token")
        # The token and client are cached per Lambda container; start each test cold.
        for name in ("_startgg_api_token", "_secretsmanager_client"):
            patcher = patch.object(worker_startgg_api, name, None)
            patcher.start()
            self.addCleanup(patcher.stop)
        post_patcher = patch.object(worker_startgg_api.requests, "post")
        self.mock_post = post_patcher.start()
        self.addCleanup(post_patcher.stop)
        get_patcher = patch.object(worker_startgg_api.requests, "get")
        self.mock_get = get_patcher.start()
        self.addCleanup(get_patcher.stop)

    def run_job(self, details=None):
        return startgg_lookup.handle_startgg_lookup(details or DETAILS, _AWSServices(self.table))

    def saved(self):
        return self.table.get_item(Key={"PK": f"ORG#{ORG}", "SK": f"EVENT#{EVENT_ID}"}).get("Item")

    def key(self):
        return {"PK": f"ORG#{ORG}", "SK": f"EVENT#{EVENT_ID}"}

    def assert_written_clean(self):
        record_invariant.assert_clean(self, self.saved())

    def set_saved(self, **values):
        names = ", ".join(f"#{k} = :{k}" for k in values)
        self.table.update_item(Key=self.key(), UpdateExpression=f"SET {names}",
                               ExpressionAttributeNames={f"#{k}": k for k in values},
                               ExpressionAttributeValues={f":{k}": v for k, v in values.items()})

    def answer(self, images, slug=None, short_slug=None):
        self.mock_post.return_value = _startgg_answer(
            {"slug": slug, "shortSlug": short_slug, "startAt": _ts(2027, 2, 14, 15), "endAt": _ts(2027, 2, 17, 5),
             "images": images})

    def answer_after_unknown_short_name(self, images):
        """The API knows no tournament by the short name; the slug the redirect gives answers."""
        self.mock_post.return_value = None
        self.mock_post.side_effect = [
            _startgg_answer(None),
            _startgg_answer({"startAt": _ts(2027, 2, 14, 15), "endAt": _ts(2027, 2, 17, 5), "images": images}),
        ]


class TestStartggDates(_WorkerCase):
    def test_times_are_saved_in_utc_and_the_reply_carries_discord_timestamps(self):
        self.mock_post.return_value = _startgg_answer({"startAt": _ts(2027, 2, 14, 15), "endAt": _ts(2027, 2, 17, 5)})
        result = self.run_job()

        saved = self.saved()
        self.assertEqual((saved["start_at"], saved["end_at"]), ("2027-02-14T15:00:00Z", "2027-02-17T05:00:00Z"))
        self.assertEqual(result["content"],
                         "Saved: Frosty Faustings XIX (North America, Major, AACC)"
                         f" · <t:{_ts(2027, 2, 14, 15)}:f> to <t:{_ts(2027, 2, 17, 5)}:f>\n"
                         + TAIL)
        self.assertEqual(result["components"], DETAILS["components"])

        kwargs = self.mock_post.call_args.kwargs
        self.assertEqual(self.mock_post.call_args.args[0], "https://api.start.gg/gql/alpha")
        self.assertEqual(kwargs["json"]["variables"], {"slug": "frosty-faustings-xix-2027"})
        self.assertNotIn("timezone", kwargs["json"]["query"])
        self.assertRegex(kwargs["json"]["query"], r"images\s*\{\s*url\s+type\s*\}")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer startgg-test-token")
        self.assertEqual(kwargs["timeout"], 10)
        self.assert_written_clean()
        # A tournament link needs no redirect, and keeps its link.
        self.mock_get.assert_not_called()
        self.assertEqual(saved["event_url"], URL)

    def test_no_usable_end_uses_the_start(self):
        for end_at in (None, "soon", True, _ts(2027, 2, 14, 14)):
            with self.subTest(end_at=end_at):
                self.mock_post.return_value = _startgg_answer({"startAt": _ts(2027, 2, 14, 15), "endAt": end_at})
                result = self.run_job()
                saved = self.saved()
                self.assertEqual((saved["start_at"], saved["end_at"]), ("2027-02-14T15:00:00Z", "2027-02-14T15:00:00Z"))
                self.assertIn(f"(North America, Major, AACC) · <t:{_ts(2027, 2, 14, 15)}:f>\n", result["content"])

    def test_failed_lookups_save_nothing_and_say_why(self):
        cases = {
            "unreachable": (requests.ConnectionError("down"), worker_messages.STARTGG_UNAVAILABLE),
            "no tournament": (_startgg_answer(None), worker_messages.STARTGG_NOT_FOUND),
            "no dates": (_startgg_answer({"startAt": None, "endAt": None}), worker_messages.STARTGG_NO_DATES),
            "start not a time": (_startgg_answer({"startAt": "2027-02-14", "endAt": None}), worker_messages.STARTGG_NO_DATES),
            "start out of range": (_startgg_answer({"startAt": 10 ** 20, "endAt": None}), worker_messages.STARTGG_NO_DATES),
        }
        for case, (answer, reason) in cases.items():
            with self.subTest(case=case):
                if isinstance(answer, Exception):
                    self.mock_post.side_effect, self.mock_post.return_value = answer, None
                else:
                    self.mock_post.side_effect, self.mock_post.return_value = None, answer
                result = self.run_job()
                self.assertIn(worker_messages.NO_DATES.format(reason=reason), result["content"])
                self.assertEqual(result["components"], DETAILS["components"])
                self.assertNotIn("start_at", self.saved())

    def test_http_error_from_startgg_is_unavailable(self):
        answer = Mock(ok=False, status_code=500)
        answer.raise_for_status.side_effect = requests.HTTPError("500")
        self.mock_post.return_value = answer
        self.assertIn(worker_messages.STARTGG_UNAVAILABLE, self.run_job()["content"])

    def test_missing_token_secret_says_startgg_isnt_set_up(self):
        boto3.client("secretsmanager", region_name="us-east-1").delete_secret(
            SecretId="test-startgg-secret", ForceDeleteWithoutRecovery=True)
        result = self.run_job()
        self.assertIn(worker_messages.STARTGG_NOT_SET_UP, result["content"])
        self.mock_post.assert_not_called()

    def test_event_removed_meanwhile_is_not_recreated(self):
        self.mock_post.return_value = _startgg_answer({"startAt": _ts(2027, 2, 14, 15), "endAt": _ts(2027, 2, 15, 15)})
        self.table.delete_item(Key={"PK": f"ORG#{ORG}", "SK": f"EVENT#{EVENT_ID}"})
        result = self.run_job()
        self.assertEqual(result, {"content": worker_messages.EVENT_CHANGED})
        self.assertIsNone(self.saved())

    def test_link_changed_meanwhile_keeps_the_dates_off(self):
        self.mock_post.return_value = _startgg_answer({"startAt": _ts(2027, 2, 14, 15), "endAt": _ts(2027, 2, 15, 15)})
        self.table.update_item(Key={"PK": f"ORG#{ORG}", "SK": f"EVENT#{EVENT_ID}"},
                               UpdateExpression="SET event_url = :u",
                               ExpressionAttributeValues={":u": "https://www.start.gg/tournament/evo-2027"})
        result = self.run_job()
        self.assertEqual(result, {"content": worker_messages.EVENT_CHANGED})
        self.assertNotIn("start_at", self.saved())

    def test_profile_becomes_the_icon_and_banner_the_banner_and_the_reply_leaves_them_out(self):
        self.answer(IMAGES)
        result = self.run_job()
        saved = self.saved()
        self.assertEqual((saved["icon_url"], saved["banner_url"]), (ICON, BANNER))
        self.assertEqual(saved["start_at"], "2027-02-14T15:00:00Z")
        self.assertNotIn("images.start.gg", result["content"])

    def test_one_image_or_none_stores_only_what_there_is(self):
        cases = {
            "icon only": ([IMAGES[0]], ICON, None),
            "banner only": ([IMAGES[1]], None, BANNER),
            "empty list": ([], None, None),
            "null": (None, None, None),
            "not a list": ({"url": ICON, "type": "profile"}, None, None),
            "other types only": ([{"url": ICON, "type": "avatar"}, "x", None, {"url": BANNER}], None, None),
        }
        for case, (images, icon, banner) in cases.items():
            with self.subTest(case=case):
                self.set_saved(icon_url=OLD_ICON, banner_url=OLD_BANNER)
                self.answer(images)
                self.run_job()
                saved = self.saved()
                self.assertEqual((saved.get("icon_url"), saved.get("banner_url")), (icon, banner))
                self.assertEqual(saved["start_at"], "2027-02-14T15:00:00Z")

    def test_an_image_removed_on_startgg_is_removed_from_the_event(self):
        self.answer(IMAGES)
        self.run_job()
        self.answer([IMAGES[0]])
        self.run_job()
        saved = self.saved()
        self.assertEqual(saved["icon_url"], ICON)
        self.assertNotIn("banner_url", saved)

    def test_the_first_image_of_a_type_is_the_one_used(self):
        self.answer([*IMAGES, {"url": OLD_ICON, "type": "profile"}, {"url": OLD_BANNER, "type": "banner"}])
        self.run_job()
        saved = self.saved()
        self.assertEqual((saved["icon_url"], saved["banner_url"]), (ICON, BANNER))

    def test_a_link_that_isnt_https_on_images_start_gg_is_treated_as_missing(self):
        path = "/images/tournament/953720/a.jpg"
        bad = {
            "http": "http://images.start.gg" + path,
            "another host": "https://evil.example" + path,
            "a subdomain": "https://cdn.images.start.gg" + path,
            "the parent host": "https://start.gg" + path,
            "a look-alike": "https://images.start.gg.evil.example" + path,
            "a login": "https://user@images.start.gg" + path,
            "a port": "https://images.start.gg:443" + path,
            "an empty port": "https://images.start.gg:" + path,
            "a backslash": "https://evil.example\\@images.start.gg" + path,
            "a space": "https://images.start.gg/a b.jpg",
            "a newline": "https://images.start.gg/a\nb.jpg",
            "javascript:": "javascript:alert(1)",
            "not a link": "images.start.gg" + path,
            "too long": "https://images.start.gg/" + "a" * (2001 - len("https://images.start.gg/")),
            "not text": 42,
            "missing": None,
        }
        for case, url in bad.items():
            with self.subTest(case=case):
                self.set_saved(icon_url=OLD_ICON)
                self.answer([{"url": url, "type": "profile"}, IMAGES[1]])
                self.run_job()
                saved = self.saved()
                self.assertNotIn("icon_url", saved)
                self.assertEqual(saved["banner_url"], BANNER)
                self.assertEqual(saved["start_at"], "2027-02-14T15:00:00Z")

    def test_a_link_at_the_length_cap_and_an_upper_case_host_are_kept(self):
        at_cap = "https://images.start.gg/" + "a" * (2000 - len("https://images.start.gg/"))
        for url in (at_cap, "https://IMAGES.Start.GG/images/a.jpg"):
            with self.subTest(url=url[:40]):
                self.answer([{"url": url, "type": "profile"}])
                self.run_job()
                self.assertEqual(self.saved()["icon_url"], url)

    def test_a_failed_lookup_keeps_the_dates_and_images_the_event_had(self):
        kept = {"start_at": "2027-02-14T15:00:00Z", "end_at": "2027-02-17T05:00:00Z",
                "icon_url": OLD_ICON, "banner_url": OLD_BANNER}
        self.set_saved(**kept)
        before = self.saved()
        self.mock_post.side_effect = requests.ConnectionError("down")
        result = self.run_job({**DETAILS, "start_at": kept["start_at"], "end_at": kept["end_at"]})
        self.assertEqual(self.saved(), before)
        self.assertEqual(result["content"],
                         "Saved: Frosty Faustings XIX (North America, Major, AACC)"
                         f" · <t:{_ts(2027, 2, 14, 15)}:f> to <t:{_ts(2027, 2, 17, 5)}:f>\n"
                         + worker_messages.DATES_KEPT.format(reason=worker_messages.STARTGG_UNAVAILABLE)
                         + f"\n{TAIL}")
        self.assertNotIn("No dates", result["content"])
        self.assertEqual(result["components"], DETAILS["components"])

    def test_link_changed_meanwhile_writes_no_images(self):
        self.answer(IMAGES)
        self.set_saved(event_url="https://www.start.gg/tournament/evo-2027")
        self.assertEqual(self.run_job(), {"content": worker_messages.EVENT_CHANGED})
        self.assertNotIn("icon_url", self.saved())
        self.assertNotIn("banner_url", self.saved())


class TestShortLinks(_WorkerCase):
    """A short link is asked of the API by its short name first; when the API
    knows no such tournament (house-party), start.gg's redirect, mocked at
    requests.get, gives the slug."""
    SHORT_URL = "https://www.start.gg/house-party"
    SHORT_DETAILS = {**DETAILS, "event_url": SHORT_URL, "slug": None, "short_name": "house-party"}

    def setUp(self):
        super().setUp()
        self.set_saved(event_url=self.SHORT_URL)

    def redirect(self, location, status=307):
        self.mock_get.side_effect = None
        self.mock_get.return_value = Mock(status_code=status, headers={"Location": location} if location else {})

    def test_a_short_name_the_api_knows_needs_no_redirect(self):
        # As the API answers for a tournament's own short slug, in any case ("FFXIX" for
        # Frosty Faustings XIX, observed 2026-12-02).
        for short_slug in ("house-party", "HOUSE-Party"):
            with self.subTest(short_slug=short_slug):
                self.set_saved(event_url=self.SHORT_URL)
                self.mock_get.reset_mock()
                self.answer(IMAGES, slug="tournament/house-party-eight-crazy-fights", short_slug=short_slug)
                with self.assertLogs(level="INFO") as logs:
                    self.run_job(self.SHORT_DETAILS)
                self.mock_get.assert_not_called()
                self.assertEqual(self.mock_post.call_args.kwargs["json"]["variables"], {"slug": "house-party"})
                self.assertEqual(self.saved()["event_url"],
                                 "https://www.start.gg/tournament/house-party-eight-crazy-fights")
                self.assertTrue(any("answered by the API" in line for line in logs.output))
                self.assert_written_clean()

    def test_a_tournament_with_another_or_no_short_slug_is_not_taken(self):
        # The API matched some other tournament (its full slug, say): the website decides.
        for short_slug in ("other-event", None):
            with self.subTest(short_slug=short_slug):
                self.set_saved(event_url=self.SHORT_URL)
                self.redirect("/tournament/house-party-eight-crazy-fights/details")
                self.mock_post.side_effect = [
                    _startgg_answer({"slug": "tournament/house-party", "shortSlug": short_slug,
                                     "startAt": _ts(2030, 1, 1), "endAt": _ts(2030, 1, 2), "images": []}),
                    _startgg_answer({"slug": "tournament/house-party-eight-crazy-fights", "shortSlug": "house-party",
                                     "startAt": _ts(2027, 2, 14, 15), "endAt": _ts(2027, 2, 17, 5), "images": IMAGES}),
                ]
                self.run_job(self.SHORT_DETAILS)
                saved = self.saved()
                self.assertEqual((saved["event_url"], saved["start_at"]),
                                 ("https://www.start.gg/tournament/house-party-eight-crazy-fights", "2027-02-14T15:00:00Z"))
                self.assertEqual(self.mock_get.call_args.args[0], "https://www.start.gg/house-party")

    def test_a_mismatched_tournament_and_a_failing_website_write_nothing(self):
        before = self.saved()
        self.redirect(None, 404)
        self.mock_post.return_value = _startgg_answer({"slug": "tournament/house-party", "shortSlug": "other",
                                                       "startAt": _ts(2030, 1, 1), "endAt": _ts(2030, 1, 2)})
        result = self.run_job(self.SHORT_DETAILS)
        self.assertIn(worker_messages.STARTGG_NOT_A_TOURNAMENT, result["content"])
        self.assertEqual(self.saved(), before)

    def test_the_api_down_is_a_failed_lookup_without_trying_the_redirect(self):
        self.mock_post.side_effect = requests.ConnectionError("down")
        result = self.run_job(self.SHORT_DETAILS)
        self.assertIn(worker_messages.STARTGG_UNAVAILABLE, result["content"])
        self.mock_get.assert_not_called()
        self.assertEqual(self.saved()["event_url"], self.SHORT_URL)

    def test_a_short_link_becomes_the_tournament_link_with_its_dates_and_images(self):
        self.redirect("/tournament/house-party-eight-crazy-fights/details")
        self.answer_after_unknown_short_name(IMAGES)
        with self.assertLogs(level="INFO") as logs:
            result = self.run_job(self.SHORT_DETAILS)
        self.assertTrue(any("answered by the website redirect" in line for line in logs.output))

        saved = self.saved()
        self.assertEqual(saved["event_url"], "https://www.start.gg/tournament/house-party-eight-crazy-fights")
        self.assertEqual(saved["start_at"], "2027-02-14T15:00:00Z")
        self.assertEqual((saved["icon_url"], saved["banner_url"]), (ICON, BANNER))
        self.assertIn(f"(North America, Major, AACC) · <t:{_ts(2027, 2, 14, 15)}:f>", result["content"])

        self.assertEqual(self.mock_get.call_args.args[0], "https://www.start.gg/house-party")
        self.assertIs(self.mock_get.call_args.kwargs["allow_redirects"], False)
        self.assertEqual(self.mock_get.call_args.kwargs["timeout"], 10)
        self.assertEqual(self.mock_post.call_args.kwargs["json"]["variables"],
                         {"slug": "house-party-eight-crazy-fights"})
        self.assert_written_clean()

    def test_every_redirect_status_and_an_absolute_location_are_followed(self):
        for status in (301, 302, 303, 307, 308):
            for location in ("/tournament/house-party-eight-crazy-fights",
                             "https://start.gg/tournament/house-party-eight-crazy-fights/register"):
                with self.subTest(status=status, location=location):
                    self.set_saved(event_url=self.SHORT_URL)
                    self.redirect(location, status)
                    self.answer_after_unknown_short_name(IMAGES)
                    self.run_job(self.SHORT_DETAILS)
                    self.assertEqual(self.saved()["event_url"],
                                     "https://www.start.gg/tournament/house-party-eight-crazy-fights")

    def test_a_short_link_that_leads_nowhere_saves_nothing_and_says_why(self):
        reason = worker_messages.STARTGG_NOT_A_TOURNAMENT
        cases = {
            "not found": (None, 404, reason),
            "a page, no redirect": (None, 200, reason),
            "no location": (None, 307, reason),
            "a league": ("/league/melty-league/details", 307, reason),
            "a hub": ("/hub/melty", 307, reason),
            "tournament with no slug": ("/tournament/", 307, reason),
            "a slug start.gg doesn't use": ("/tournament/Evil_Slug", 307, reason),
            "another site": ("https://evil.example/tournament/x", 307, reason),
            "a start.gg look-alike": ("https://start.gg.evil.example/tournament/x", 307, reason),
            "http": ("http://www.start.gg/tournament/x", 307, reason),
        }
        for case, (location, status, expected) in cases.items():
            with self.subTest(case=case):
                self.redirect(location, status)
                self.mock_post.reset_mock()
                self.mock_post.side_effect = None
                self.mock_post.return_value = _startgg_answer(None)
                result = self.run_job(self.SHORT_DETAILS)
                self.assertIn(worker_messages.NO_DATES.format(reason=expected), result["content"])
                saved = self.saved()
                self.assertEqual(saved["event_url"], self.SHORT_URL)
                self.assertNotIn("start_at", saved)
                # Only the API's look-up by short name, which found nothing.
                self.assertEqual([c.kwargs["json"]["variables"] for c in self.mock_post.call_args_list],
                                 [{"slug": "house-party"}])

    def test_start_gg_unreachable_for_the_redirect_says_so(self):
        self.mock_post.return_value = _startgg_answer(None)
        self.mock_get.side_effect = requests.ConnectionError("down")
        result = self.run_job(self.SHORT_DETAILS)
        self.assertIn(worker_messages.STARTGG_UNAVAILABLE, result["content"])
        self.assertEqual(self.saved()["event_url"], self.SHORT_URL)

    def test_a_short_name_the_bot_wouldnt_send_is_never_requested(self):
        for short_name in (None, "", "../tournament/x", "a/b", "house party", "x" * 101):
            with self.subTest(short_name=short_name):
                result = self.run_job({**self.SHORT_DETAILS, "short_name": short_name})
                self.assertIn(worker_messages.STARTGG_NOT_A_TOURNAMENT, result["content"])
        self.mock_get.assert_not_called()
        self.mock_post.assert_not_called()

    def test_a_short_link_changed_meanwhile_is_left_alone(self):
        self.redirect("/tournament/house-party-eight-crazy-fights/details")
        self.answer_after_unknown_short_name(IMAGES)
        self.set_saved(event_url="https://www.start.gg/tournament/evo-2027")
        self.assertEqual(self.run_job(self.SHORT_DETAILS), {"content": worker_messages.EVENT_CHANGED})
        saved = self.saved()
        self.assertEqual(saved["event_url"], "https://www.start.gg/tournament/evo-2027")
        self.assertNotIn("start_at", saved)


class TestSeries(_WorkerCase):
    """A series takes the same lookup: the images, and the dates of the edition
    its link leads to now as current_start_at / current_end_at. Its link stays
    as saved, and it never has start_at / end_at."""
    SHORT_URL = "https://www.start.gg/midweekmelty"
    HEAD = "Saved: Midweek Melting (North America, Online series, AACC)\nOrganized by enpicie · Biweekly"
    ONLINE_DETAILS = {**DETAILS, "kind": "series", "event_type": "online", "event_url": SHORT_URL, "slug": None,
                      "short_name": "midweekmelty", "head": HEAD}
    OLD_CURRENT = {"current_start_at": "2026-11-26T01:00:00Z", "current_end_at": "2026-11-26T05:00:00Z",
                   "synced_at": "2026-11-26T09:00:00Z"}

    def setUp(self):
        super().setUp()
        self.set_saved(kind="series", type="online", event_url=self.SHORT_URL, frequency="Biweekly")
        self.mock_get.return_value = Mock(status_code=307,
                                          headers={"Location": "/tournament/midweek-melting-50/details"})

    def test_a_short_link_gets_the_images_and_the_current_editions_dates(self):
        # As the API answered on 2026-12-02 (asked "MidweekMelty", it gave shortSlug "midweekmelty").
        self.answer(IMAGES, slug="tournament/midweek-melting-50", short_slug="midweekmelty")
        result = self.run_job(self.ONLINE_DETAILS)

        saved = self.saved()
        self.assertEqual((saved["icon_url"], saved["banner_url"]), (ICON, BANNER))
        self.assertEqual((saved["current_start_at"], saved["current_end_at"]),
                         ("2027-02-14T15:00:00Z", "2027-02-17T05:00:00Z"))
        self.assertRegex(saved["synced_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual((saved["event_url"], saved["updated_at"]), (self.SHORT_URL, "2026-12-01T00:00:00Z"))
        for absent in ("start_at", "end_at"):
            self.assertNotIn(absent, saved)
        current = worker_messages.CURRENT_EDITION.format(dates=f"<t:{_ts(2027, 2, 14, 15)}:f> to <t:{_ts(2027, 2, 17, 5)}:f>")
        self.assertEqual(result, {"content": f"{self.HEAD}\n{current}\n{DETAILS['tail']}",
                                  "components": DETAILS["components"]})
        self.assert_written_clean()
        self.assertEqual(self.mock_post.call_args.kwargs["json"]["variables"], {"slug": "midweekmelty"})
        self.mock_get.assert_not_called()

    def test_a_tournament_with_no_dates_removes_the_current_dates_and_keeps_the_images(self):
        self.set_saved(**self.OLD_CURRENT)
        self.mock_post.return_value = _startgg_answer({"startAt": None, "endAt": None, "images": IMAGES})
        result = self.run_job(self.ONLINE_DETAILS)
        saved = self.saved()
        self.assertEqual((saved["icon_url"], saved["banner_url"]), (ICON, BANNER))
        for absent in ("current_start_at", "current_end_at"):
            self.assertNotIn(absent, saved)
        self.assertNotEqual(saved["synced_at"], self.OLD_CURRENT["synced_at"])
        self.assertNotIn("Current edition", result["content"])
        self.assert_written_clean()

    def test_a_failed_lookup_keeps_the_images_and_the_current_dates_and_says_why(self):
        self.set_saved(icon_url=OLD_ICON, **self.OLD_CURRENT)
        self.mock_post.return_value = _startgg_answer(None)
        result = self.run_job(self.ONLINE_DETAILS)
        saved = self.saved()
        self.assertEqual(saved["icon_url"], OLD_ICON)
        self.assertEqual({k: saved[k] for k in self.OLD_CURRENT}, self.OLD_CURRENT)
        self.assertEqual(result["content"], f"{self.HEAD}\n"
                         f"{worker_messages.NO_IMAGES.format(reason=worker_messages.STARTGG_NOT_FOUND)}\n"
                         f"{DETAILS['tail']}")

    def test_a_tournament_link_gets_the_images(self):
        self.set_saved(event_url=URL)
        self.answer(IMAGES)
        self.run_job({**self.ONLINE_DETAILS, "event_url": URL, "slug": "frosty-faustings-xix-2027", "short_name": None})
        saved = self.saved()
        self.assertEqual((saved["icon_url"], saved["event_url"], saved["current_start_at"]),
                         (ICON, URL, "2027-02-14T15:00:00Z"))
        self.mock_get.assert_not_called()
        self.assert_written_clean()

    def test_a_failed_lookup_keeps_the_images_and_says_why(self):
        self.set_saved(icon_url=OLD_ICON)
        self.mock_post.return_value = _startgg_answer(None)
        result = self.run_job(self.ONLINE_DETAILS)
        self.assertEqual(self.saved()["icon_url"], OLD_ICON)
        self.assertEqual(result["content"], f"{self.HEAD}\n"
                         f"{worker_messages.NO_IMAGES.format(reason=worker_messages.STARTGG_NOT_FOUND)}\n"
                         f"{DETAILS['tail']}")

    def test_an_event_whose_type_changed_meanwhile_is_left_alone(self):
        self.answer(IMAGES)
        self.set_saved(type="major")
        self.assertEqual(self.run_job(self.ONLINE_DETAILS), {"content": worker_messages.EVENT_CHANGED})
        self.assertNotIn("icon_url", self.saved())

    def test_a_dated_lookup_for_an_event_now_online_writes_no_dates(self):
        self.set_saved(event_url=URL)
        self.answer(IMAGES)
        self.assertEqual(self.run_job(), {"content": worker_messages.EVENT_CHANGED})
        saved = self.saved()
        for absent in ("start_at", "icon_url"):
            self.assertNotIn(absent, saved)


class TestKindGuard(_WorkerCase):
    """The worker writes only to an event still of the kind and type the save
    named, and a job from before kinds existed writes nothing."""
    def test_a_job_without_a_kind_writes_nothing_and_asks_nothing_of_start_gg(self):
        self.answer(IMAGES)
        details = {k: v for k, v in DETAILS.items() if k != "kind"}
        self.assertEqual(self.run_job(details), {"content": worker_messages.EVENT_CHANGED})
        self.mock_post.assert_not_called()
        self.assertNotIn("start_at", self.saved())

    def test_an_event_whose_kind_changed_meanwhile_is_left_alone(self):
        self.answer(IMAGES)
        self.set_saved(kind="series")
        self.assertEqual(self.run_job(), {"content": worker_messages.EVENT_CHANGED})
        self.assertNotIn("start_at", self.saved())

    def test_an_event_without_a_kind_is_left_alone(self):
        # A record not migrated yet, or edited by hand.
        self.answer(IMAGES)
        self.table.update_item(Key=self.key(), UpdateExpression="REMOVE #kind", ExpressionAttributeNames={"#kind": "kind"})
        self.assertEqual(self.run_job(), {"content": worker_messages.EVENT_CHANGED})

    def test_an_online_event_gets_dates_like_any_standalone_event(self):
        self.set_saved(type="online", timezone="Asia/Tokyo")
        self.answer(IMAGES)
        self.run_job({**DETAILS, "event_type": "online"})
        self.assertEqual((self.saved()["start_at"], self.saved()["timezone"]), ("2027-02-14T15:00:00Z", "Asia/Tokyo"))
        self.assert_written_clean()

    def test_dates_start_gg_changed_are_named_in_the_reply(self):
        self.answer(IMAGES)
        for sent in (("2027-02-01T00:00:00Z", "2027-02-01T00:00:00Z"),  # other days typed
                     ("2027-02-14T15:00:00Z", "2027-02-14T15:00:00Z")):  # the start, but no end
            with self.subTest(sent=sent):
                result = self.run_job({**DETAILS, "start_at": sent[0], "end_at": sent[1]})
                self.assertEqual(self.saved()["start_at"], "2027-02-14T15:00:00Z")
                self.assertIn(f"\n{worker_messages.DATES_FROM_STARTGG}\n{TAIL}", result["content"])

    def test_dates_start_gg_agrees_with_or_none_sent_get_no_note(self):
        # An edit re-saves the dates its form showed: start.gg's own.
        self.answer(IMAGES)
        for sent in (("2027-02-14T15:00:00Z", "2027-02-17T05:00:00Z"), (None, None)):
            with self.subTest(sent=sent):
                result = self.run_job({**DETAILS, "start_at": sent[0], "end_at": sent[1]})
                self.assertNotIn(worker_messages.DATES_FROM_STARTGG, result["content"])

    def test_a_reply_with_no_notes_has_no_empty_line(self):
        self.answer(IMAGES)
        result = self.run_job({**DETAILS, "tail": ""})
        self.assertFalse(result["content"].endswith("\n"))
        self.mock_post.return_value = _startgg_answer(None)
        self.assertFalse(self.run_job({**DETAILS, "tail": ""})["content"].endswith("\n"))


if __name__ == "__main__":
    unittest.main()
