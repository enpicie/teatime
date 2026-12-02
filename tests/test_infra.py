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

    def test_table_has_a_keys_only_stream_and_cannot_be_destroyed(self):
        table = _block((INFRA / "dynamodb.tf").read_text(encoding="utf-8"), 'resource "aws_dynamodb_table" "bot_table"')
        self.assertRegex(table, r"stream_enabled\s*=\s*true")
        self.assertRegex(table, r'stream_view_type\s*=\s*"KEYS_ONLY"')
        self.assertRegex(_block(table, "lifecycle"), r"prevent_destroy\s*=\s*true")

    def test_stream_arn_is_an_output(self):
        output = _block((INFRA / "outputs.tf").read_text(encoding="utf-8"), 'output "dynamodb_stream_arn"')
        self.assertRegex(output, r"value\s*=\s*aws_dynamodb_table\.bot_table\.stream_arn")

    def test_no_stream_consumer_is_created_here(self):
        # Teatime owns no consumer (docs/events-design.md, "The stream").
        uses = [tf.name for tf in sorted(INFRA.glob("*.tf"))
                for _ in re.finditer(r"\.stream_arn\b", tf.read_text(encoding="utf-8"))]
        self.assertEqual(uses, ["outputs.tf"])

    def test_the_refresh_runs_weekly_from_an_eventbridge_rule(self):
        refresh = (INFRA / "startgg_refresh.tf").read_text(encoding="utf-8")
        rule = _block(refresh, 'resource "aws_cloudwatch_event_rule" "startgg_refresh_schedule"')
        self.assertRegex(rule, r'schedule_expression\s*=\s*"cron\(0 10 \? \* SUN \*\)"')
        target = _block(refresh, 'resource "aws_cloudwatch_event_target" "startgg_refresh"')
        self.assertRegex(target, r"rule\s*=\s*aws_cloudwatch_event_rule\.startgg_refresh_schedule\.name")
        self.assertRegex(target, r"arn\s*=\s*aws_lambda_function\.startgg_refresh\.arn")
        permission = _block(refresh, 'resource "aws_lambda_permission" "startgg_refresh_eventbridge"')
        self.assertRegex(permission, r'principal\s*=\s*"events\.amazonaws\.com"')
        self.assertRegex(permission, r"source_arn\s*=\s*aws_cloudwatch_event_rule\.startgg_refresh_schedule\.arn")
        self.assertRegex(permission, r"function_name\s*=\s*aws_lambda_function\.startgg_refresh\.function_name")
        # A rule, not EventBridge Scheduler: the deploy role's policy grants rule actions only.
        self.assertNotIn("aws_scheduler_schedule", refresh)
        # No retries of a failed run (Lambda's asynchronous default is two).
        retries = _block(refresh, 'resource "aws_lambda_function_event_invoke_config" "startgg_refresh"')
        self.assertRegex(retries, r"function_name\s*=\s*aws_lambda_function\.startgg_refresh\.function_name")
        self.assertRegex(retries, r"maximum_retry_attempts\s*=\s*0\b")

    def test_the_refresh_lambda_runs_the_handler_in_the_worker_package_from_its_zip(self):
        refresh = (INFRA / "startgg_refresh.tf").read_text(encoding="utf-8")
        function = _block(refresh, 'resource "aws_lambda_function" "startgg_refresh"')
        self.assertRegex(function, r'handler\s*=\s*"startgg_refresh\.handler"')
        self.assertRegex(function, r"s3_key\s*=\s*data\.aws_s3_object\.deferred_worker_zip_latest\.key")
        self.assertRegex(function, r"aws_lambda_layer_version\.deferred_worker_layer\.arn")
        self.assertRegex(function, r"STARTGG_SECRET_NAME\s*=\s*aws_secretsmanager_secret\.startgg_api_token\.name")
        worker = INFRA.parent.parent / "jobs" / "deferred_worker" / "startgg_refresh.py"
        self.assertIn("def handler(event, context):", worker.read_text(encoding="utf-8"))

    def test_the_refresh_role_has_only_what_it_needs(self):
        refresh = (INFRA / "startgg_refresh.tf").read_text(encoding="utf-8")
        role = _block(refresh, 'resource "aws_iam_role" "startgg_refresh_role"')
        self.assertRegex(role, r'name\s*=\s*"LambdaExecutionRole-')
        policy = _block(refresh, 'resource "aws_iam_role_policy" "startgg_refresh_policy"')
        actions = re.findall(r'"((?:dynamodb|secretsmanager|sqs|s3|events|iam|lambda):[A-Za-z*]+)"', policy)
        self.assertEqual(sorted(actions), ["dynamodb:Scan", "dynamodb:UpdateItem", "secretsmanager:GetSecretValue"])
        self.assertRegex(policy, r"Resource\s*=\s*aws_dynamodb_table\.bot_table\.arn\b")
        self.assertRegex(policy, r"Resource\s*=\s*aws_secretsmanager_secret\.startgg_api_token\.arn\b")
        self.assertRegex(_block(refresh, 'resource "aws_lambda_function" "startgg_refresh"'),
                         r"role\s*=\s*aws_iam_role\.startgg_refresh_role\.arn")

    def test_startgg_secret_has_the_name_the_readme_gives_and_the_worker_reads_it(self):
        startgg = (INFRA / "startgg.tf").read_text(encoding="utf-8")
        secret = _block(startgg, 'resource "aws_secretsmanager_secret" "startgg_api_token"')
        self.assertRegex(secret, r'name\s*=\s*"\$\{var\.app_name\}-startgg-api-token-\$\{var\.deployment_env\}"')
        worker = _block((INFRA / "deferred_worker.tf").read_text(encoding="utf-8"), 'resource "aws_lambda_function" "deferred_worker"')
        self.assertRegex(worker, r"STARTGG_SECRET_NAME\s*=\s*aws_secretsmanager_secret\.startgg_api_token\.name")
        readme = (INFRA.parent.parent / "README.md").read_text(encoding="utf-8")
        self.assertIn("`teatime-startgg-api-token-prod`", readme)

    def test_startgg_token_reaches_the_secret_from_the_repo_secret(self):
        """STARTGG_API_KEY repo secret -> release.yml -> workflow-deploy.yml -> Terraform -> the secret's value."""
        root = INFRA.parent.parent
        release = (root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        deploy = (root / ".github" / "workflows" / "workflow-deploy.yml").read_text(encoding="utf-8")
        self.assertIn("STARTGG_API_KEY: ${{ secrets.STARTGG_API_KEY }}", release)
        self.assertIn("TF_VAR_startgg_api_key=${{ secrets.STARTGG_API_KEY }}", deploy)
        variable = _block((INFRA / "variables.tf").read_text(encoding="utf-8"), 'variable "startgg_api_key"')
        self.assertRegex(variable, r"sensitive\s*=\s*true")
        version = _block((INFRA / "startgg.tf").read_text(encoding="utf-8"), 'resource "aws_secretsmanager_secret_version" "startgg_api_token"')
        self.assertRegex(version, r"secret_id\s*=\s*aws_secretsmanager_secret\.startgg_api_token\.id")
        self.assertRegex(version, r"secret_string\s*=\s*var\.startgg_api_key\b")

    def test_bot_lambda_gets_the_worker_queue(self):
        bot = _block((INFRA / "main.tf").read_text(encoding="utf-8"), 'resource "aws_lambda_function" "bot_lambda"')
        self.assertRegex(bot, r"DEFERRED_WORKER_QUEUE_URL\s*=\s*aws_sqs_queue\.deferred_worker\.url")

    def test_access_config_reaches_the_bot_lambda_from_config_env(self):
        """config.env -> release.yml -> workflow-deploy.yml -> Terraform -> the bot's environment."""
        root = INFRA.parent.parent
        config = dict(line.split("=", 1) for line in (root / "config.env").read_text(encoding="utf-8").splitlines() if "=" in line)
        self.assertEqual(config["ORGANIZER_ROLE_ID"], "1577055175468654673")
        self.assertEqual(config["ADMIN_DISCORD_IDS"], "221877940508557313")
        release = (root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        deploy = (root / ".github" / "workflows" / "workflow-deploy.yml").read_text(encoding="utf-8")
        variables = (INFRA / "variables.tf").read_text(encoding="utf-8")
        bot = _block((INFRA / "main.tf").read_text(encoding="utf-8"), 'resource "aws_lambda_function" "bot_lambda"')
        for env, var in (("ORGANIZER_ROLE_ID", "organizer_role_id"), ("ADMIN_DISCORD_IDS", "admin_discord_ids")):
            with self.subTest(env=env):
                self.assertIn(f'echo "{env}=${env}" >> $GITHUB_OUTPUT', release)
                self.assertIn(f"{env}: ${{{{ steps.set-vars.outputs.{env} }}}}", release)
                self.assertIn(f"{var}: ${{{{ needs.read-config.outputs.{env} }}}}", release)
                self.assertIn(f"TF_VAR_{var}=${{{{ inputs.{var} }}}}", deploy)
                self.assertRegex(_block(variables, f'variable "{var}"'), r'default\s*=\s*""')
                self.assertRegex(bot, rf"{env}\s*=\s*var\.{var}\b")


if __name__ == "__main__":
    unittest.main()
