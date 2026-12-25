# plugins/outputs/graphite_output.py
import re
import socket
import logging
import time
from typing import Optional, List
from base import Metric, OutputPlugin

logger = logging.getLogger(__name__)


class GraphiteOutputPlugin(OutputPlugin):
    def __init__(self, host: str, port: int,
                 prefix: str = "",
                 timeout: int = 5,
                 max_retries: int = 3,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.host = host
        self.port = port
        self.prefix = prefix
        self.timeout = timeout
        self.max_retries = max_retries
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass
        self.sock = None
        try:
            self._connect()
        except Exception:
            # Already logged. Graphite being down at startup must not disable the
            # output for good: write() reconnects.
            pass

    def _connect(self):
        """Establish connection to Graphite server"""
        try:
            if self.sock:
                try:
                    self.sock.close()
                except:
                    pass

            self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock.settimeout(self.timeout)
            self.sock.connect((self.host, self.port))
            logger.info(f"Connected to Graphite at {self.host}:{self.port}")
        except Exception as e:
            logger.error(f"Failed to connect to Graphite at {self.host}:{self.port}: {e}")
            self.sock = None
            raise

    def _sanitize_metric_name(self, name: str) -> str:
        """Sanitize metric name for Graphite (replace spaces and special chars with underscores)"""
        # Replace spaces and invalid characters with underscores
        sanitized = name.replace(' ', '_').replace('/', '.').replace('\\', '_')
        # Remove any other problematic characters
        sanitized = ''.join(c if c.isalnum() or c in '.-_' else '_' for c in sanitized)
        return sanitized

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

    def _send_with_retry(self, message: str):
        """Send message with retry logic"""
        for attempt in range(self.max_retries):
            try:
                if not self.sock:
                    self._connect()

                self.sock.sendall(message.encode("utf-8"))
                return True
            except (socket.error, socket.timeout, BrokenPipeError) as e:
                logger.warning(f"Send attempt {attempt + 1} failed: {e}")
                self.sock = None
                if attempt < self.max_retries - 1:
                    time.sleep(0.5 * (attempt + 1))  # Exponential backoff
                    try:
                        self._connect()
                    except:
                        continue
                else:
                    logger.error(f"Failed to send to Graphite after {self.max_retries} attempts")
                    return False
            except Exception as e:
                logger.error(f"Unexpected error sending to Graphite: {e}")
                return False
        return False

    def write(self, metrics: list[Metric]):
        """Write metrics to Graphite"""
        try:
            # Apply filters
            filtered_metrics = self._apply_filters(metrics)

            if not filtered_metrics:
                return

            # Build all messages
            messages = []
            for metric in filtered_metrics:
                metric_name = self._sanitize_metric_name(metric.name)
                if self.prefix:
                    metric_name = f"{self.prefix}.{metric_name}"

                # Get timestamp (use current time if not provided)
                timestamp = int(time.time())
                if hasattr(metric, 'timestamp') and metric.timestamp:
                    if isinstance(metric.timestamp, (int, float)):
                        timestamp = int(metric.timestamp)
                    else:
                        # Assume datetime object
                        timestamp = int(metric.timestamp.timestamp())

                # Send each field as a separate metric
                for field_name, field_value in metric.fields.items():
                    # Skip non-numeric values
                    if not isinstance(field_value, (int, float)):
                        continue
                    if isinstance(field_value, bool):
                        field_value = int(field_value)  # "True" is not a Graphite value

                    field_name_sanitized = self._sanitize_metric_name(field_name)
                    full_metric_name = f"{metric_name}.{field_name_sanitized}"

                    # Add tags to metric name if present
                    if hasattr(metric, 'tags') and metric.tags:
                        # whitespace or ';' inside a tag would break the line protocol
                        tag_str = ';'.join(
                            re.sub(r'[\s;]+', '_', f"{k}={v}") for k, v in metric.tags.items())
                        full_metric_name = f"{full_metric_name};{tag_str}"

                    message = f"{full_metric_name} {field_value} {timestamp}\n"
                    messages.append(message)

            # Send all messages in one batch
            if messages:
                batch_message = ''.join(messages)
                self._send_with_retry(batch_message)

        except Exception as e:
            logger.error(f"Error in Graphite write: {e}")

    def close(self):
        """Close connection to Graphite server"""
        if self.sock:
            try:
                self.sock.close()
                logger.info("Closed connection to Graphite")
            except Exception as e:
                logger.error(f"Error closing Graphite connection: {e}")
            finally:
                self.sock = None