"""
Percentile Aggregator Plugin
Computes percentiles (p50, p95, p99) for numeric metrics using reservoir sampling
"""

import statistics
import time
from typing import List, Dict, Any, Optional
from filter import Filter
from base import AggregatorPlugin, Metric, TimeWindow


class ReservoirSampler:
    """Efficient percentile calculation using reservoir sampling (Algorithm R)"""

    def __init__(self, max_size: int = 1000):
        self.max_size = max_size
        self.samples = []
        self.count = 0

    def add(self, value: float) -> None:
        """Add a value to the reservoir"""
        self.count += 1

        if len(self.samples) < self.max_size:
            self.samples.append(value)
        else:
            # Randomly replace elements with probability max_size/count
            import random
            idx = random.randint(0, self.count - 1)
            if idx < self.max_size:
                self.samples[idx] = value

    def get_percentile(self, percentile: float) -> Optional[float]:
        """Get percentile value (0-100)"""
        if not self.samples:
            return None

        sorted_samples = sorted(self.samples)
        index = int((percentile / 100.0) * (len(sorted_samples) - 1))
        return sorted_samples[index]


class PercentileAggregator(AggregatorPlugin):
    """
    Aggregates metrics to calculate percentiles (p50, p95, p99, etc.)
    Uses reservoir sampling for memory efficiency.

    Produces new metrics: metric_name.p50, metric_name.p95, metric_name.p99
    """

    def __init__(self,
                 period: int = 60,
                 drop_original: bool = True,
                 percentiles: List[int] = None,
                 window_size_secs: int = 60,
                 max_reservoir_size: int = 1000,
                 namepass: List[str] = None,
                 namedrop: List[str] = None,
                 fieldpass: List[str] = None,
                 fielddrop: List[str] = None):
        """
        Initialize Percentile aggregator

        Args:
            period: Aggregation period in seconds
            drop_original: Whether to drop original metrics
            percentiles: List of percentiles to calculate (default: [50, 95, 99])
            window_size_secs: Size of sliding window in seconds
            max_reservoir_size: Maximum samples per metric field
            namepass: Only process metrics matching these name patterns
            namedrop: Skip metrics matching these name patterns
            fieldpass: Only process these fields
            fielddrop: Skip these fields
        """
        super().__init__(period, drop_original)

        self.percentiles = percentiles if percentiles else [50, 95, 99]
        self.window_size_secs = window_size_secs
        self.max_reservoir_size = max_reservoir_size

        # Filters
        self.namepass = set(namepass) if namepass else None
        self.namedrop = set(namedrop) if namedrop else None
        self.fieldpass = set(fieldpass) if fieldpass else None
        self.fielddrop = set(fielddrop) if fielddrop else None

        # Per-metric-field sliding window of values with timestamps
        self.metric_windows: Dict[str, List[tuple]] = {}

    def should_process_metric(self, metric: Metric) -> bool:
        """Check if metric should be processed based on filters"""
        # Glob patterns, same as the agent's own namepass/namedrop handling
        return Filter(self.namepass, self.namedrop).filter_metric(metric)

    def should_process_field(self, field_name: str) -> bool:
        """Check if field should be processed based on filters"""
        if self.fieldpass and field_name not in self.fieldpass:
            return False
        if self.fielddrop and field_name in self.fielddrop:
            return False
        return True

    def get_numeric_fields(self, metric: Metric) -> Dict[str, float]:
        """Extract numeric fields from a metric"""
        numeric_fields = {}
        for field_name, field_value in metric.fields.items():
            if not self.should_process_field(field_name):
                continue
            try:
                numeric_fields[field_name] = float(field_value)
            except (ValueError, TypeError):
                continue
        return numeric_fields

    def add_to_window(self, metric_key: str, value: float, timestamp: int) -> None:
        """Add value to sliding window"""
        if metric_key not in self.metric_windows:
            self.metric_windows[metric_key] = []

        self.metric_windows[metric_key].append((timestamp, value))

    def get_window_values(self, metric_key: str, current_time: int) -> List[float]:
        """Get values within the current window, removing expired entries"""
        if metric_key not in self.metric_windows:
            return []

        # The window ends at the newest sample, not at the wall clock: a flush runs up to
        # a period (plus batching delay) later, and must not expire what it should report.
        newest = max((ts for ts, _ in self.metric_windows[metric_key]), default=current_time)
        cutoff_time = min(current_time, newest) - self.window_size_secs

        # Filter to values within window
        valid_values = []
        remaining = []

        for timestamp, value in self.metric_windows[metric_key]:
            if timestamp >= cutoff_time:
                valid_values.append(value)
                remaining.append((timestamp, value))

        # Update the window with only valid entries
        self.metric_windows[metric_key] = remaining

        return valid_values

    def aggregate(self, metrics: List[Metric], window: TimeWindow) -> List[Metric]:
        """Aggregate metrics to compute percentiles"""
        if not metrics:
            return []

        current_time = int(time.time())
        aggregated_metrics = []

        # Group metrics by name and tags
        groups: Dict[str, Dict[str, Any]] = {}

        for metric in metrics:
            if not self.should_process_metric(metric):
                continue

            numeric_fields = self.get_numeric_fields(metric)
            if not numeric_fields:
                continue

            # Create group key
            tag_items = sorted(metric.tags.items())
            group_key = f"{metric.name}:{':'.join(f'{k}={v}' for k, v in tag_items)}"

            if group_key not in groups:
                groups[group_key] = {
                    'name': metric.name,
                    'tags': metric.tags.copy(),
                    'fields': {}
                }

            # Add field values
            for field_name, field_value in numeric_fields.items():
                metric_field_key = f"{group_key}#{field_name}"
                self.add_to_window(metric_field_key, field_value, metric.timestamp)

                if field_name not in groups[group_key]['fields']:
                    groups[group_key]['fields'][field_name] = []
                groups[group_key]['fields'][field_name].append(field_value)

        # Calculate percentiles for each group and field
        for group_key, group_data in groups.items():
            aggregated_fields = {}

            for field_name in group_data['fields']:
                metric_field_key = f"{group_key}#{field_name}"
                window_values = self.get_window_values(metric_field_key, current_time)

                if not window_values:
                    continue

                # Calculate requested percentiles
                for p in self.percentiles:
                    try:
                        # Use numpy-like percentile calculation
                        sorted_vals = sorted(window_values)
                        idx = int((p / 100.0) * (len(sorted_vals) - 1))
                        percentile_value = sorted_vals[idx]
                        aggregated_fields[f"{field_name}_p{p}"] = percentile_value
                    except (IndexError, ValueError):
                        continue

            # Create aggregated metric
            if aggregated_fields:
                aggregated_tags = group_data['tags'].copy()
                aggregated_tags['agg_method'] = 'percentile'
                aggregated_tags['percentiles'] = str(self.percentiles)

                aggregated_metric = Metric(
                    name=f"{group_data['name']}_percentiles",
                    tags=aggregated_tags,
                    fields=aggregated_fields,
                    timestamp=current_time
                )
                aggregated_metrics.append(aggregated_metric)

        return aggregated_metrics

    def process_metrics(self, metrics: List[Metric]) -> List[Metric]:
        """Process incoming metrics"""
        current_time = int(time.time())
        results = []

        # Buffer metrics
        for metric in metrics:
            self.buffer_metric(metric)

        # Perform aggregation if needed
        if self.should_aggregate(current_time):
            window = self.create_window(current_time)
            buffered_metrics = self.get_buffered_metrics(window)

            if buffered_metrics:
                aggregated = self.aggregate(buffered_metrics, window)
                results.extend(aggregated)

            self.cleanup_old_buffers(current_time)

        # Return original metrics if not dropping
        if not self.drop_original:
            results.extend(metrics)

        return results
