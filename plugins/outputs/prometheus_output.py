# plugins/outputs/prometheus_output.py
from prometheus_client import start_http_server, Gauge, Counter, Summary, Histogram, CollectorRegistry
import logging
import re
from typing import Optional, List, Dict
from base import Metric, OutputPlugin

logger = logging.getLogger(__name__)


class PrometheusOutputPlugin(OutputPlugin):
    def __init__(self, port: int = 8000,
                 listen_address: str = '',
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.port = port
        self.listen_address = listen_address
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        # Use custom registry to avoid conflicts
        self.registry = CollectorRegistry()
        self.metrics: Dict[str, Dict] = {}  # {metric_name: {field_name: prometheus_metric}}

        try:
            start_http_server(self.port, addr=self.listen_address, registry=self.registry)
            logger.info(f"Prometheus HTTP server started on {self.listen_address}:{self.port}")
        except Exception as e:
            logger.error(f"Failed to start Prometheus HTTP server: {e}")
            raise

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
                    metric_type = 'gauge'
                    if 'count' in metric.name.lower() or 'total' in metric.name.lower():
                        metric_type = 'counter'
                    elif 'histogram' in metric.name.lower():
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

                        except Exception as e:
                            logger.error(f"Failed to set Prometheus metric value for {metric.name}.{field_name}: {e}")

                except Exception as e:
                    logger.error(f"Error processing metric {metric.name}: {e}")

        except Exception as e:
            logger.error(f"Error in Prometheus write: {e}")

    def close(self):
        """Cleanup Prometheus resources"""
        logger.info("Prometheus output plugin closed (HTTP server will continue running)")