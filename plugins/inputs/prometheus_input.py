# plugins/inputs/prometheus_input.py
import requests
import logging
import re
from typing import Optional, List
from base import Metric, InputPlugin

logger = logging.getLogger(__name__)


class PrometheusInputPlugin(InputPlugin):
    def __init__(self, url: str,
                 timeout: int = 10,
                 bearer_token: Optional[str] = None,
                 username: Optional[str] = None,
                 password: Optional[str] = None,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.url = url
        self.timeout = timeout
        self.bearer_token = bearer_token
        self.username = username
        self.password = password
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        # Validate URL
        if not url:
            raise ValueError("URL is required for PrometheusInputPlugin")

        logger.info(f"PrometheusInputPlugin initialized for URL: {url}")

    def _parse_prometheus_text(self, text: str) -> List[Metric]:
        """Parse Prometheus text format"""
        metrics = []
        lines = text.strip().split('\n')

        current_metric_name = None
        current_metric_help = None
        current_metric_type = 'untyped'

        for line in lines:
            line = line.strip()

            # Skip empty lines and comments that aren't TYPE or HELP
            if not line or (line.startswith('#') and not line.startswith('# TYPE') and not line.startswith('# HELP')):
                continue

            # Parse TYPE directive
            if line.startswith('# TYPE'):
                match = re.match(r'# TYPE\s+(\S+)\s+(\S+)', line)
                if match:
                    current_metric_name = match.group(1)
                    current_metric_type = match.group(2)
                continue

            # Parse HELP directive
            if line.startswith('# HELP'):
                match = re.match(r'# HELP\s+(\S+)\s+(.*)', line)
                if match:
                    current_metric_name = match.group(1)
                    current_metric_help = match.group(2)
                continue

            # Parse metric line
            try:
                # Match: metric_name{label="value",label2="value2"} value timestamp
                # or: metric_name value timestamp
                # or: metric_name value

                # Try with labels
                match = re.match(r'([a-zA-Z_:][a-zA-Z0-9_:]*)\{([^}]*)\}\s+([\d.eE+-]+)(?:\s+(\d+))?', line)
                if match:
                    metric_name = match.group(1)
                    labels_str = match.group(2)
                    value = float(match.group(3))
                    timestamp = match.group(4)

                    # Parse labels
                    tags = {}
                    if labels_str:
                        # Match label="value" pairs
                        label_matches = re.findall(r'([a-zA-Z_][a-zA-Z0-9_]*)="([^"]*)"', labels_str)
                        for label_name, label_value in label_matches:
                            tags[label_name] = label_value

                    metrics.append(Metric(
                        name=metric_name,
                        tags=tags,
                        fields={"value": value}
                    ))
                    continue

                # Try without labels
                match = re.match(r'([a-zA-Z_:][a-zA-Z0-9_:]*)\s+([\d.eE+-]+)(?:\s+(\d+))?', line)
                if match:
                    metric_name = match.group(1)
                    value = float(match.group(2))
                    timestamp = match.group(3)

                    metrics.append(Metric(
                        name=metric_name,
                        tags={},
                        fields={"value": value}
                    ))

            except Exception as e:
                logger.debug(f"Error parsing line '{line}': {e}")
                continue

        return metrics

    def _parse_prometheus_json(self, data: dict) -> List[Metric]:
        """Parse Prometheus JSON query API response"""
        metrics = []

        try:
            # Handle query API response format
            if 'data' in data and 'result' in data['data']:
                for result in data['data']['result']:
                    metric_name = result.get('metric', {}).get('__name__', 'prometheus_query')
                    tags = {k: v for k, v in result.get('metric', {}).items() if k != '__name__'}

                    # Extract value
                    value_data = result.get('value', [])
                    if len(value_data) >= 2:
                        value = float(value_data[1])
                        metrics.append(Metric(
                            name=metric_name,
                            tags=tags,
                            fields={"value": value}
                        ))

        except Exception as e:
            logger.error(f"Error parsing Prometheus JSON: {e}")

        return metrics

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

    def gather(self) -> list[Metric]:
        metrics = []

        try:
            # Prepare request headers
            headers = {}
            if self.bearer_token:
                headers['Authorization'] = f'Bearer {self.bearer_token}'

            # Prepare authentication
            auth = None
            if self.username and self.password:
                auth = (self.username, self.password)

            # Make request
            response = requests.get(
                self.url,
                headers=headers,
                auth=auth,
                timeout=self.timeout
            )
            response.raise_for_status()

            # Determine content type and parse accordingly
            content_type = response.headers.get('Content-Type', '')

            if 'application/json' in content_type:
                # Parse as JSON (query API)
                data = response.json()
                metrics = self._parse_prometheus_json(data)
                logger.debug(f"Parsed {len(metrics)} metrics from Prometheus JSON")

            else:
                # Parse as text format (scrape endpoint)
                text = response.text
                metrics = self._parse_prometheus_text(text)
                logger.debug(f"Parsed {len(metrics)} metrics from Prometheus text format")

        except requests.exceptions.Timeout:
            logger.error(f"Timeout fetching Prometheus metrics from {self.url}")
        except requests.exceptions.ConnectionError as e:
            logger.error(f"Connection error fetching Prometheus metrics: {e}")
        except requests.exceptions.HTTPError as e:
            logger.error(f"HTTP error fetching Prometheus metrics: {e}")
        except Exception as e:
            logger.error(f"Unexpected error in Prometheus gather: {e}")

        # Apply filters
        return self._apply_filters(metrics)