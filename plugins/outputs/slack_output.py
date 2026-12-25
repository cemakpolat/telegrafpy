# plugins/outputs/slack_output.py
import requests
import logging
import time
from typing import Optional, List
from base import Metric, OutputPlugin

logger = logging.getLogger(__name__)


class SlackOutputPlugin(OutputPlugin):
    def __init__(self, webhook_url: str,
                 batch_size: int = 10,
                 rate_limit: float = 1.0,  # messages per second
                 max_retries: int = 3,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 channel: Optional[str] = None,
                 username: Optional[str] = None):
        if not webhook_url or not webhook_url.startswith('https://hooks.slack.com/'):
            raise ValueError("Invalid Slack webhook URL")

        self.webhook_url = webhook_url
        self.batch_size = batch_size
        self.rate_limit = rate_limit
        self.max_retries = max_retries
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass
        self.channel = channel
        self.username = username
        self.last_send_time = 0
        self.metric_buffer = []
        self.session = requests.Session()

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

    def _format_metrics_message(self, metrics: List[Metric]) -> dict:
        """Format multiple metrics into a single Slack message"""
        lines = [f"*{len(metrics)} Metric(s) Report*\n"]

        for metric in metrics[:20]:  # Limit to 20 metrics to avoid message size limits
            tags_str = ', '.join([f"{k}={v}" for k, v in (metric.tags.items() if hasattr(metric, 'tags') and metric.tags else {})])
            fields_str = ', '.join([f"{k}={v}" for k, v in metric.fields.items()])

            metric_line = f"• *{metric.name}*"
            if tags_str:
                metric_line += f" [{tags_str}]"
            metric_line += f": {fields_str}"

            lines.append(metric_line)

        if len(metrics) > 20:
            lines.append(f"\n_... and {len(metrics) - 20} more metrics_")

        message = {"text": "\n".join(lines)}
        if self.channel:
            message["channel"] = self.channel
        if self.username:
            message["username"] = self.username
        return message

    def _send_with_retry(self, message: dict) -> bool:
        """Send message to Slack with retry logic and rate limiting"""
        # Apply rate limiting
        current_time = time.time()
        time_since_last_send = current_time - self.last_send_time
        min_interval = 1.0 / self.rate_limit

        if time_since_last_send < min_interval:
            time.sleep(min_interval - time_since_last_send)

        # Retry logic with exponential backoff
        for attempt in range(self.max_retries):
            try:
                response = self.session.post(
                    self.webhook_url,
                    json=message,
                    timeout=10
                )

                self.last_send_time = time.time()

                if response.status_code == 200:
                    return True
                elif response.status_code == 429:  # Rate limited
                    retry_after = int(response.headers.get('Retry-After', 1))
                    logger.warning(f"Slack rate limit hit, waiting {retry_after} seconds")
                    time.sleep(retry_after)
                else:
                    logger.error(f"Slack API error: {response.status_code} - {response.text}")

                if attempt < self.max_retries - 1:
                    time.sleep(2 ** attempt)  # Exponential backoff

            except requests.exceptions.Timeout:
                logger.warning(f"Slack request timeout, attempt {attempt + 1}")
            except requests.exceptions.RequestException as e:
                logger.error(f"Slack request failed: {e}")
            except Exception as e:
                logger.error(f"Unexpected error sending to Slack: {e}")
                return False

        logger.error(f"Failed to send to Slack after {self.max_retries} attempts")
        return False

    def write(self, metrics: list[Metric]):
        """Write metrics to Slack with batching"""
        try:
            # Apply filters
            filtered_metrics = self._apply_filters(metrics)

            if not filtered_metrics:
                return

            # Add to buffer
            self.metric_buffer.extend(filtered_metrics)

            # Send when batch size reached
            while len(self.metric_buffer) >= self.batch_size:
                batch = self.metric_buffer[:self.batch_size]
                self.metric_buffer = self.metric_buffer[self.batch_size:]

                message = self._format_metrics_message(batch)
                self._send_with_retry(message)

        except Exception as e:
            logger.error(f"Error in Slack write: {e}")

    def close(self):
        """Flush remaining metrics and cleanup"""
        if self.metric_buffer:
            logger.info(f"Flushing {len(self.metric_buffer)} remaining metrics to Slack")
            message = self._format_metrics_message(self.metric_buffer)
            self._send_with_retry(message)
            self.metric_buffer = []

        if self.session:
            self.session.close()