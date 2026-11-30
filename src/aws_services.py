from dataclasses import dataclass

from mypy_boto3_dynamodb.service_resource import Table

@dataclass
class AWSServices:
    """Container bundling the AWS resource clients the bot needs, so handlers
    receive one injectable dependency. Add a field per AWS resource."""
    dynamodb_table: Table
