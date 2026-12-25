# plugins/outputs/s3_output.py
import boto3
import json
import logging
import uuid
from datetime import datetime
from typing import Optional, List
from botocore.exceptions import ClientError, BotoCoreError
from base import Metric, OutputPlugin

logger = logging.getLogger(__name__)


class S3OutputPlugin(OutputPlugin):
    def __init__(self, bucket: str, region: str = "us-east-1",
                 batch_size: int = 100,
                 max_retries: int = 3,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.bucket = bucket
        self.region = region
        self.batch_size = batch_size
        self.max_retries = max_retries
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        try:
            self.client = boto3.client("s3", region_name=region)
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

        timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        batch_id = str(uuid.uuid4())[:8]
        key = f"metrics/{timestamp}_{batch_id}.jsonl"

        # Create JSONL format (one JSON object per line)
        body = "\n".join([self._serialize_metric(m) for m in metrics])

        for attempt in range(self.max_retries):
            try:
                self.client.put_object(
                    Bucket=self.bucket,
                    Key=key,
                    Body=body.encode('utf-8'),
                    ContentType='application/jsonlines'
                )
                logger.info(f"Uploaded {len(metrics)} metrics to s3://{self.bucket}/{key}")
                return
            except (ClientError, BotoCoreError) as e:
                if attempt < self.max_retries - 1:
                    logger.warning(f"S3 upload attempt {attempt + 1} failed: {e}, retrying...")
                else:
                    logger.error(f"Failed to upload metrics to S3 after {self.max_retries} attempts: {e}")
            except Exception as e:
                logger.error(f"Unexpected error uploading to S3: {e}")
                break

    def write(self, metrics: list[Metric]):
        """Write metrics to S3 with batching"""
        try:
            # Apply filters
            filtered_metrics = self._apply_filters(metrics)

            # Add to buffer
            self.metric_buffer.extend(filtered_metrics)

            # Upload when batch size reached
            while len(self.metric_buffer) >= self.batch_size:
                batch = self.metric_buffer[:self.batch_size]
                self.metric_buffer = self.metric_buffer[self.batch_size:]
                self._upload_batch(batch)

        except Exception as e:
            logger.error(f"Error in S3 write: {e}")

    def close(self):
        """Flush remaining metrics and cleanup"""
        if self.metric_buffer:
            logger.info(f"Flushing {len(self.metric_buffer)} remaining metrics to S3")
            self._upload_batch(self.metric_buffer)
            self.metric_buffer = []