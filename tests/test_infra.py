"""Text checks on terraform/infra for the settings tests elsewhere can't reach.
CI's `terraform validate` checks the syntax; these check the values."""
import re
import unittest
from pathlib import Path

INFRA = Path(__file__).resolve().parent.parent / "terraform" / "infra"


def _block(text: str, header: str) -> str:
    """The body of the first block starting with `header`, by brace matching."""
    start = text.index(header)
    depth, i = 0, text.index("{", start)
    for j in range(i, len(text)):
        depth += {"{": 1, "}": -1}.get(text[j], 0)
        if depth == 0:
            return text[i:j + 1]
    raise ValueError(f"unclosed block {header}")


class TestInfra(unittest.TestCase):
    def test_bot_route_is_throttled(self):
        stage = _block((INFRA / "main.tf").read_text(encoding="utf-8"), 'resource "aws_apigatewayv2_stage" "env_stage"')
        settings = _block(stage, "route_settings")
        self.assertRegex(settings, r"route_key\s*=\s*aws_apigatewayv2_route\.default\.route_key")
        self.assertEqual(re.search(r"throttling_rate_limit\s*=\s*(\d+)", settings).group(1), "10")
        self.assertEqual(re.search(r"throttling_burst_limit\s*=\s*(\d+)", settings).group(1), "20")

    def test_table_keeps_the_template_name(self):
        table = _block((INFRA / "dynamodb.tf").read_text(encoding="utf-8"), 'resource "aws_dynamodb_table" "bot_table"')
        self.assertRegex(table, r'name\s*=\s*"\$\{var\.app_name\}-data-\$\{var\.deployment_env\}"')

    def test_startgg_secret_has_the_name_the_readme_gives_and_the_worker_reads_it(self):
        secret = _block((INFRA / "startgg.tf").read_text(encoding="utf-8"), 'resource "aws_secretsmanager_secret" "startgg_api_token"')
        self.assertRegex(secret, r'name\s*=\s*"\$\{var\.app_name\}-startgg-api-token-\$\{var\.deployment_env\}"')
        worker = _block((INFRA / "deferred_worker.tf").read_text(encoding="utf-8"), 'resource "aws_lambda_function" "deferred_worker"')
        self.assertRegex(worker, r"STARTGG_SECRET_NAME\s*=\s*aws_secretsmanager_secret\.startgg_api_token\.name")
        readme = (INFRA.parent.parent / "README.md").read_text(encoding="utf-8")
        self.assertIn("--secret-id teatime-startgg-api-token-prod", readme)

    def test_bot_lambda_gets_the_worker_queue(self):
        bot = _block((INFRA / "main.tf").read_text(encoding="utf-8"), 'resource "aws_lambda_function" "bot_lambda"')
        self.assertRegex(bot, r"DEFERRED_WORKER_QUEUE_URL\s*=\s*aws_sqs_queue\.deferred_worker\.url")


if __name__ == "__main__":
    unittest.main()
