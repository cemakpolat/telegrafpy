"""
Counter/Rate Aggregator Plugin
Calculates rates, derivatives, and counter-based statistics
"""

from typing import List, Dict, Any, Optional, Set, Tuple
from filter import Filter
from base import AggregatorPlugin, Metric, TimeWindow, AggregationOp
import time
from collections import defaultdict


class CounterAggregator(AggregatorPlugin):
    """
    Aggregates counter metrics to calculate rates and derivatives

    Features:
    - Rate calculation (change per second)
    - Counter resets detection and handling
    - Rolling window calculations
    - Support for both monotonic and non-monotonic counters
    """

    def __init__(self,
                 period: int = 60,
                 drop_original: bool = True,
                 calculate_rate: bool = True,
                 calculate_delta: bool = True,
                 reset_threshold: float = 0.1,  # Percentage drop to detect reset
                 max_counter_value: Optional[float] = None,
                 namepass: List[str] = None,
                 namedrop: List[str] = None,
                 fieldpass: List[str] = None,
                 fielddrop: List[str] = None,
                 namespace: Optional[str] = None):
        """
        Initialize Counter aggregator

        Args:
            period: Aggregation period in seconds
            drop_original: Whether to drop original metrics
            calculate_rate: Calculate rate (change per second)
            calculate_delta: Calculate absolute change
            reset_threshold: Threshold for detecting counter resets (0-1)
            max_counter_value: Maximum counter value before rollover
            namepass: Only process metrics matching these name patterns
            namedrop: Skip metrics matching these name patterns
            fieldpass: Only process these fields
            fielddrop: Skip these fields
            namespace: Optional namespace filter
        """
        super().__init__(period, drop_original)

        self.calculate_rate = calculate_rate
        self.calculate_delta = calculate_delta
        self.reset_threshold = reset_threshold
        self.max_counter_value = max_counter_value

        # Filtering
        self.namepass = set(namepass) if namepass else None
        self.namedrop = set(namedrop) if namedrop else None
        self.fieldpass = set(fieldpass) if fieldpass else None
        self.fielddrop = set(fielddrop) if fielddrop else None
        self.namespace = namespace

        # Store previous values for rate calculation
        self.previous_values = {}
        self.reset_counts = defaultdict(int)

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
                numeric_value = float(field_value)
                # Only process non-negative values for counters
                if numeric_value >= 0:
                    numeric_fields[field_name] = numeric_value
            except (ValueError, TypeError):
                continue

        return numeric_fields

    def create_series_key(self, metric: Metric, field_name: str) -> str:
        """Create a unique key for a metric series"""
        tag_items = sorted(metric.tags.items())
        tag_string = ':'.join(f'{k}={v}' for k, v in tag_items)
        return f"{metric.name}:{field_name}:{tag_string}"

    def detect_counter_reset(self, current_value: float, previous_value: float,
                           time_delta: float) -> bool:
        """Detect if a counter has been reset"""

        # Counter decreased
        if current_value < previous_value:
            # Check if decrease is significant (potential reset vs. small fluctuation)
            decrease_ratio = (previous_value - current_value) / previous_value
            return decrease_ratio > self.reset_threshold

        return False

    def handle_counter_rollover(self, current_value: float, previous_value: float) -> float:
        """Handle counter rollover when max_counter_value is set"""
        if self.max_counter_value and previous_value > current_value:
            # Assume rollover occurred
            rollover_delta = (self.max_counter_value - previous_value) + current_value
            return rollover_delta

        return current_value - previous_value

    def calculate_rate_and_delta(self, current_value: float, previous_value: float,
                                current_time: int, previous_time: int,
                                series_key: str) -> Dict[str, float]:
        """Calculate rate and delta for counter values"""
        result = {}

        time_delta = current_time - previous_time
        if time_delta <= 0:
            return result

        # Check for counter reset
        if self.detect_counter_reset(current_value, previous_value, time_delta):
            self.reset_counts[series_key] += 1
            # After reset, we can't calculate meaningful rates
            if self.calculate_delta:
                result['delta'] = current_value  # Assume started from 0
            if self.calculate_rate and time_delta > 0:
                result['rate'] = current_value / time_delta
            return result

        # Normal case or rollover
        if self.max_counter_value and current_value < previous_value:
            # Handle rollover
            delta = self.handle_counter_rollover(current_value, previous_value)
        else:
            # Normal increment
            delta = current_value - previous_value

        # Calculate requested metrics
        if self.calculate_delta:
            result['delta'] = delta

        if self.calculate_rate and time_delta > 0:
            result['rate'] = delta / time_delta

        return result

    def process_field_values(self, field_name: str, values: List[Tuple[float, int, str]]) -> Dict[str, List[float]]:
        """Process field values to calculate rates and deltas"""

        # Group values by series key and sort by timestamp
        series_data = defaultdict(list)
        for value, timestamp, series_key in values:
            series_data[series_key].append((value, timestamp))

        results = defaultdict(list)

        for series_key, data_points in series_data.items():
            # Sort by timestamp
            data_points.sort(key=lambda x: x[1])

            # Start from the last point of the previous window, otherwise the
            # increase across each window boundary is never counted
            if series_key in self.previous_values:
                data_points.insert(0, self.previous_values[series_key])
            self.previous_values[series_key] = data_points[-1]

            # Calculate rates/deltas between consecutive points
            for i in range(1, len(data_points)):
                current_value, current_time = data_points[i]
                previous_value, previous_time = data_points[i-1]

                rate_delta = self.calculate_rate_and_delta(
                    current_value, previous_value,
                    current_time, previous_time,
                    series_key
                )

                # Collect results
                for stat_name, stat_value in rate_delta.items():
                    results[f"{field_name}_{stat_name}"].append(stat_value)

        return results

    def group_metrics(self, metrics: List[Metric]) -> Dict[str, Dict]:
        """Group metrics by name and tags, preparing for counter calculations"""
        groups = {}

        for metric in metrics:
            if not self.should_process_metric(metric):
                continue

            numeric_fields = self.get_numeric_fields(metric)
            if not numeric_fields:
                continue

            # Create group key (without field name, as we process fields separately)
            tag_items = sorted(metric.tags.items())
            group_key = f"{metric.name}:{':'.join(f'{k}={v}' for k, v in tag_items)}"

            if group_key not in groups:
                groups[group_key] = {
                    'name': metric.name,
                    'tags': metric.tags.copy(),
                    'fields': defaultdict(list)
                }

            # Collect field values with timestamps and series keys
            for field_name, field_value in numeric_fields.items():
                series_key = self.create_series_key(metric, field_name)
                groups[group_key]['fields'][field_name].append(
                    (field_value, metric.timestamp, series_key)
                )

        return groups

    def aggregate(self, metrics: List[Metric], window: TimeWindow) -> List[Metric]:
        """Aggregate counter metrics within the time window"""
        if not metrics:
            return []

        # Group metrics
        metric_groups = self.group_metrics(metrics)
        aggregated_metrics = []

        for group_key, group_data in metric_groups.items():
            aggregated_fields = {}

            # Process each field
            for field_name, field_data in group_data['fields'].items():
                field_results = self.process_field_values(field_name, field_data)

                # Calculate statistics for rate/delta values
                for stat_field, stat_values in field_results.items():
                    if stat_values:
                        # Basic statistics for the calculated rates/deltas
                        aggregated_fields[f"{stat_field}_sum"] = sum(stat_values)
                        aggregated_fields[f"{stat_field}_mean"] = sum(stat_values) / len(stat_values)
                        aggregated_fields[f"{stat_field}_count"] = len(stat_values)
                        aggregated_fields[f"{stat_field}_min"] = min(stat_values)
                        aggregated_fields[f"{stat_field}_max"] = max(stat_values)

            # Create aggregated metric if we have results
            if aggregated_fields:
                # Add reset information
                reset_info = {}
                for field_name, field_data in group_data['fields'].items():
                    series_key = field_data[0][2]
                    if series_key in self.reset_counts:
                        reset_info[f"{field_name}_resets"] = self.reset_counts[series_key]

                aggregated_fields.update(reset_info)

                # Add aggregation metadata
                aggregated_tags = group_data['tags'].copy()
                aggregated_tags['aggregation_type'] = 'counter'
                aggregated_tags['aggregation_period'] = str(self.period)

                aggregated_metric = Metric(
                    name=f"{group_data['name']}_counter",
                    tags=aggregated_tags,
                    fields=aggregated_fields,
                    timestamp=window.end_time
                )

                aggregated_metrics.append(aggregated_metric)

        return aggregated_metrics

    def process_metrics(self, metrics: List[Metric]) -> List[Metric]:
        """Process incoming metrics, buffering and aggregating when appropriate"""
        current_time = int(time.time())
        results = []

        # Buffer incoming metrics
        for metric in metrics:
            self.buffer_metric(metric)

        # Check if we should perform aggregation
        if self.should_aggregate(current_time):
            window = self.create_window(current_time)
            buffered_metrics = self.get_buffered_metrics(window)

            if buffered_metrics:
                aggregated = self.aggregate(buffered_metrics, window)
                results.extend(aggregated)

            # Clean up old buffers
            self.cleanup_old_buffers(current_time)

        # Return original metrics if not dropping them
        if not self.drop_original:
            results.extend(metrics)

        return results

    def get_counter_info(self) -> Dict[str, Any]:
        """Get information about counter aggregator configuration"""
        return {
            'period': self.period,
            'calculate_rate': self.calculate_rate,
            'calculate_delta': self.calculate_delta,
            'reset_threshold': self.reset_threshold,
            'max_counter_value': self.max_counter_value,
            'drop_original': self.drop_original,
            'total_series_tracked': len(self.previous_values),
            'total_resets_detected': sum(self.reset_counts.values()),
            'filters': {
                'namepass': list(self.namepass) if self.namepass else None,
                'namedrop': list(self.namedrop) if self.namedrop else None,
                'fieldpass': list(self.fieldpass) if self.fieldpass else None,
                'fielddrop': list(self.fielddrop) if self.fielddrop else None
            }
        }

    def reset_state(self):
        """Reset internal state (useful for testing or configuration changes)"""
        self.previous_values.clear()
        self.reset_counts.clear()
        self.metrics_buffer.clear()