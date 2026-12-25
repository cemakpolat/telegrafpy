# plugins/outputs/prometheus_output.py
from prometheus_client import start_http_server, Gauge, Counter, Summary, Histogram, CollectorRegistry
import logging
import re
import time
from typing import Optional, List, Dict
from base import Metric, OutputPlugin

logger = logging.getLogger(__name__)


class PrometheusOutputPlugin(OutputPlugin):
    def __init__(self, port: int = 8000,
                 listen_address: str = '0.0.0.0',
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 path: Optional[str] = None,
                 expiration_interval=None,
                 tls_cert: Optional[str] = None, tls_key: Optional[str] = None):
        """tls_cert, tls_key: serve HTTPS with this certificate"""
        self.path = path
        self.expiration_interval = self._parse_seconds(expiration_interval)
        self._last_seen: Dict[tuple, float] = {}  # (metric_name, field_name, label values) -> monotonic time
        self.port = port
        self.listen_address = listen_address or '0.0.0.0'  # Linux cannot resolve ''
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        # Use custom registry to avoid conflicts
        self.registry = CollectorRegistry()
        self.metrics: Dict[str, Dict] = {}  # {metric_name: {field_name: prometheus_metric}}

        try:
            self.httpd, _ = start_http_server(self.port, addr=self.listen_address, registry=self.registry,
                                              certfile=tls_cert, keyfile=tls_key)
            if self.path:
                self.httpd.set_app(self._only_path(self.httpd.get_app(), self.path))
            logger.info(f"Prometheus HTTP server started on {self.listen_address}:{self.port}")
        except Exception as e:
            logger.error(f"Failed to start Prometheus HTTP server: {e}")
            raise

    @staticmethod
    def _parse_seconds(value) -> float:
        """Seconds as a number, or a string like "60s", "5m", "1h". None/0 disables."""
        if not value:
            return 0.0
        if isinstance(value, (int, float)):
            return float(value)
        m = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*(ms|s|m|h|d)?\s*', str(value))
        if not m:
            raise ValueError(f"prometheus expiration_interval: cannot parse {value!r}")
        return float(m.group(1)) * {'ms': 0.001, 's': 1, 'm': 60, 'h': 3600, 'd': 86400}[m.group(2) or 's']

    @staticmethod
    def _only_path(app, path: str):
        """Serve metrics on `path` only; prometheus_client alone answers on every path."""
        def wrapper(environ, start_response):
            if environ.get('PATH_INFO', '/').rstrip('/') != path.rstrip('/'):
                start_response('404 Not Found', [('Content-Type', 'text/plain')])
                return [b'Not Found\n']
            return app(environ, start_response)
        return wrapper

    def _expire(self):
        """Drop series not updated within expiration_interval."""
        # ponytail: runs on write(), so stale series linger while the agent writes nothing at all;
        # move to a scrape-time collector (with a lock) if that matters.
        cutoff = time.monotonic() - self.expiration_interval
        for key in [k for k, seen in self._last_seen.items() if seen < cutoff]:
            metric_name, field_name, label_values = key
            del self._last_seen[key]
            prom_metric = self.metrics.get(metric_name, {}).get(field_name)
            if prom_metric is None:
                continue
            try:
                if label_values:
                    prom_metric.remove(*label_values)
                else:  # unlabelled metric has a single series: drop the metric itself
                    self.registry.unregister(prom_metric)
                    del self.metrics[metric_name][field_name]
            except Exception as e:
                logger.debug(f"Could not expire {metric_name}.{field_name}: {e}")

    def _sanitize_name(self, name: str) -> str:
        """Sanitize metric name for Prometheus (alphanumeric and underscores only)"""
        # Replace invalid characters with underscores
        sanitized = re.sub(r'[^a-zA-Z0-9_:]', '_', name)
        # Ensure it doesn't start with a digit
        if sanitized and sanitized[0].isdigit():
            sanitized = f"metric_{sanitized}"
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
            if self.fielddrop:
                metric.fields = {k: v for k, v in metric.fields.items() if k not in self.fielddrop}

            # fieldpass filter (keep only these fields)
            if self.fieldpass:
                metric.fields = {k: v for k, v in metric.fields.items() if k in self.fieldpass}

            # Skip metrics with no fields after filtering
            if metric.fields:
                filtered.append(metric)

        return filtered

    def _get_or_create_metric(self, metric_name: str, field_name: str, tag_keys: List[str], metric_type: str = 'gauge'):
        """Get or create a Prometheus metric"""
        full_name = f"{metric_name}_{field_name}"
        full_name = self._sanitize_name(full_name)

        # Initialize metric dict if needed
        if metric_name not in self.metrics:
            self.metrics[metric_name] = {}

        # Create metric if it doesn't exist
        if field_name not in self.metrics[metric_name]:
            try:
                # Default to Gauge for most metrics
                if metric_type == 'counter':
                    prom_metric = Counter(
                        full_name,
                        f'Metric {metric_name} field {field_name}',
                        tag_keys,
                        registry=self.registry
                    )
                elif metric_type == 'summary':
                    prom_metric = Summary(
                        full_name,
                        f'Metric {metric_name} field {field_name}',
                        tag_keys,
                        registry=self.registry
                    )
                elif metric_type == 'histogram':
                    prom_metric = Histogram(
                        full_name,
                        f'Metric {metric_name} field {field_name}',
                        tag_keys,
                        registry=self.registry
                    )
                else:  # Default to gauge
                    prom_metric = Gauge(
                        full_name,
                        f'Metric {metric_name} field {field_name}',
                        tag_keys,
                        registry=self.registry
                    )

                self.metrics[metric_name][field_name] = prom_metric
                logger.debug(f"Created Prometheus {metric_type} metric: {full_name}")

            except Exception as e:
                logger.error(f"Failed to create Prometheus metric {full_name}: {e}")
                return None

        return self.metrics[metric_name][field_name]

    def write(self, metrics: list[Metric]):
        """Write metrics to Prometheus"""
        try:
            if self.expiration_interval:
                self._expire()

            # Apply filters
            filtered_metrics = self._apply_filters(metrics)

            if not filtered_metrics:
                return

            for metric in filtered_metrics:
                try:
                    # Get tags
                    tags = metric.tags if hasattr(metric, 'tags') and metric.tags else {}
                    tag_keys = sorted(tags.keys()) if tags else []

                    # Determine metric type (check if metric name suggests a type)
                    # Names containing "count"/"total" are exported as gauges: we receive
                    # absolute values, and a prometheus Counter can only inc(), never set().
                    metric_type = 'gauge'
                    if 'histogram' in metric.name.lower():
                        metric_type = 'histogram'
                    elif 'summary' in metric.name.lower():
                        metric_type = 'summary'

                    # Process each field as a separate Prometheus metric
                    for field_name, field_value in metric.fields.items():
                        # Skip non-numeric values
                        if not isinstance(field_value, (int, float)):
                            logger.debug(f"Skipping non-numeric field {field_name}={field_value}")
                            continue

                        # Get or create the Prometheus metric
                        prom_metric = self._get_or_create_metric(
                            metric.name,
                            field_name,
                            tag_keys,
                            metric_type
                        )

                        if prom_metric is None:
                            continue

                        # Set the metric value
                        try:
                            if tags:
                                if metric_type == 'counter':
                                    # For counters, we need to inc() by the difference
                                    # Since we don't track previous values, we'll treat it as gauge
                                    logger.warning(f"Counter metric {metric.name} treated as gauge due to lack of previous value tracking")
                                    prom_metric = self._get_or_create_metric(metric.name, field_name, tag_keys, 'gauge')
                                    prom_metric.labels(**tags).set(field_value)
                                elif metric_type in ['summary', 'histogram']:
                                    prom_metric.labels(**tags).observe(field_value)
                                else:  # gauge
                                    prom_metric.labels(**tags).set(field_value)
                            else:
                                if metric_type == 'counter':
                                    logger.warning(f"Counter metric {metric.name} treated as gauge due to lack of previous value tracking")
                                    prom_metric = self._get_or_create_metric(metric.name, field_name, tag_keys, 'gauge')
                                    prom_metric.set(field_value)
                                elif metric_type in ['summary', 'histogram']:
                                    prom_metric.observe(field_value)
                                else:  # gauge
                                    prom_metric.set(field_value)

                            if self.expiration_interval:
                                self._last_seen[(metric.name, field_name,
                                                 tuple(str(tags[k]) for k in tag_keys))] = time.monotonic()

                        except Exception as e:
                            logger.error(f"Failed to set Prometheus metric value for {metric.name}.{field_name}: {e}")

                except Exception as e:
                    logger.error(f"Error processing metric {metric.name}: {e}")

        except Exception as e:
            logger.error(f"Error in Prometheus write: {e}")

    def close(self):
        """Cleanup Prometheus resources"""
        self.httpd.shutdown()
        self.httpd.server_close()
        logger.info("Prometheus output plugin closed")