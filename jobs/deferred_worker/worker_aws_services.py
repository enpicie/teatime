# MIRROR: src/aws_services.py — keep in sync (independent Lambda packaging prevents imports)
from dataclasses import dataclass


@dataclass
class AWSServices:
    """Bundle of pre-built AWS resource handles passed into deferred command
    handlers. Add a field per AWS resource the worker needs."""
    dynamodb_table: object
    # The images bucket's client (hand-set images); unset where none is needed.
    s3_client: object = None
