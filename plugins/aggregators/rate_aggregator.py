"""
Rate Aggregator Plugin
Computes rate of change (delta and rate per second) for numeric metrics
"""

import time
from typing import List, Dict, Any, Optional
from filter import Filter
from base import AggregatorPlugin, Metric, TimeWindow


class RateAggregator(AggregatorPlugin):
    """
    Aggregates metrics to calculate rate of change.

    Methods:
    - delta: Current value - Previous value
    - rate_per_sec: (Current value - Previous value) / (time_delta_secs)

    A counter that falls was restarted at 0 (value < previous → the change is the new value)

    Produces new metrics:
    - rate_{metric_name} or delta_{metric_name}
    """

    def __init__(self,
                 period: int = 60,
                 drop_original: bool = True,
                 method: str = "rate_per_sec",
                 exclude_fields: List[str] = None,
                 namepass: List[str] = None,
                 namedrop: List[str] = None,
                 fieldpass: List[str] = None,
                 fielddrop: List[str] = None,
                 allow_negative: bool = False):
        """
        Initialize Rate aggregator

        Args:
            period: Aggregation period in seconds
            drop_original: Whether to drop original metrics
            method: "delta" or "rate_per_sec"
            exclude_fields: Fields to exclude from rate calculation
            namepass: Only process metrics matching these name patterns
            namedrop: Skip metrics matching these name patterns
            fieldpass: Only process these fields
            fielddrop: Skip these fields
            allow_negative: For values that may fall, such as a temperature; by default
                a falling value is a counter that was restarted at 0
        """
        super().__init__(period, drop_original)

        if method not in ["delta", "rate_per_sec"]:
            raise ValueError(f"Invalid method: {method}. Must be 'delta' or 'rate_per_sec'")

        self.method = method
        self.allow_negative = allow_negative
        self.exclude_fields = set(exclude_fields) if exclude_fields else set()

        # Filters
        self.namepass = set(namepass) if namepass else None
        self.namedrop = set(namedrop) if namedrop else None
        self.fieldpass = set(fieldpass) if fieldpass else None
        self.fielddrop = set(fielddrop) if fielddrop else None

        # Store previous values and timestamps per metric field: {metric_key: (value, timestamp)}
        self.previous_values: Dict[str, tuple] = {}

    def should_process_metric(self, metric: Metric) -> bool:
        """Check if metric should be processed based on filters"""
        # Glob patterns, same as the agent's own namepass/namedrop handling
        return Filter(self.namepass, self.namedrop).filter_metric(metric)

    def should_process_field(self, field_name: str) -> bool:
        """Check if field should be processed based on filters"""
        if field_name in self.exclude_fields:
            return False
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

    def calculate_rate(self, current_value: float, previous_value: float,
                       time_delta_secs: float) -> float:
        """Calculate rate of change"""
        delta = current_value - previous_value
        if not self.allow_negative and 0 <= current_value < previous_value:
            delta = current_value

        if self.method == "delta":
            return delta
        elif self.method == "rate_per_sec":
            if time_delta_secs <= 0:
                return 0.0
            return delta / time_delta_secs
        else:
            return 0.0

    def aggregate(self, metrics: List[Metric], window: TimeWindow) -> List[Metric]:
        """Aggregate metrics to compute rates"""
        if not metrics:
            return []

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
                    'timestamp': metric.timestamp,
                    'fields': numeric_fields
                }
            else:
                # Use latest timestamp and values
                if metric.timestamp > groups[group_key]['timestamp']:
                    groups[group_key]['timestamp'] = metric.timestamp
                    groups[group_key]['fields'] = numeric_fields

        # Calculate rates
        for group_key, group_data in groups.items():
            aggregated_fields = {}

            for field_name, current_value in group_data['fields'].items():
                metric_field_key = f"{group_key}#{field_name}"

                # Check if we have a previous value
                if metric_field_key in self.previous_values:
                    prev_value, prev_time = self.previous_values[metric_field_key]
                    time_delta = group_data['timestamp'] - prev_time

                    if time_delta > 0:
                        rate = self.calculate_rate(current_value, prev_value, time_delta)

                        # Create field name based on method
                        if self.method == "delta":
                            field_key = f"delta_{field_name}"
                        else:
                            field_key = f"rate_{field_name}"

                        aggregated_fields[field_key] = rate

                # Store current value for next iteration
                self.previous_values[metric_field_key] = (current_value, group_data['timestamp'])

            # Create aggregated metric only if we have rate data
            if aggregated_fields:
                aggregated_tags = group_data['tags'].copy()
                aggregated_tags['agg_method'] = 'rate'
                aggregated_tags['rate_method'] = self.method

                metric_name = f"{group_data['name']}_rate" if self.method == "rate_per_sec" else f"{group_data['name']}_delta"

                aggregated_metric = Metric(
                    name=metric_name,
                    tags=aggregated_tags,
                    fields=aggregated_fields,
                    timestamp=group_data['timestamp']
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

    def cleanup_old_state(self, current_time: int, max_age: int = 300) -> None:
        """Remove old previous values to prevent memory leaks"""
        cutoff_time = current_time - max_age
        old_keys = [k for k, (_, ts) in self.previous_values.items() if ts < cutoff_time]
        for key in old_keys:
            del self.previous_values[key]
