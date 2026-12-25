# plugins/outputs/cloud_storage_output.py
import json
import csv
import io
import gzip
import logging
import os
import uuid
from datetime import datetime
from typing import Optional, List
from base import Metric, OutputPlugin, WriteError

logger = logging.getLogger(__name__)

# Optional cloud provider imports
try:
    import boto3
    S3_AVAILABLE = True
except ImportError:
    S3_AVAILABLE = False

try:
    from azure.storage.blob import BlobServiceClient
    AZURE_AVAILABLE = True
except ImportError:
    AZURE_AVAILABLE = False

try:
    from google.cloud import storage
    GCS_AVAILABLE = True
except ImportError:
    GCS_AVAILABLE = False


class CloudStorageOutput(OutputPlugin):
    """
    Cloud storage output plugin supporting AWS S3, Azure Blob Storage, and Google Cloud Storage.
    """

    def __init__(self, provider: str = "s3", bucket: str = "",
                 prefix: str = "metrics", format: str = "json",
                 batch_size: int = 1000, compress: bool = False,
                 region: str = "us-east-1",
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        """
        Initialize cloud storage output plugin.

        Args:
            provider: Cloud provider (s3, azure, gcs)
            bucket: Bucket/container name
            prefix: Prefix/path for stored files
            format: Output format (json or csv)
            batch_size: Number of metrics to batch before writing
            compress: Enable gzip compression
            region: AWS region (for S3)
            namespace: Filter metrics by namespace prefix
            namedrop: List of metric names to exclude
            fielddrop: List of field names to exclude
            fieldpass: List of field names to include (whitelist)
        """
        self.provider = provider.lower()
        self.bucket = bucket
        self.prefix = prefix
        self.format = format.lower()
        self.batch_size = batch_size
        self.compress = compress
        self.region = region
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass
        self.metric_buffer = []
        self.file_counter = 0
        # Part of every object name: the counter restarts at 0 with the agent, and
        # without this a restart would overwrite the objects already uploaded that day
        self._run_id = uuid.uuid4().hex[:8]

        # Validate inputs
        if self.format not in ["json", "csv"]:
            raise ValueError(f"Unsupported format: {self.format}. Use 'json' or 'csv'")

        if self.provider not in ["s3", "azure", "gcs"]:
            raise ValueError(f"Unsupported provider: {self.provider}")

        if not bucket:
            raise ValueError("Bucket name is required")

        # Initialize provider client
        try:
            self._init_client()
            self.connected = True
            logger.info(f"CloudStorage output initialized for {self.provider}://{self.bucket}")
        except Exception as e:
            logger.error(f"Failed to initialize cloud storage client: {e}")
            self.client = None
            self.connected = False

    def _init_client(self):
        """Initialize cloud provider client."""
        if self.provider == "s3":
            if not S3_AVAILABLE:
                raise ImportError("boto3 is required for S3 support")
            self.client = boto3.client("s3", region_name=self.region)
            # Validate bucket exists
            try:
                self.client.head_bucket(Bucket=self.bucket)
                logger.debug(f"S3 bucket {self.bucket} accessible")
            except Exception as e:
                logger.warning(f"Could not verify S3 bucket: {e}")

        elif self.provider == "azure":
            if not AZURE_AVAILABLE:
                raise ImportError("azure-storage-blob is required for Azure support")

            connection_string = os.getenv("AZURE_STORAGE_CONNECTION_STRING")
            if not connection_string:
                raise ValueError("AZURE_STORAGE_CONNECTION_STRING env var not set")

            self.client = BlobServiceClient.from_connection_string(connection_string)
            self.container_client = self.client.get_container_client(self.bucket)
            logger.debug(f"Azure container client initialized for {self.bucket}")

        elif self.provider == "gcs":
            if not GCS_AVAILABLE:
                raise ImportError("google-cloud-storage is required for GCS support")

            self.client = storage.Client()
            self.bucket_obj = self.client.bucket(self.bucket)
            logger.debug(f"GCS bucket client initialized for {self.bucket}")

    def _apply_filters(self, metrics: List[Metric]) -> List[Metric]:
        """Apply namespace, namedrop, fielddrop, fieldpass filters."""
        filtered = []
        for metric in metrics:
            # namespace filter
            if self.namespace and not metric.name.startswith(self.namespace):
                continue

            # namedrop filter (exclude these metric names)
            if self.namedrop and metric.name in self.namedrop:
                continue

            # fielddrop filter (remove these fields)
            # (on a copy: the same Metric object is handed to every output)
            fields = metric.fields
            if self.fielddrop:
                fields = {k: v for k, v in fields.items() if k not in self.fielddrop}

            # fieldpass filter (keep only these fields)
            if self.fieldpass:
                fields = {k: v for k, v in fields.items() if k in self.fieldpass}

            # Skip metrics with no fields after filtering
            if fields:
                filtered.append(metric if fields is metric.fields
                                else Metric(metric.name, metric.tags, fields, metric.timestamp))

        return filtered

    def _format_json(self, metrics: List[Metric]) -> bytes:
        """Format metrics as JSONL (one JSON object per line)."""
        lines = []
        for metric in metrics:
            obj = {
                "name": metric.name,
                "tags": metric.tags,
                "fields": metric.fields,
                "timestamp": metric.timestamp
            }
            lines.append(json.dumps(obj, default=str))

        data = "\n".join(lines).encode('utf-8')

        if self.compress:
            data = gzip.compress(data)

        return data

    def _format_csv(self, metrics: List[Metric]) -> bytes:
        """Format metrics as CSV."""
        output = io.StringIO()
        writer = csv.writer(output)

        # Write header
        writer.writerow(["timestamp", "metric_name", "tags", "field_name", "field_value"])

        # Write metrics
        for metric in metrics:
            tags_str = json.dumps(metric.tags) if metric.tags else ""
            for field_name, field_value in metric.fields.items():
                writer.writerow([
                    metric.timestamp,
                    metric.name,
                    tags_str,
                    field_name,
                    field_value
                ])

        data = output.getvalue().encode('utf-8')
        output.close()

        if self.compress:
            data = gzip.compress(data)

        return data

    def _write_batch_s3(self, metrics: List[Metric]) -> int:
        """Write batch to S3."""
        if not metrics:
            return 0

        try:
            # Format data
            if self.format == "json":
                data = self._format_json(metrics)
                content_type = "application/jsonlines"
                ext = "jsonl"
            else:
                data = self._format_csv(metrics)
                content_type = "text/csv"
                ext = "csv"

            if self.compress:
                ext += ".gz"

            # Generate S3 key
            date_str = datetime.utcnow().strftime("%Y-%m-%d")
            key = f"{self.prefix}/{date_str}/metrics-{self._run_id}-{self.file_counter}.{ext}"
            self.file_counter += 1

            # Upload to S3
            self.client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=data,
                ContentType=content_type
            )

            logger.debug(f"Wrote {len(metrics)} metrics to s3://{self.bucket}/{key}")
            return len(metrics)

        except Exception as e:
            raise WriteError(f"Failed to write to S3: {e}", metrics) from e

    def _write_batch_azure(self, metrics: List[Metric]) -> int:
        """Write batch to Azure Blob Storage."""
        if not metrics:
            return 0

        try:
            # Format data
            if self.format == "json":
                data = self._format_json(metrics)
                ext = "jsonl"
            else:
                data = self._format_csv(metrics)
                ext = "csv"

            if self.compress:
                ext += ".gz"

            # Generate blob name
            date_str = datetime.utcnow().strftime("%Y-%m-%d")
            blob_name = f"{self.prefix}/{date_str}/metrics-{self._run_id}-{self.file_counter}.{ext}"
            self.file_counter += 1

            # Upload to Azure
            blob_client = self.container_client.get_blob_client(blob_name)
            blob_client.upload_blob(data, overwrite=True)

            logger.debug(f"Wrote {len(metrics)} metrics to {self.bucket}/{blob_name}")
            return len(metrics)

        except Exception as e:
            raise WriteError(f"Failed to write to Azure Blob Storage: {e}", metrics) from e

    def _write_batch_gcs(self, metrics: List[Metric]) -> int:
        """Write batch to Google Cloud Storage."""
        if not metrics:
            return 0

        try:
            # Format data
            if self.format == "json":
                data = self._format_json(metrics)
                ext = "jsonl"
            else:
                data = self._format_csv(metrics)
                ext = "csv"

            if self.compress:
                ext += ".gz"

            # Generate GCS path
            date_str = datetime.utcnow().strftime("%Y-%m-%d")
            blob_path = f"{self.prefix}/{date_str}/metrics-{self._run_id}-{self.file_counter}.{ext}"
            self.file_counter += 1

            # Upload to GCS
            blob = self.bucket_obj.blob(blob_path)
            blob.upload_from_string(data)

            logger.debug(f"Wrote {len(metrics)} metrics to gs://{self.bucket}/{blob_path}")
            return len(metrics)

        except Exception as e:
            raise WriteError(f"Failed to write to GCS: {e}", metrics) from e

    def _write_batch(self, metrics: List[Metric]) -> int:
        """Dispatch batch write to appropriate cloud provider."""
        if self.provider == "s3":
            return self._write_batch_s3(metrics)
        elif self.provider == "azure":
            return self._write_batch_azure(metrics)
        elif self.provider == "gcs":
            return self._write_batch_gcs(metrics)
        return 0

    def write(self, metrics: List[Metric]) -> int:
        """
        Collect metrics and upload one object per batch_size metrics. Raises when an
        upload fails; that batch then leaves the buffer, the caller sends it again.

        Args:
            metrics: List of metrics to write

        Returns:
            Number of metrics uploaded by this call
        """
        if not metrics:
            return 0
        if not self.client:
            self._init_client()  # failed at startup: try again
            self.connected = True

        self.metric_buffer.extend(self._apply_filters(metrics))
        total_written = 0
        while len(self.metric_buffer) >= self.batch_size:
            batch = self.metric_buffer[:self.batch_size]
            self.metric_buffer = self.metric_buffer[self.batch_size:]
            total_written += self._write_batch(batch)
        return total_written

    def flush(self):
        """Send what is collected. If that fails it raises, and the metrics stay in metric_buffer"""
        if self.metric_buffer:
            self._write_batch(self.metric_buffer)
            self.metric_buffer = []

    def close(self):
        """Flush remaining metrics."""
        try:
            self.flush()
        except Exception as e:
            logger.error(f"{len(self.metric_buffer)} metrics lost: {e}")
