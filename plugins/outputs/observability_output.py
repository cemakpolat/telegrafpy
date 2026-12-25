# plugins/outputs/observability_output.py
import requests
import json
import logging
import time
from typing import Optional, List
from datetime import datetime

from base import Metric, OutputPlugin

logger = logging.getLogger(__name__)


class ObservabilityOutput(OutputPlugin):
    """
    Observability platforms output plugin supporting Datadog, Splunk, and New Relic.
    """

    def __init__(self, platform: str = "datadog", api_key: str = "",
                 api_host: str = None, host_tag: str = "host",
                 batch_size: int = 500, timeout_secs: int = 10,
                 max_retries: int = 3,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        """
        Initialize observability output plugin.

        Args:
            platform: Observability platform (datadog, splunk, newrelic)
            api_key: API key/token for authentication
            api_host: Custom API host (optional, uses default per platform)
            host_tag: Tag name to use as hostname
            batch_size: Number of metrics to batch before writing
            timeout_secs: Request timeout in seconds
            max_retries: Maximum retry attempts for transient errors
            namespace: Filter metrics by namespace prefix
            namedrop: List of metric names to exclude
            fielddrop: List of field names to exclude
            fieldpass: List of field names to include (whitelist)
        """
        self.platform = platform.lower()
        self.api_key = api_key
        self.host_tag = host_tag
        self.batch_size = batch_size
        self.timeout_secs = timeout_secs
        self.max_retries = max_retries
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass
        self.metric_buffer = []

        # Validate platform
        if self.platform not in ["datadog", "splunk", "newrelic"]:
            raise ValueError(f"Unsupported platform: {self.platform}")

        if not api_key:
            raise ValueError("API key is required")

        # Set default API hosts
        if self.platform == "datadog":
            self.api_host = api_host or "https://api.datadoghq.com"
        elif self.platform == "splunk":
            self.api_host = api_host or "https://localhost:8088"
        elif self.platform == "newrelic":
            self.api_host = api_host or "https://metric-api.newrelic.com"

        # Test connectivity
        try:
            self._test_connection()
            self.connected = True
            logger.info(f"Observability output initialized for {self.platform}")
        except Exception as e:
            logger.error(f"Failed to connect to {self.platform}: {e}")
            self.connected = False

    def _test_connection(self):
        """Test connection to observability platform."""
        try:
            if self.platform == "datadog":
                # Test Datadog connection
                response = requests.get(
                    f"{self.api_host}/api/v1/validate",
                    headers={"DD-API-KEY": self.api_key},
                    timeout=self.timeout_secs
                )
                if response.status_code != 200:
                    raise Exception(f"Datadog validation returned {response.status_code}")

            elif self.platform == "splunk":
                # Test Splunk HEC connection
                response = requests.get(
                    f"{self.api_host}/services/collector/health",
                    headers={"Authorization": f"Splunk {self.api_key}"},
                    verify=False,  # Splunk often uses self-signed certs
                    timeout=self.timeout_secs
                )
                if response.status_code != 200:
                    raise Exception(f"Splunk HEC returned {response.status_code}")

            # (New Relic's Metric API has no validation endpoint: the first write tells)

        except requests.Timeout:
            raise Exception(f"Connection to {self.platform} timed out")
        except requests.ConnectionError as e:
            raise Exception(f"Connection to {self.platform} failed: {e}")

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

    def _write_datadog(self, metrics: List[Metric]) -> int:
        """Write metrics to Datadog."""
        if not metrics:
            return 0

        try:
            # Format for Datadog series API
            series = []
            for metric in metrics:
                # Get hostname from tags or use default
                hostname = metric.tags.get(self.host_tag, "unknown")

                for field_name, field_value in metric.fields.items():
                    # Skip non-numeric values
                    if not isinstance(field_value, (int, float, bool)):
                        continue

                    try:
                        numeric_value = float(field_value)
                    except (ValueError, TypeError):
                        continue

                    # Convert tags to list format Datadog expects
                    tags = [f"{k}:{v}" for k, v in metric.tags.items()]

                    series.append({
                        "metric": f"telegraf.{metric.name}_{field_name}",
                        "points": [[metric.timestamp, numeric_value]],
                        "type": "gauge",
                        "host": hostname,
                        "tags": tags
                    })

            if not series:
                return 0

            # Post to Datadog
            response = requests.post(
                f"{self.api_host}/api/v1/series",
                json={"series": series},
                headers={"DD-API-KEY": self.api_key},
                timeout=self.timeout_secs
            )

            if response.status_code in [200, 202]:
                logger.debug(f"Wrote {len(series)} metrics to Datadog")
                return len(series)
            else:
                logger.error(f"Datadog returned {response.status_code}: {response.text}")
                return None if response.status_code >= 500 else 0

        except requests.RequestException as e:
            logger.error(f"Error writing to Datadog: {e}")
            return None
        except Exception as e:
            logger.error(f"Error writing to Datadog: {e}")
            return 0

    def _write_splunk(self, metrics: List[Metric]) -> int:
        """Write metrics to Splunk HEC (HTTP Event Collector)."""
        if not metrics:
            return 0

        try:
            events = []
            metric_count = 0

            for metric in metrics:
                # Get hostname from tags or use default
                hostname = metric.tags.get(self.host_tag, "unknown")

                for field_name, field_value in metric.fields.items():
                    # Skip non-numeric values
                    if not isinstance(field_value, (int, float, bool)):
                        continue

                    try:
                        numeric_value = float(field_value)
                    except (ValueError, TypeError):
                        continue

                    event = {
                        "time": metric.timestamp,
                        "host": hostname,
                        "source": "telegrafpy",
                        "sourcetype": "_json",
                        "event": {
                            "metric_name": f"{metric.name}_{field_name}",
                            "value": numeric_value,
                            "tags": metric.tags
                        }
                    }
                    events.append(event)
                    metric_count += 1

            if not events:
                return 0

            # Post to Splunk HEC
            response = requests.post(
                f"{self.api_host}/services/collector",
                data="\n".join(json.dumps(event) for event in events),
                headers={"Authorization": f"Splunk {self.api_key}"},
                verify=False,  # Splunk often uses self-signed certs
                timeout=self.timeout_secs
            )

            if response.status_code in [200, 201]:
                logger.debug(f"Wrote {metric_count} metrics to Splunk")
                return metric_count
            else:
                logger.error(f"Splunk returned {response.status_code}: {response.text}")
                return None if response.status_code >= 500 else 0

        except requests.RequestException as e:
            logger.error(f"Error writing to Splunk: {e}")
            return None
        except Exception as e:
            logger.error(f"Error writing to Splunk: {e}")
            return 0

    def _write_newrelic(self, metrics: List[Metric]) -> int:
        """Write metrics to New Relic."""
        if not metrics:
            return 0

        try:
            # Format for New Relic metrics API
            # Using the Metric API format
            metrics_data = {
                "metrics": []
            }

            for metric in metrics:
                # Get hostname from tags
                hostname = metric.tags.get(self.host_tag, "telegrafpy")

                for field_name, field_value in metric.fields.items():
                    # Skip non-numeric values
                    if not isinstance(field_value, (int, float, bool)):
                        continue

                    try:
                        numeric_value = float(field_value)
                    except (ValueError, TypeError):
                        continue

                    # Create tags for New Relic
                    attributes = dict(metric.tags)
                    attributes["host"] = hostname

                    metrics_data["metrics"].append({
                        "name": f"telegraf.{metric.name}_{field_name}",
                        "type": "gauge",
                        "value": numeric_value,
                        "timestamp": int(metric.timestamp * 1000),  # New Relic expects milliseconds
                        "attributes": attributes
                    })

            if not metrics_data["metrics"]:
                return 0

            # Post to New Relic
            response = requests.post(
                f"{self.api_host}/metric/v1",
                json=[metrics_data],
                headers={"Api-Key": self.api_key},
                timeout=self.timeout_secs
            )

            if response.status_code in [200, 202, 204]:
                logger.debug(f"Wrote {len(metrics_data['metrics'])} metrics to New Relic")
                return len(metrics_data["metrics"])
            else:
                logger.error(f"New Relic returned {response.status_code}: {response.text}")
                return None if response.status_code >= 500 else 0

        except requests.RequestException as e:
            logger.error(f"Error writing to New Relic: {e}")
            return None
        except Exception as e:
            logger.error(f"Error writing to New Relic: {e}")
            return 0

    def _write_batch(self, metrics: List[Metric]) -> Optional[int]:
        """Dispatch batch write to appropriate platform (None = failed, send again)."""
        if self.platform == "datadog":
            return self._write_datadog(metrics)
        elif self.platform == "splunk":
            return self._write_splunk(metrics)
        elif self.platform == "newrelic":
            return self._write_newrelic(metrics)
        return 0

    def _flush_buffer(self) -> int:
        """Send everything that is buffered, batch_size metrics per request."""
        total_written = 0

        while self.metric_buffer:
            batch = self.metric_buffer[:self.batch_size]

            written = None
            wait_time = 1.0
            for attempt in range(max(1, self.max_retries)):
                written = self._write_batch(batch)
                if written is not None:
                    break
                if attempt < self.max_retries - 1:
                    logger.warning(f"Write attempt {attempt + 1} failed, retrying in {wait_time}s...")
                    time.sleep(wait_time)
                    wait_time *= 2

            if written is None:
                # Still failing: keep the metrics for the next write().
                # ponytail: at most 10 batches are held during an outage (oldest
                # dropped first); a disk-backed queue is the upgrade.
                logger.error(f"Failed to write batch after {self.max_retries} attempts, will retry on next write")
                del self.metric_buffer[:-self.batch_size * 10]
                break

            del self.metric_buffer[:len(batch)]
            total_written += written

        return total_written

    def write(self, metrics: List[Metric]) -> int:
        """
        Write metrics to observability. Everything is sent right away, in requests of
        at most batch_size metrics; a batch that fails stays buffered for the next call.

        Args:
            metrics: List of metrics to write

        Returns:
            Number of metrics written
        """
        if not metrics:
            return 0

        try:
            # Apply filters
            filtered_metrics = self._apply_filters(metrics)

            if not filtered_metrics:
                return 0

            self.metric_buffer.extend(filtered_metrics)
            return self._flush_buffer()

        except Exception as e:
            logger.error(f"Error in observability write: {e}")
            return 0

    def close(self):
        """Flush remaining metrics."""
        try:
            if self.metric_buffer:
                logger.info(f"Flushing {len(self.metric_buffer)} remaining metrics to {self.platform}")
                self._write_batch(self.metric_buffer)
                self.metric_buffer = []
        except Exception as e:
            logger.error(f"Error closing observability plugin: {e}")
