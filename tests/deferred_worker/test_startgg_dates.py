"""The worker half of saving a major or regional: start.gg is mocked at
requests.post, DynamoDB and Secrets Manager are moto. No network."""
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import boto3
import requests
from moto import mock_aws

import startgg_dates
import worker_messages
import worker_startgg_api

ORG, EVENT_ID = "d100000000000000001", "k7q2mz"
URL = "https://www.start.gg/tournament/frosty-faustings-xix-2027"
DETAILS = {
    "organizer_id": ORG, "event_id": EVENT_ID, "event_url": URL, "slug": "frosty-faustings-xix-2027",
    "head": "Saved: Frosty Faustings XIX (North America, Major)\nHosted by Melty NA",
    "tail": "It's on the events page: https://<site>/events/",
    "components": [{"type": 1, "components": [{"type": 2, "custom_id": f"event-details|{ORG}|{EVENT_ID}"}]}],
}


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


class TestStartggDates(unittest.TestCase):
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
        self.table.put_item(Item={"PK": f"ORG#{ORG}", "SK": f"EVENT#{EVENT_ID}", "event_id": EVENT_ID,
                                  "organizer_id": ORG, "type": "major", "name": "Frosty Faustings XIX", "event_url": URL})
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

    def run_job(self, details=None):
        return startgg_dates.handle_startgg_dates(details or DETAILS, _AWSServices(self.table))

    def saved(self):
        return self.table.get_item(Key={"PK": f"ORG#{ORG}", "SK": f"EVENT#{EVENT_ID}"}).get("Item")

    def test_times_are_saved_in_utc_and_the_reply_carries_discord_timestamps(self):
        self.mock_post.return_value = _startgg_answer({"startAt": _ts(2027, 2, 14, 15), "endAt": _ts(2027, 2, 17, 5)})
        result = self.run_job()

        saved = self.saved()
        self.assertEqual((saved["start_at"], saved["end_at"]), ("2027-02-14T15:00:00Z", "2027-02-17T05:00:00Z"))
        self.assertEqual(result["content"],
                         "Saved: Frosty Faustings XIX (North America, Major)\n"
                         f"Hosted by Melty NA · <t:{_ts(2027, 2, 14, 15)}:f> to <t:{_ts(2027, 2, 17, 5)}:f>\n"
                         "It's on the events page: https://<site>/events/")
        self.assertEqual(result["components"], DETAILS["components"])

        kwargs = self.mock_post.call_args.kwargs
        self.assertEqual(self.mock_post.call_args.args[0], "https://api.start.gg/gql/alpha")
        self.assertEqual(kwargs["json"]["variables"], {"slug": "frosty-faustings-xix-2027"})
        self.assertNotIn("timezone", kwargs["json"]["query"])
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer startgg-test-token")
        self.assertEqual(kwargs["timeout"], 10)

    def test_no_usable_end_uses_the_start(self):
        for end_at in (None, "soon", True, _ts(2027, 2, 14, 14)):
            with self.subTest(end_at=end_at):
                self.mock_post.return_value = _startgg_answer({"startAt": _ts(2027, 2, 14, 15), "endAt": end_at})
                result = self.run_job()
                saved = self.saved()
                self.assertEqual((saved["start_at"], saved["end_at"]), ("2027-02-14T15:00:00Z", "2027-02-14T15:00:00Z"))
                self.assertIn(f"Hosted by Melty NA · <t:{_ts(2027, 2, 14, 15)}:f>\n", result["content"])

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


if __name__ == "__main__":
    unittest.main()
