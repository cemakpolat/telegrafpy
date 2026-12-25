# plugins/outputs/s3_output.py
import boto3
import gzip
import json
import logging
import uuid
from datetime import datetime
from typing import Optional, List
from botocore.exceptions import ClientError, BotoCoreError
from base import Metric, OutputPlugin, WriteError

logger = logging.getLogger(__name__)


class S3OutputPlugin(OutputPlugin):
    def __init__(self, bucket: str, region: str = "us-east-1",
                 batch_size: int = 100,
                 max_retries: int = 3,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 path_prefix: str = "metrics/",
                 compression: Optional[str] = None,
                 file_format: str = "jsonl",
                 access_key: Optional[str] = None,
                 secret_key: Optional[str] = None):
        if compression not in (None, "", "none", "gzip"):
            raise ValueError(f"s3 compression must be 'gzip' or 'none', got {compression!r}")
        if file_format not in ("jsonl", "json"):
            raise ValueError(f"s3 file_format must be 'jsonl' or 'json', got {file_format!r}")
        if bool(access_key) != bool(secret_key):
            raise ValueError("s3 access_key and secret_key must be given together")
        self.path_prefix = path_prefix
        self.gzip = compression == "gzip"
        self.file_format = file_format
        self.bucket = bucket
        self.region = region
        self.batch_size = batch_size
        self.max_retries = max_retries
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        try:
            credentials = {"aws_access_key_id": access_key,
                           "aws_secret_access_key": secret_key} if access_key else {}
            self.client = boto3.client("s3", region_name=region, **credentials)
            # Validate bucket exists
            self.client.head_bucket(Bucket=bucket)
            logger.info(f"S3OutputPlugin initialized for bucket: {bucket}")
        except ClientError as e:
            logger.error(f"Failed to access S3 bucket {bucket}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to initialize S3 client: {e}")
            raise

        self.metric_buffer = []

    def _apply_filters(self, metrics: List[Metric]) -> List[Metric]:
        """Apply namespace, namedrop, fielddrop, fieldpass filters"""
        filtered = []
        for metric in metrics:
            # namespace filter
            if self.namespace and not metric.name.startswith(self.namespace):
                continue

            # namedrop filter (exclude these metric names)
            if self.namedrop and metric.name in self.namedrop:
                continue

            # fielddrop filter (remove these fields)
            if self.fielddrop:
                metric.fields = {k: v for k, v in metric.fields.items() if k not in self.fielddrop}

            # fieldpass filter (keep only these fields)
            if self.fieldpass:
                metric.fields = {k: v for k, v in metric.fields.items() if k in self.fieldpass}

            # Skip metrics with no fields after filtering
            if metric.fields:
                filtered.append(metric)

        return filtered

    def _serialize_metric(self, metric: Metric) -> str:
        """Serialize metric to JSON with proper datetime handling"""
        def json_serializer(obj):
            if isinstance(obj, datetime):
                return obj.isoformat()
            raise TypeError(f"Object of type {type(obj)} is not JSON serializable")

        metric_data = {
            "name": metric.name,
            "tags": metric.tags,
            "fields": metric.fields,
            "timestamp": getattr(metric.timestamp, 'isoformat', lambda: metric.timestamp)() if hasattr(metric, 'timestamp') and metric.timestamp else datetime.utcnow().isoformat()
        }
        return json.dumps(metric_data, default=json_serializer)

    def _upload_batch(self, metrics: List[Metric]):
        """Upload a batch of metrics to S3"""
        if not metrics:
            return

        now = datetime.utcnow()
        timestamp = now.strftime("%Y%m%d_%H%M%S")
        batch_id = str(uuid.uuid4())[:8]
        # path_prefix may use Telegraf-style date placeholders, e.g. year={{.Year}}/
        prefix = self.path_prefix
        for placeholder, fmt in (("Year", "%Y"), ("Month", "%m"), ("Day", "%d"), ("Hour", "%H")):
            prefix = prefix.replace("{{." + placeholder + "}}", now.strftime(fmt))
        key = f"{prefix}{timestamp}_{batch_id}.{self.file_format}"

        lines = [self._serialize_metric(m) for m in metrics]
        if self.file_format == "json":  # one JSON array per object
            body = ("[" + ",".join(lines) + "]").encode('utf-8')
            extra = {"ContentType": "application/json"}
        else:  # jsonl: one JSON object per line
            body = "\n".join(lines).encode('utf-8')
            extra = {"ContentType": "application/jsonlines"}
        if self.gzip:
            body = gzip.compress(body)
            key += ".gz"
            extra["ContentEncoding"] = "gzip"

        for attempt in range(self.max_retries):
            try:
                self.client.put_object(
                    Bucket=self.bucket,
                    Key=key,
                    Body=body,
                    **extra
                )
                logger.info(f"Uploaded {len(metrics)} metrics to s3://{self.bucket}/{key}")
                return
            except (ClientError, BotoCoreError) as e:
                if attempt < self.max_retries - 1:
                    logger.warning(f"S3 upload attempt {attempt + 1} failed: {e}, retrying...")
                else:
                    raise WriteError(f"S3 upload to {self.bucket} failed: {e}", metrics) from e

    def write(self, metrics: list[Metric]):
        """Collect metrics and upload one object per batch_size metrics. Raises when an
        upload fails; that batch then leaves the buffer, the caller sends it again."""
        self.metric_buffer.extend(self._apply_filters(metrics))

        while len(self.metric_buffer) >= self.batch_size:
            batch = self.metric_buffer[:self.batch_size]
            self.metric_buffer = self.metric_buffer[self.batch_size:]
            self._upload_batch(batch)

    def close(self):
        """Flush remaining metrics and cleanup"""
        batch, self.metric_buffer = self.metric_buffer, []
        if batch:
            logger.info(f"Flushing {len(batch)} remaining metrics to S3")
            try:
                self._upload_batch(batch)
            except Exception as e:
                logger.error(f"{len(batch)} metrics lost: {e}")
