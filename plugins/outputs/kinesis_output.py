# plugins/outputs/kinesis_output.py
import json
from typing import List, Optional
import boto3
from base import Metric, OutputPlugin, WriteError

MAX_RECORDS, MAX_BYTES = 500, 4_500_000  # per request; Kinesis allows 5 MB


class KinesisOutput(OutputPlugin):
    """Sends every metric as one JSON record to an Amazon Kinesis data stream"""

    def __init__(self, stream: str, region: str = "us-east-1", partition_tag: Optional[str] = None,
                 access_key: Optional[str] = None, secret_key: Optional[str] = None,
                 endpoint_url: Optional[str] = None):
        """partition_tag: tag that chooses the shard, e.g. "host"; by default the metric name.
        Without access_key and secret_key boto3 looks for credentials as usual."""
        if bool(access_key) != bool(secret_key):
            raise ValueError("kinesis: access_key and secret_key must be given together")
        self.stream, self.partition_tag = stream, partition_tag
        self.client = boto3.client("kinesis", region_name=region, endpoint_url=endpoint_url,
                                   aws_access_key_id=access_key, aws_secret_access_key=secret_key)

    def _record(self, m: Metric) -> dict:
        data = {"name": m.name, "tags": m.tags, "fields": m.fields, "timestamp": m.timestamp}
        key = str(m.tags.get(self.partition_tag) or m.name) if self.partition_tag else m.name
        return {"Data": json.dumps(data, default=str).encode(), "PartitionKey": key[:256] or "-"}

    def write(self, metrics: List[Metric]):
        start = 0
        while start < len(metrics):
            records, size = [], 0
            for m in metrics[start:start + MAX_RECORDS]:
                record = self._record(m)
                size += len(record["Data"]) + len(record["PartitionKey"].encode())
                if records and size > MAX_BYTES:
                    break
                records.append(record)
            batch, rest = metrics[start:start + len(records)], metrics[start + len(records):]
            try:
                answer = self.client.put_records(StreamName=self.stream, Records=records)
            except Exception as e:
                raise WriteError(f"Kinesis stream {self.stream}: {e}", batch + rest) from e
            if answer["FailedRecordCount"]:  # some shards were busy
                failed = [(m, r) for m, r in zip(batch, answer["Records"]) if r.get("ErrorCode")]
                raise WriteError(f"Kinesis stream {self.stream} did not take {len(failed)} records: "
                                 f"{failed[0][1]['ErrorCode']}", [m for m, _ in failed] + rest)
            start += len(records)
