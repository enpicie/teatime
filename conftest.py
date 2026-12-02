import sys
import os

# Allow running `pytest` directly from the project root without the Makefile.
# The Makefile sets PYTHONPATH=src; this does the same for bare pytest invocations.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

# Keep tests off real AWS. boto3 resolves credentials when the DynamoDB client
# is built (src/aws_client.py, at import), so without these it reads the host's
# AWS profile or probes instance metadata. Fake credentials and no config files
# mean only moto ever answers.
os.environ["AWS_ACCESS_KEY_ID"] = "testing"
os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"
os.environ["AWS_SESSION_TOKEN"] = "testing"
os.environ["AWS_CONFIG_FILE"] = os.devnull
os.environ["AWS_SHARED_CREDENTIALS_FILE"] = os.devnull
os.environ["AWS_EC2_METADATA_DISABLED"] = "true"
os.environ.pop("AWS_PROFILE", None)
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
# What Terraform sets on the Lambdas for hand-set images (terraform/infra/images.tf):
# read at import by src/constants.py and the worker's worker_constants.py.
os.environ.setdefault("IMAGES_HOST", "d111111abcdef8.cloudfront.net")
os.environ.setdefault("IMAGES_BUCKET", "teatime-images-test")
