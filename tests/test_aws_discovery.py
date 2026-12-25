"""AWS resource discovery reads every page and tolerates fields AWS leaves out."""

import pytest

boto3 = pytest.importorskip("boto3")
from botocore.stub import Stubber  # noqa: E402

from extensions.cloud.providers.aws import AWSCloudProvider  # noqa: E402


def test_lambda_discovery_paginates_without_state_or_runtime():
    provider = AWSCloudProvider()
    provider._authenticated = True
    provider._lambda = boto3.client("lambda", region_name="us-east-1",
                                    aws_access_key_id="x", aws_secret_access_key="x")

    def fn(name):
        return {"FunctionName": name, "MemorySize": 128, "Timeout": 3}

    with Stubber(provider._lambda) as stub:
        stub.add_response("list_functions", {"Functions": [fn("a")], "NextMarker": "m"}, {})
        stub.add_response("list_functions", {"Functions": [fn("b")]}, {"Marker": "m"})
        assert [r["resource_id"] for r in provider.list_resources("lambda")] == ["a", "b"]
