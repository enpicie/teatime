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
        stage = _block((INFRA / "main.tf").read_text(), 'resource "aws_apigatewayv2_stage" "env_stage"')
        settings = _block(stage, "route_settings")
        self.assertRegex(settings, r"route_key\s*=\s*aws_apigatewayv2_route\.default\.route_key")
        self.assertEqual(re.search(r"throttling_rate_limit\s*=\s*(\d+)", settings).group(1), "10")
        self.assertEqual(re.search(r"throttling_burst_limit\s*=\s*(\d+)", settings).group(1), "20")

    def test_table_keeps_the_template_name(self):
        table = _block((INFRA / "dynamodb.tf").read_text(), 'resource "aws_dynamodb_table" "bot_table"')
        self.assertRegex(table, r'name\s*=\s*"\$\{var\.app_name\}-data-\$\{var\.deployment_env\}"')


if __name__ == "__main__":
    unittest.main()
