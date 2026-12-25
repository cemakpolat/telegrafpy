# plugins/outputs/victoriametrics_output.py
import requests
import logging
from typing import Optional, List
from datetime import datetime
import time

from base import Metric, OutputPlugin

logger = logging.getLogger(__name__)

try:
    import snappy
    SNAPPY_AVAILABLE = True
except ImportError:
    SNAPPY_AVAILABLE = False


class VictoriaMetricsOutput(OutputPlugin):
    """VictoriaMetrics output plugin for time-series metrics using Prometheus remote_write protocol."""

    def __init__(self, url: str = "http://localhost:8428",
                 timeout_secs: int = 10,
                 batch_size: int = 1000,
                 max_retries: int = 3,
                 backoff_factor: float = 2.0,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        """
        Initialize VictoriaMetrics output plugin.

        Args:
            url: VictoriaMetrics base URL (e.g., http://localhost:8428)
            timeout_secs: Request timeout in seconds
            batch_size: Number of metrics to batch before writing
            max_retries: Maximum retry attempts for failed writes
            backoff_factor: Backoff multiplier for retries on 5xx errors
            namespace: Filter metrics by namespace prefix
            namedrop: List of metric names to exclude
            fielddrop: List of field names to exclude
            fieldpass: List of field names to include (whitelist)
        """
        self.url = url.rstrip('/')
        self.timeout_secs = timeout_secs
        self.batch_size = batch_size
        self.max_retries = max_retries
        self.backoff_factor = backoff_factor
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass
        self.metric_buffer = []

        # Verify connectivity
        try:
            response = requests.get(
                f"{self.url}/api/v1/status/tsdb",
                timeout=timeout_secs
            )
            if response.status_code == 200:
                logger.info(f"VictoriaMetrics output initialized: {self.url}")
                self.connected = True
            else:
                logger.warning(f"VictoriaMetrics returned status {response.status_code}")
                self.connected = False
        except Exception as e:
            logger.error(f"Failed to connect to VictoriaMetrics at {self.url}: {e}")
            self.connected = False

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
            if self.fielddrop:
                metric.fields = {k: v for k, v in metric.fields.items() if k not in self.fielddrop}

            # fieldpass filter (keep only these fields)
            if self.fieldpass:
                metric.fields = {k: v for k, v in metric.fields.items() if k in self.fieldpass}

            # Skip metrics with no fields after filtering
            if metric.fields:
                filtered.append(metric)

        return filtered

    def _format_prometheus_line(self, metric: Metric, field_name: str, field_value: float) -> str:
        """
        Format metric in Prometheus text format.

        Format: metric_name{tag1=val1,tag2=val2} value timestamp

        Args:
            metric: Metric object
            field_name: Field name
            field_value: Field value

        Returns:
            Prometheus formatted line
        """
        # Construct metric name with field
        metric_full_name = f"{metric.name}_{field_name}"

        # Format tags
        if metric.tags:
            tag_pairs = [f'{k}="{v}"' for k, v in sorted(metric.tags.items())]
            tags_str = "{" + ",".join(tag_pairs) + "}"
        else:
            tags_str = ""

        # Convert timestamp to milliseconds (VictoriaMetrics expects milliseconds)
        timestamp_ms = int(metric.timestamp * 1000)

        return f"{metric_full_name}{tags_str} {field_value} {timestamp_ms}"

    def _write_batch(self, metrics: List[Metric]) -> int:
        """
        Write a batch of metrics to VictoriaMetrics using remote_write.

        Args:
            metrics: List of metrics to write

        Returns:
            Number of metrics successfully written
        """
        if not metrics:
            return 0

        try:
            # Format metrics in Prometheus text format
            lines = []
            metric_count = 0

            for metric in metrics:
                for field_name, field_value in metric.fields.items():
                    # Skip non-numeric values
                    if not isinstance(field_value, (int, float, bool)):
                        continue

                    try:
                        numeric_value = float(field_value)
                    except (ValueError, TypeError):
                        logger.debug(f"Skipping non-numeric {field_name}={field_value}")
                        continue

                    line = self._format_prometheus_line(metric, field_name, numeric_value)
                    lines.append(line)
                    metric_count += 1

            if not lines:
                return 0

            # Use Prometheus text format endpoint
            body = "\n".join(lines)

            # Add snappy compression if available
            headers = {"Content-Type": "text/plain"}
            data = body.encode('utf-8')

            if SNAPPY_AVAILABLE:
                try:
                    data = snappy.compress(data)
                    headers["Content-Encoding"] = "snappy"
                except Exception as e:
                    logger.debug(f"Snappy compression failed, sending uncompressed: {e}")

            # Post to VictoriaMetrics
            response = requests.post(
                f"{self.url}/api/v1/import/prometheus",
                data=data,
                headers=headers,
                timeout=self.timeout_secs
            )

            if response.status_code in [200, 204]:
                logger.debug(f"Wrote {metric_count} metrics to VictoriaMetrics")
                return metric_count
            elif response.status_code >= 500:
                # Server error, should retry
                logger.warning(f"VictoriaMetrics server error {response.status_code}: {response.text}")
                return 0
            else:
                logger.error(f"VictoriaMetrics returned {response.status_code}: {response.text}")
                return 0

        except requests.Timeout:
            logger.error(f"VictoriaMetrics request timeout after {self.timeout_secs}s")
            return 0
        except requests.ConnectionError as e:
            logger.error(f"VictoriaMetrics connection error: {e}")
            self.connected = False
            return 0
        except Exception as e:
            logger.error(f"Error writing batch to VictoriaMetrics: {e}")
            return 0

    def write(self, metrics: List[Metric]) -> int:
        """
        Write metrics to VictoriaMetrics with batching and retry logic.

        Args:
            metrics: List of metrics to write

        Returns:
            Number of metrics written
        """
        if not self.connected:
            logger.warning("VictoriaMetrics not connected, skipping metrics")
            return 0

        if not metrics:
            return 0

        try:
            # Apply filters
            filtered_metrics = self._apply_filters(metrics)

            if not filtered_metrics:
                return 0

            # Add to buffer
            self.metric_buffer.extend(filtered_metrics)

            total_written = 0

            # Write batches with exponential backoff retry logic
            while len(self.metric_buffer) >= self.batch_size:
                batch = self.metric_buffer[:self.batch_size]
                self.metric_buffer = self.metric_buffer[self.batch_size:]

                wait_time = 1.0
                for attempt in range(self.max_retries):
                    try:
                        written = self._write_batch(batch)
                        if written > 0:
                            total_written += written
                        break
                    except Exception as e:
                        if attempt < self.max_retries - 1:
                            logger.warning(f"Write attempt {attempt + 1} failed: {e}, retrying in {wait_time}s...")
                            time.sleep(wait_time)
                            wait_time *= self.backoff_factor
                        else:
                            logger.error(f"Failed to write batch after {self.max_retries} attempts")
                            # Put failed metrics back in buffer for next attempt
                            self.metric_buffer = batch + self.metric_buffer
                            self.connected = False
                            break

            return total_written

        except Exception as e:
            logger.error(f"Error in VictoriaMetrics write: {e}")
            self.connected = False
            return 0

    def close(self):
        """Flush remaining metrics."""
        try:
            if self.metric_buffer:
                logger.info(f"Flushing {len(self.metric_buffer)} remaining metrics to VictoriaMetrics")
                self._write_batch(self.metric_buffer)
                self.metric_buffer = []
        except Exception as e:
            logger.error(f"Error closing VictoriaMetrics plugin: {e}")
