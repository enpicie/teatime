"""Text checks on terraform/infra for the settings tests elsewhere can't reach.
CI's `terraform validate` checks the syntax; these check the values."""
import re
import subprocess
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

    def test_the_hourly_pass_runs_the_same_lambda_from_a_second_rule(self):
        refresh = (INFRA / "startgg_refresh.tf").read_text(encoding="utf-8")
        rule = _block(refresh, 'resource "aws_cloudwatch_event_rule" "startgg_refresh_hourly"')
        self.assertRegex(rule, r'schedule_expression\s*=\s*"cron\(30 \* \* \* \? \*\)"')
        self.assertRegex(rule, r'name\s*=\s*"\$\{local\.startgg_refresh_name\}-hourly-\$\{var\.deployment_env\}"')
        target = _block(refresh, 'resource "aws_cloudwatch_event_target" "startgg_refresh_hourly"')
        self.assertRegex(target, r"rule\s*=\s*aws_cloudwatch_event_rule\.startgg_refresh_hourly\.name")
        self.assertRegex(target, r"arn\s*=\s*aws_lambda_function\.startgg_refresh\.arn")
        self.assertRegex(target, r'input\s*=\s*jsonencode\(\{\s*pass\s*=\s*"hourly"\s*\}\)')
        # The weekly rule sends no input, so its run is the weekly one.
        self.assertNotRegex(_block(refresh, 'resource "aws_cloudwatch_event_target" "startgg_refresh"'), r"\binput\b")
        permission = _block(refresh, 'resource "aws_lambda_permission" "startgg_refresh_hourly_eventbridge"')
        self.assertRegex(permission, r'principal\s*=\s*"events\.amazonaws\.com"')
        self.assertRegex(permission, r"source_arn\s*=\s*aws_cloudwatch_event_rule\.startgg_refresh_hourly\.arn")
        self.assertRegex(permission, r"function_name\s*=\s*aws_lambda_function\.startgg_refresh\.function_name")
        # Statement ids are unique per function.
        ids = re.findall(r'statement_id\s*=\s*"([^"]+)"', refresh)
        self.assertEqual(len(ids), len(set(ids)), ids)
        # One Lambda, one role: the pass adds the rule, its target and permission only.
        self.assertEqual(len(re.findall(r'resource "aws_lambda_function" ', refresh)), 1)
        self.assertEqual(len(re.findall(r'resource "aws_iam_role" ', refresh)), 1)
        self.assertEqual(len(re.findall(r'resource "aws_cloudwatch_event_rule" ', refresh)), 2)

    def test_a_refresh_that_starts_on_time_ends_before_the_other_pass_starts(self):
        # The weekly run starts at :00 and the hourly at :30; a timeout under 30 minutes
        # means neither can still be running when the other starts.
        function = _block((INFRA / "startgg_refresh.tf").read_text(encoding="utf-8"),
                          'resource "aws_lambda_function" "startgg_refresh"')
        self.assertLess(int(re.search(r"timeout\s*=\s*(\d+)", function).group(1)), 30 * 60)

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


class TestAccessConfigIsNotDeployed(unittest.TestCase):
    """Who may use the bot is the config item in the table, edited by hand; no
    release carries it. The environment names are built here so that a search
    for them finds nothing in the repo."""
    ROOT = INFRA.parent.parent
    ENV_NAMES = ("ORGANIZER" + "_ROLE_ID", "ADMIN" + "_DISCORD_IDS")
    VARS = ("organizer" + "_role_id", "admin" + "_discord_ids")

    def read(self, *parts):
        return self.ROOT.joinpath(*parts).read_text(encoding="utf-8")

    def test_the_bot_lambda_environment_is_exactly_what_it_needs(self):
        bot = _block(self.read("terraform", "infra", "main.tf"), 'resource "aws_lambda_function" "bot_lambda"')
        names = re.findall(r"^\s*([A-Z0-9_]+)\s*=", _block(_block(bot, "environment"), "variables"), re.M)
        self.assertEqual(names, ["REGION", "PUBLIC_KEY", "DYNAMODB_TABLE_NAME", "DEFERRED_WORKER_QUEUE_URL",
                                 "IMAGES_HOST"])

    def test_no_terraform_variable_for_it(self):
        for tf in sorted(INFRA.glob("*.tf")):
            for var in self.VARS:
                with self.subTest(file=tf.name, var=var):
                    self.assertNotIn(var, tf.read_text(encoding="utf-8"))

    def test_config_env_holds_only_the_release_settings(self):
        keys = [line.split("=", 1)[0] for line in self.read("config.env").splitlines() if "=" in line]
        self.assertEqual(keys, ["APP_NAME", "AWS_REGION", "ARTIFACT_S3_BUCKET_PROD", "PYTHON_RUNTIME",
                                "LAMBDA_ARCHITECTURE", "DISCORD_PUBLIC_KEY_PROD"])

    def test_release_reads_and_passes_every_other_setting_as_before(self):
        release = self.read(".github", "workflows", "release.yml")
        outputs = re.findall(r"^      ([A-Z0-9_]+): \$\{\{ steps\.set-vars\.outputs\.([A-Z0-9_]+) \}\}$", release, re.M)
        expected = ["APP_NAME", "AWS_REGION", "ARTIFACT_S3_BUCKET_PROD", "PYTHON_RUNTIME", "LAMBDA_ARCHITECTURE",
                    "DISCORD_PUBLIC_KEY", "APP_VERSION"]
        self.assertEqual(outputs, [(name, name) for name in expected])
        echoed = re.findall(r'^          echo "([A-Z0-9_]+)=\$([A-Z0-9_]+)" >> \$GITHUB_OUTPUT$', release, re.M)
        self.assertEqual(echoed, [(name, "DISCORD_PUBLIC_KEY_PROD" if name == "DISCORD_PUBLIC_KEY" else name)
                                  for name in expected])
        deploy_job = release[release.index("  deploy:"):release.index("  register-commands:")]
        passed = re.findall(r"^      ([a-z0-9_]+): ", deploy_job[deploy_job.index("    with:"):deploy_job.index("    secrets:")], re.M)
        self.assertEqual(passed, ["app_name", "aws_region", "python_runtime", "lambda_architecture", "app_version",
                                  "discord_public_key", "deployment_env", "artifact_s3_bucket", "force_rebuild_layer"])
        secrets = re.findall(r"^      ([A-Z0-9_]+): \$\{\{ secrets\.\1 \}\}$", deploy_job, re.M)
        self.assertEqual(secrets, ["AWS_ROLE_ARN_LAMBDA_APIGW_DDB_SQS", "AWS_ROLE_ARN_S3", "STARTGG_API_KEY"])

    def test_deploy_takes_every_other_input_and_passes_every_other_variable_as_before(self):
        deploy = self.read(".github", "workflows", "workflow-deploy.yml")
        inputs_block = deploy[deploy.index("    inputs:"):deploy.index("    secrets:")]
        inputs = re.findall(r"^      ([a-z0-9_]+):$", inputs_block, re.M)
        self.assertEqual(inputs, ["app_name", "deployment_env", "python_runtime", "aws_region", "artifact_s3_bucket",
                                  "app_version", "discord_public_key", "lambda_architecture", "force_rebuild_layer"])
        tf_vars = re.findall(r"^\s+TF_VAR_([a-z0-9_]+)=", deploy, re.M)
        self.assertEqual(tf_vars, ["app_name", "aws_region", "python_runtime", "architecture", "deployment_env",
                                   "bucket_name", "app_lambda_layer_s3_key", "app_lambda_layer_hash_s3_key",
                                   "deferred_worker_lambda_layer_s3_key", "deferred_worker_lambda_layer_hash_s3_key",
                                   "discord_public_key", "startgg_api_key"])
        # Every variable passed is one Terraform declares.
        declared = re.findall(r'^variable "([a-z0-9_]+)"', self.read("terraform", "infra", "variables.tf"), re.M)
        self.assertLessEqual(set(tf_vars), set(declared))

    def test_neither_name_is_anywhere_in_the_repo(self):
        try:
            listed = subprocess.run(["git", "ls-files"], cwd=self.ROOT, capture_output=True, text=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("git not available")
        for path in listed.splitlines():
            file = self.ROOT / path
            if not file.is_file() or file.suffix in {".png", ".jpg", ".zip"}:
                continue
            text = file.read_text(encoding="utf-8", errors="ignore")
            for name in self.ENV_NAMES + tuple(f"TF_VAR_{v}" for v in self.VARS):
                with self.subTest(path=path, name=name):
                    self.assertNotIn(name, text)


class TestImages(unittest.TestCase):
    """terraform/infra/images.tf: a private bucket, read only through CloudFront
    (OAC), written only by the deferred worker under events/."""
    def setUp(self):
        self.images = (INFRA / "images.tf").read_text(encoding="utf-8")

    def block(self, header):
        return _block(self.images, header)

    def test_the_bucket_is_private_kept_and_uniquely_named(self):
        bucket = self.block('resource "aws_s3_bucket" "images"')
        self.assertRegex(bucket, r'bucket\s*=\s*"\$\{var\.app_name\}-images-\$\{var\.deployment_env\}-'
                                 r'\$\{data\.aws_caller_identity\.current\.account_id\}"')
        self.assertRegex(_block(bucket, "lifecycle"), r"prevent_destroy\s*=\s*true")
        block = self.block('resource "aws_s3_bucket_public_access_block" "images"')
        for setting in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets"):
            with self.subTest(setting=setting):
                self.assertRegex(block, rf"{setting}\s*=\s*true")
        self.assertRegex(self.block('resource "aws_s3_bucket_ownership_controls" "images"'),
                         r'object_ownership\s*=\s*"BucketOwnerEnforced"')
        for absent in ("aws_s3_bucket_website_configuration", "aws_s3_bucket_versioning", "aws_s3_bucket_acl",
                       "aws_s3_bucket_cors_configuration"):
            self.assertNotIn(absent, self.images)

    def test_only_the_distribution_reads_the_bucket(self):
        policy = self.block('resource "aws_s3_bucket_policy" "images"')
        self.assertRegex(policy, r'Principal\s*=\s*\{\s*Service\s*=\s*"cloudfront\.amazonaws\.com"\s*\}')
        self.assertEqual(re.findall(r'"(s3:[A-Za-z*]+)"', policy), ["s3:GetObject"])
        self.assertRegex(policy, r'"AWS:SourceArn"\s*=\s*aws_cloudfront_distribution\.images\.arn')
        self.assertRegex(policy, r'Resource\s*=\s*"\$\{aws_s3_bucket\.images\.arn\}/\*"')
        oac = self.block('resource "aws_cloudfront_origin_access_control" "images"')
        self.assertRegex(oac, r'origin_access_control_origin_type\s*=\s*"s3"')
        self.assertRegex(oac, r'signing_behavior\s*=\s*"always"')
        self.assertRegex(oac, r'signing_protocol\s*=\s*"sigv4"')

    def test_the_distribution(self):
        distribution = self.block('resource "aws_cloudfront_distribution" "images"')
        origin = _block(distribution, "origin {")
        self.assertRegex(origin, r"origin_access_control_id\s*=\s*aws_cloudfront_origin_access_control\.images\.id")
        self.assertRegex(origin, r"domain_name\s*=\s*aws_s3_bucket\.images\.bucket_regional_domain_name")
        behavior = _block(distribution, "default_cache_behavior")
        self.assertRegex(behavior, r'viewer_protocol_policy\s*=\s*"redirect-to-https"')
        self.assertRegex(behavior, r'allowed_methods\s*=\s*\["GET", "HEAD"\]')
        self.assertRegex(behavior, r"cache_policy_id\s*=\s*data\.aws_cloudfront_cache_policy\.caching_optimized\.id")
        self.assertRegex(behavior, r"response_headers_policy_id\s*=\s*aws_cloudfront_response_headers_policy\.images\.id")
        self.assertRegex(self.block('data "aws_cloudfront_cache_policy" "caching_optimized"'),
                         r'name\s*=\s*"Managed-CachingOptimized"')
        self.assertRegex(_block(distribution, "viewer_certificate"), r"cloudfront_default_certificate\s*=\s*true")
        self.assertRegex(distribution, r'price_class\s*=\s*"PriceClass_100"')
        self.assertRegex(_block(distribution, "lifecycle"), r"prevent_destroy\s*=\s*true")

    def test_the_response_headers(self):
        headers = self.block('resource "aws_cloudfront_response_headers_policy" "images"')
        cors = _block(headers, "cors_config")
        self.assertRegex(_block(cors, "access_control_allow_origins"), r'items\s*=\s*\["\*"\]')
        self.assertRegex(_block(cors, "access_control_allow_methods"), r'items\s*=\s*\["GET", "HEAD"\]')
        self.assertRegex(cors, r"access_control_allow_credentials\s*=\s*false")
        self.assertRegex(_block(_block(headers, "security_headers_config"), "content_type_options"),
                         r"override\s*=\s*true")

    def test_the_worker_may_only_put_and_delete_under_events(self):
        policy = self.block('resource "aws_iam_role_policy" "deferred_worker_images_policy"')
        self.assertRegex(policy, r"role\s*=\s*aws_iam_role\.deferred_worker_role\.id")
        self.assertEqual(sorted(re.findall(r'"(s3:[A-Za-z*]+)"', policy)), ["s3:DeleteObject", "s3:PutObject"])
        self.assertEqual(re.findall(r"Resource\s*=\s*(.+)", policy), ['"${aws_s3_bucket.images.arn}/events/*"'])

    def test_no_other_role_gets_s3(self):
        # The bot's role and the refresh's role: no s3 action in any policy but the worker's images policy.
        for tf in sorted(INFRA.glob("*.tf")):
            text = tf.read_text(encoding="utf-8")
            for header in re.findall(r'resource "aws_iam_role_policy" "[a-z_]+"', text):
                if "deferred_worker_images_policy" in header:
                    continue
                with self.subTest(policy=header):
                    policy = _block(text, header)
                    self.assertNotIn("aws_s3_bucket.images", policy)
                    self.assertNotRegex(policy, r'"s3:')

    def test_the_host_reaches_all_three_lambdas_and_the_bucket_only_the_worker(self):
        lambdas = {
            "bot": ("main.tf", 'resource "aws_lambda_function" "bot_lambda"'),
            "worker": ("deferred_worker.tf", 'resource "aws_lambda_function" "deferred_worker"'),
            "refresh": ("startgg_refresh.tf", 'resource "aws_lambda_function" "startgg_refresh"'),
        }
        for name, (file, header) in lambdas.items():
            with self.subTest(lambda_=name):
                function = _block((INFRA / file).read_text(encoding="utf-8"), header)
                variables = _block(_block(function, "environment"), "variables")
                self.assertRegex(variables, r"IMAGES_HOST\s*=\s*aws_cloudfront_distribution\.images\.domain_name")
                if name == "worker":
                    self.assertRegex(variables, r"IMAGES_BUCKET\s*=\s*aws_s3_bucket\.images\.bucket")
                else:
                    self.assertNotIn("IMAGES_BUCKET", variables)

    def test_outputs_give_a_reader_the_images_base_url(self):
        outputs = (INFRA / "outputs.tf").read_text(encoding="utf-8")
        self.assertRegex(_block(outputs, 'output "images_base_url"'),
                         r'value\s*=\s*"https://\$\{aws_cloudfront_distribution\.images\.domain_name\}"')
        self.assertRegex(_block(outputs, 'output "images_bucket_name"'), r"value\s*=\s*aws_s3_bucket\.images\.bucket")


if __name__ == "__main__":
    unittest.main()
