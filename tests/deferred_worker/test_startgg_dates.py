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

    def test_dates_are_saved_in_the_tournaments_time_zone_and_the_reply_carries_them(self):
        # 14 Feb 2027 09:00 to 16 Feb 2027 23:00 in Chicago; the end is already 17 Feb in UTC.
        self.mock_post.return_value = _startgg_answer({"startAt": _ts(2027, 2, 14, 15), "endAt": _ts(2027, 2, 17, 5),
                                                       "timezone": "America/Chicago"})
        result = self.run_job()

        saved = self.saved()
        self.assertEqual((saved["start_date"], saved["end_date"]), ("2027-02-14", "2027-02-16"))
        self.assertEqual(result["content"],
                         "Saved: Frosty Faustings XIX (North America, Major)\n"
                         "Hosted by Melty NA · Sun 14 Feb 2027 to Tue 16 Feb 2027\n"
                         "It's on the events page: https://<site>/events/")
        self.assertEqual(result["components"], DETAILS["components"])

        kwargs = self.mock_post.call_args.kwargs
        self.assertEqual(self.mock_post.call_args.args[0], "https://api.start.gg/gql/alpha")
        self.assertEqual(kwargs["json"]["variables"], {"slug": "frosty-faustings-xix-2027"})
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer startgg-test-token")
        self.assertEqual(kwargs["timeout"], 10)

    def test_missing_end_or_time_zone_defaults_to_one_utc_day(self):
        self.mock_post.return_value = _startgg_answer({"startAt": _ts(2027, 2, 14, 15), "endAt": None, "timezone": None})
        self.run_job()
        saved = self.saved()
        self.assertEqual((saved["start_date"], saved["end_date"]), ("2027-02-14", "2027-02-14"))

    def test_failed_lookups_save_nothing_and_say_why(self):
        cases = {
            "unreachable": (requests.ConnectionError("down"), worker_messages.STARTGG_UNAVAILABLE),
            "no tournament": (_startgg_answer(None), worker_messages.STARTGG_NOT_FOUND),
            "no dates": (_startgg_answer({"startAt": None, "endAt": None, "timezone": None}), worker_messages.STARTGG_NO_DATES),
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
                self.assertNotIn("start_date", self.saved())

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
        self.mock_post.return_value = _startgg_answer({"startAt": _ts(2027, 2, 14, 15), "endAt": _ts(2027, 2, 15, 15), "timezone": "UTC"})
        self.table.delete_item(Key={"PK": f"ORG#{ORG}", "SK": f"EVENT#{EVENT_ID}"})
        result = self.run_job()
        self.assertEqual(result, {"content": worker_messages.EVENT_CHANGED})
        self.assertIsNone(self.saved())

    def test_link_changed_meanwhile_keeps_the_dates_off(self):
        self.mock_post.return_value = _startgg_answer({"startAt": _ts(2027, 2, 14, 15), "endAt": _ts(2027, 2, 15, 15), "timezone": "UTC"})
        self.table.update_item(Key={"PK": f"ORG#{ORG}", "SK": f"EVENT#{EVENT_ID}"},
                               UpdateExpression="SET event_url = :u",
                               ExpressionAttributeValues={":u": "https://www.start.gg/tournament/evo-2027"})
        result = self.run_job()
        self.assertEqual(result, {"content": worker_messages.EVENT_CHANGED})
        self.assertNotIn("start_date", self.saved())


if __name__ == "__main__":
    unittest.main()
