# plugins/outputs/victoriametrics_output.py
import requests
import logging
from typing import Optional, List
from datetime import datetime
import time

from base import Metric, OutputPlugin, REJECTED_STATUS, WriteError, write_in_batches
from plugins.http_tools import http_auth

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
                 fieldpass: Optional[List[str]] = None,
                 username: Optional[str] = None,
                 password: Optional[str] = None,
                 bearer_token: Optional[str] = None,
                 tls_ca_cert: Optional[str] = None,
                 tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None,
                 tls_insecure: bool = False,
                 oauth2: Optional[dict] = None):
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
            username, password: Basic authentication
            bearer_token: Token authentication, instead of username and password
            oauth2: Table with the settings of OAuth2 in plugins/http_tools.py
            tls_ca_cert, tls_cert, tls_key, tls_insecure: For https URLs, see plugins/tls.py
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

        self.auth_headers = {"Authorization": f"Bearer {bearer_token}"} if bearer_token else {}
        self.request_options = {
            "auth": (username, password or "") if username and not bearer_token else None,
            "verify": False if tls_insecure else tls_ca_cert or True,
            "cert": (tls_cert, tls_key) if tls_cert and tls_key else tls_cert}

        if oauth2:
            self.request_options["auth"] = http_auth(
                oauth2=oauth2, verify=self.request_options["verify"], cert=self.request_options["cert"])

        # Verify connectivity
        try:
            response = requests.get(
                f"{self.url}/api/v1/status/tsdb",
                headers=self.auth_headers,
                timeout=timeout_secs,
                **self.request_options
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
            # Label values are quoted: escape backslash, quote and newline
            def escape(value):
                return str(value).replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')
            tag_pairs = [f'{k}="{escape(v)}"' for k, v in sorted(metric.tags.items())]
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
            Number of values written. Raises if the batch should be sent again
            (server error, wrong credentials, timeout, connection error)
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
            headers = {"Content-Type": "text/plain", **self.auth_headers}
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
                timeout=self.timeout_secs,
                **self.request_options
            )

            if response.status_code in [200, 204]:
                logger.debug(f"Wrote {metric_count} metrics to VictoriaMetrics")
                self.connected = True
                return metric_count
            error = f"VictoriaMetrics returned {response.status_code}: {response.text[:200]}"
            if response.status_code in REJECTED_STATUS:
                logger.error(f"{error}; {len(metrics)} metrics skipped")
                return 0
            raise WriteError(error)

        except (WriteError, requests.RequestException):
            self.connected = False
            raise
        except Exception as e:
            logger.error(f"Error writing batch to VictoriaMetrics: {e}")
            return 0

    def write(self, metrics: List[Metric]) -> int:
        """
        Write metrics to VictoriaMetrics, in requests of at most batch_size metrics.
        Raises WriteError when some were not delivered.

        Args:
            metrics: List of metrics to write

        Returns:
            Number of values written
        """
        return write_in_batches(self._apply_filters(metrics), self.batch_size, self._write_batch,
                                self.max_retries, factor=self.backoff_factor)

    def close(self):
        """Nothing is held back, so there is nothing to flush."""
