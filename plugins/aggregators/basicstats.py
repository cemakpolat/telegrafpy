"""
BasicStats Aggregator Plugin
Calculates min, max, mean, median, standard deviation, and count for numeric metrics
"""

import statistics
from typing import List, Dict, Any, Optional, Set
from base import AggregatorPlugin, Metric, TimeWindow, AggregationOp
import time


class BasicStatsAggregator(AggregatorPlugin):
    """
    Aggregates metrics to calculate basic statistical measures:
    - min: minimum value
    - max: maximum value
    - mean: arithmetic mean
    - median: median value
    - stddev: standard deviation
    - count: number of values
    - sum: sum of all values
    """

    def __init__(self,
                 period: int = 60,
                 drop_original: bool = True,
                 stats: List[str] = None,
                 namepass: List[str] = None,
                 namedrop: List[str] = None,
                 fieldpass: List[str] = None,
                 fielddrop: List[str] = None,
                 namespace: Optional[str] = None):
        """
        Initialize BasicStats aggregator

        Args:
            period: Aggregation period in seconds
            drop_original: Whether to drop original metrics
            stats: List of statistics to calculate (default: all)
            namepass: Only process metrics matching these name patterns
            namedrop: Skip metrics matching these name patterns
            fieldpass: Only process these fields
            fielddrop: Skip these fields
            namespace: Optional namespace filter
        """
        super().__init__(period, drop_original)

        # Available statistics
        self.available_stats = [
            AggregationOp.MIN.value,
            AggregationOp.MAX.value,
            AggregationOp.MEAN.value,
            AggregationOp.MEDIAN.value,
            AggregationOp.STDDEV.value,
            AggregationOp.COUNT.value,
            AggregationOp.SUM.value
        ]

        # Configure which stats to calculate
        self.stats = stats if stats else self.available_stats
        self.namepass = set(namepass) if namepass else None
        self.namedrop = set(namedrop) if namedrop else None
        self.fieldpass = set(fieldpass) if fieldpass else None
        self.fielddrop = set(fielddrop) if fielddrop else None
        self.namespace = namespace

    def should_process_metric(self, metric: Metric) -> bool:
        """Check if metric should be processed based on filters"""

        # Check namepass filter
        if self.namepass and metric.name not in self.namepass:
            return False

        # Check namedrop filter
        if self.namedrop and metric.name in self.namedrop:
            return False

        return True

    def should_process_field(self, field_name: str) -> bool:
        """Check if field should be processed based on filters"""

        # Check fieldpass filter
        if self.fieldpass and field_name not in self.fieldpass:
            return False

        # Check fielddrop filter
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
                # Try to convert to float
                numeric_value = float(field_value)
                numeric_fields[field_name] = numeric_value
            except (ValueError, TypeError):
                # Skip non-numeric fields
                continue

        return numeric_fields

    def group_metrics(self, metrics: List[Metric]) -> Dict[str, List[Dict[str, float]]]:
        """Group metrics by name and tags, collecting numeric field values"""
        groups = {}

        for metric in metrics:
            if not self.should_process_metric(metric):
                continue

            numeric_fields = self.get_numeric_fields(metric)
            if not numeric_fields:
                continue

            # Create group key from metric name and tags
            tag_items = sorted(metric.tags.items())
            group_key = f"{metric.name}:{':'.join(f'{k}={v}' for k, v in tag_items)}"

            if group_key not in groups:
                groups[group_key] = {
                    'name': metric.name,
                    'tags': metric.tags.copy(),
                    'fields': {}
                }

            # Collect field values for aggregation
            for field_name, field_value in numeric_fields.items():
                if field_name not in groups[group_key]['fields']:
                    groups[group_key]['fields'][field_name] = []
                groups[group_key]['fields'][field_name].append(field_value)

        return groups

    def calculate_stats(self, values: List[float]) -> Dict[str, float]:
        """Calculate statistical measures for a list of values"""
        if not values:
            return {}

        result = {}

        try:
            # Basic stats
            if AggregationOp.COUNT.value in self.stats:
                result[AggregationOp.COUNT.value] = len(values)

            if AggregationOp.SUM.value in self.stats:
                result[AggregationOp.SUM.value] = sum(values)

            if AggregationOp.MIN.value in self.stats:
                result[AggregationOp.MIN.value] = min(values)

            if AggregationOp.MAX.value in self.stats:
                result[AggregationOp.MAX.value] = max(values)

            # Mean (requires at least 1 value)
            if AggregationOp.MEAN.value in self.stats and len(values) >= 1:
                result[AggregationOp.MEAN.value] = statistics.mean(values)

            # Median (requires at least 1 value)
            if AggregationOp.MEDIAN.value in self.stats and len(values) >= 1:
                result[AggregationOp.MEDIAN.value] = statistics.median(values)

            # Standard deviation (requires at least 2 values)
            if AggregationOp.STDDEV.value in self.stats and len(values) >= 2:
                result[AggregationOp.STDDEV.value] = statistics.stdev(values)

        except statistics.StatisticsError as e:
            # Handle edge cases in statistics calculations
            pass

        return result

    def aggregate(self, metrics: List[Metric], window: TimeWindow) -> List[Metric]:
        """Aggregate metrics within the time window"""
        if not metrics:
            return []

        # Group metrics by name and tags
        metric_groups = self.group_metrics(metrics)
        aggregated_metrics = []

        for group_key, group_data in metric_groups.items():
            # Calculate stats for each field in the group
            aggregated_fields = {}

            for field_name, field_values in group_data['fields'].items():
                stats_result = self.calculate_stats(field_values)

                # Add stats with field prefix
                for stat_name, stat_value in stats_result.items():
                    aggregated_field_name = f"{field_name}_{stat_name}"
                    aggregated_fields[aggregated_field_name] = stat_value

            # Create aggregated metric if we have results
            if aggregated_fields:
                # Add aggregation metadata to tags
                aggregated_tags = group_data['tags'].copy()
                aggregated_tags['aggregation_type'] = 'basicstats'
                aggregated_tags['aggregation_period'] = str(self.period)

                aggregated_metric = Metric(
                    name=f"{group_data['name']}_basicstats",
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

    def get_stats_info(self) -> Dict[str, Any]:
        """Get information about configured statistics"""
        return {
            'enabled_stats': self.stats,
            'available_stats': self.available_stats,
            'period': self.period,
            'drop_original': self.drop_original,
            'filters': {
                'namepass': list(self.namepass) if self.namepass else None,
                'namedrop': list(self.namedrop) if self.namedrop else None,
                'fieldpass': list(self.fieldpass) if self.fieldpass else None,
                'fielddrop': list(self.fielddrop) if self.fielddrop else None
            }
        }