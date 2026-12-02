import importlib.util
import json
import os
import unittest
from unittest.mock import Mock, patch

import worker_messages

# Every job's entry point is handler.py, so it's loaded by path under a unique
# name rather than imported bare (see tests/job_imports.py).
_HANDLER_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "jobs", "deferred_worker", "handler.py")
_spec = importlib.util.spec_from_file_location("deferred_worker_handler", _HANDLER_PATH)
worker_handler = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(worker_handler)


def _sqs_event(command_name: str, details: dict = None) -> dict:
    payload = {
        "command_name": command_name,
        "event_body": {"application_id": "999", "token": "interaction-token", "data": {"custom_id": "event-new|m|0|1|N"}},
        "details": details or {"slug": "x"},
        "enqueued_at": 0,
    }
    return {"Records": [{"body": json.dumps(payload)}]}


class TestDeferredWorkerHandler(unittest.TestCase):
    def setUp(self):
        edit_patcher = patch.object(worker_handler.discord_followup, "edit_original")
        self.mock_edit = edit_patcher.start()
        self.addCleanup(edit_patcher.stop)

        self.services = Mock()
        services_patcher = patch.object(worker_handler.aws_client, "get_aws_services", return_value=self.services)
        services_patcher.start()
        self.addCleanup(services_patcher.stop)

    def test_known_job_gets_its_details_and_edits_the_reply_with_the_result(self):
        job = Mock(return_value={"content": "done", "components": [{"type": 1}]})
        with patch.dict(worker_handler._COMMAND_HANDLERS, {"startgg-lookup": job}):
            worker_handler.handler(_sqs_event("startgg-lookup", {"slug": "evo"}), Mock())

        job.assert_called_once_with({"slug": "evo"}, self.services)
        self.mock_edit.assert_called_once_with("999", "interaction-token", content="done", components=[{"type": 1}])

    def test_unknown_job_tells_the_user(self):
        worker_handler.handler(_sqs_event("not-registered"), Mock())
        self.assertEqual(self.mock_edit.call_args.args, ("999", "interaction-token", worker_messages.GENERAL_ERROR))

    def test_handler_exception_answers_with_general_error_instead_of_raising(self):
        # Raising would make SQS redeliver and re-run the job.
        with patch.dict(worker_handler._COMMAND_HANDLERS, {"startgg-lookup": Mock(side_effect=RuntimeError("boom"))}):
            worker_handler.handler(_sqs_event("startgg-lookup"), Mock())
        self.assertEqual(self.mock_edit.call_args.kwargs, {"content": worker_messages.GENERAL_ERROR})


class TestEditOriginal(unittest.TestCase):
    def test_edits_the_original_reply_privately_without_pings(self):
        import discord_followup
        with patch.object(discord_followup.requests, "patch", return_value=Mock(ok=True, status_code=200)) as mock_patch:
            discord_followup.edit_original("999", "tok", "x" * 2500, components=[{"type": 1}])
        url = mock_patch.call_args.args[0]
        payload = mock_patch.call_args.kwargs["json"]
        self.assertEqual(url, "https://discord.com/api/v10/webhooks/999/tok/messages/@original")
        self.assertLessEqual(len(payload["content"]), 2000)
        self.assertEqual(payload["allowed_mentions"], {"parse": []})
        self.assertEqual(payload["components"], [{"type": 1}])


if __name__ == "__main__":
    unittest.main()
