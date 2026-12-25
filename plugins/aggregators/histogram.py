"""
Histogram Aggregator Plugin
Creates histogram distributions from numeric metrics
"""

import math
from typing import List, Dict, Any, Optional, Set, Tuple
from base import AggregatorPlugin, Metric, TimeWindow, AggregationOp
import time
from collections import defaultdict


class HistogramAggregator(AggregatorPlugin):
    """
    Aggregates metrics to create histogram distributions

    Features:
    - Configurable bucket boundaries
    - Automatic bucket generation (linear, exponential, percentile-based)
    - Per-field histogram generation
    - Cumulative and regular histogram modes
    """

    def __init__(self,
                 period: int = 60,
                 drop_original: bool = True,
                 buckets: List[float] = None,
                 bucket_count: int = 10,
                 bucket_type: str = "linear",  # linear, exponential, percentile
                 min_value: Optional[float] = None,
                 max_value: Optional[float] = None,
                 cumulative: bool = True,
                 namepass: List[str] = None,
                 namedrop: List[str] = None,
                 fieldpass: List[str] = None,
                 fielddrop: List[str] = None,
                 namespace: Optional[str] = None):
        """
        Initialize Histogram aggregator

        Args:
            period: Aggregation period in seconds
            drop_original: Whether to drop original metrics
            buckets: Custom bucket boundaries (overrides auto-generation)
            bucket_count: Number of buckets for auto-generation
            bucket_type: Type of bucket generation (linear, exponential, percentile)
            min_value: Minimum value for bucket generation
            max_value: Maximum value for bucket generation
            cumulative: Whether to create cumulative histograms
            namepass: Only process metrics matching these name patterns
            namedrop: Skip metrics matching these name patterns
            fieldpass: Only process these fields
            fielddrop: Skip these fields
            namespace: Optional namespace filter
        """
        super().__init__(period, drop_original)

        self.buckets = buckets
        self.bucket_count = bucket_count
        self.bucket_type = bucket_type.lower()
        self.min_value = min_value
        self.max_value = max_value
        self.cumulative = cumulative

        # Filtering
        self.namepass = set(namepass) if namepass else None
        self.namedrop = set(namedrop) if namedrop else None
        self.fieldpass = set(fieldpass) if fieldpass else None
        self.fielddrop = set(fielddrop) if fielddrop else None
        self.namespace = namespace

        # Cache for generated buckets per field
        self.bucket_cache = {}

    def should_process_metric(self, metric: Metric) -> bool:
        """Check if metric should be processed based on filters"""
        if self.namepass and metric.name not in self.namepass:
            return False
        if self.namedrop and metric.name in self.namedrop:
            return False
        return True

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
                numeric_fields[field_name] = numeric_value
            except (ValueError, TypeError):
                continue

        return numeric_fields

    def generate_linear_buckets(self, min_val: float, max_val: float, count: int) -> List[float]:
        """Generate linearly spaced bucket boundaries"""
        if count <= 1:
            return [max_val]

        step = (max_val - min_val) / count
        buckets = []
        for i in range(count):
            buckets.append(min_val + (i + 1) * step)

        return buckets

    def generate_exponential_buckets(self, min_val: float, max_val: float, count: int) -> List[float]:
        """Generate exponentially spaced bucket boundaries"""
        if count <= 1:
            return [max_val]

        if min_val <= 0:
            min_val = 0.1  # Avoid log(0)

        log_min = math.log(min_val)
        log_max = math.log(max_val)
        step = (log_max - log_min) / count

        buckets = []
        for i in range(count):
            buckets.append(math.exp(log_min + (i + 1) * step))

        return buckets

    def generate_percentile_buckets(self, values: List[float], count: int) -> List[float]:
        """Generate bucket boundaries based on data percentiles"""
        if not values or count <= 1:
            return [max(values)] if values else [1.0]

        sorted_values = sorted(values)
        buckets = []

        for i in range(count):
            percentile = ((i + 1) * 100.0) / count
            idx = int((percentile / 100.0) * (len(sorted_values) - 1))
            buckets.append(sorted_values[idx])

        return buckets

    def get_buckets_for_field(self, field_name: str, values: List[float]) -> List[float]:
        """Get bucket boundaries for a specific field"""
        cache_key = f"{field_name}_{self.bucket_type}_{self.bucket_count}"

        # Return cached buckets if available
        if cache_key in self.bucket_cache:
            return self.bucket_cache[cache_key]

        # Use custom buckets if provided
        if self.buckets:
            buckets = sorted(self.buckets)
        else:
            # Auto-generate buckets
            if not values:
                buckets = [1.0]  # Default single bucket
            else:
                min_val = self.min_value if self.min_value is not None else min(values)
                max_val = self.max_value if self.max_value is not None else max(values)

                if min_val >= max_val:
                    max_val = min_val + 1.0

                if self.bucket_type == "exponential":
                    buckets = self.generate_exponential_buckets(min_val, max_val, self.bucket_count)
                elif self.bucket_type == "percentile":
                    buckets = self.generate_percentile_buckets(values, self.bucket_count)
                else:  # linear
                    buckets = self.generate_linear_buckets(min_val, max_val, self.bucket_count)

        # Cache the buckets
        self.bucket_cache[cache_key] = buckets
        return buckets

    def create_histogram(self, values: List[float], buckets: List[float]) -> Dict[str, int]:
        """Create histogram from values and bucket boundaries"""
        if not values or not buckets:
            return {}

        # Initialize bucket counts
        bucket_counts = {f"le_{bucket}": 0 for bucket in buckets}
        bucket_counts["count"] = len(values)
        bucket_counts["sum"] = sum(values)

        # Count values in each bucket
        for value in values:
            for bucket in buckets:
                if value <= bucket:
                    bucket_counts[f"le_{bucket}"] += 1
                    if not self.cumulative:
                        break  # Non-cumulative: only count in first matching bucket

        # For cumulative histograms, ensure counts are monotonically increasing
        if self.cumulative and len(buckets) > 1:
            sorted_buckets = sorted(buckets)
            cumulative_count = 0
            for bucket in sorted_buckets:
                bucket_key = f"le_{bucket}"
                cumulative_count += bucket_counts[bucket_key]
                bucket_counts[bucket_key] = cumulative_count

        return bucket_counts

    def group_metrics(self, metrics: List[Metric]) -> Dict[str, Dict]:
        """Group metrics by name and tags, collecting numeric field values"""
        groups = {}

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
                    'fields': defaultdict(list)
                }

            # Collect field values
            for field_name, field_value in numeric_fields.items():
                groups[group_key]['fields'][field_name].append(field_value)

        return groups

    def aggregate(self, metrics: List[Metric], window: TimeWindow) -> List[Metric]:
        """Aggregate metrics within the time window to create histograms"""
        if not metrics:
            return []

        # Group metrics by name and tags
        metric_groups = self.group_metrics(metrics)
        aggregated_metrics = []

        for group_key, group_data in metric_groups.items():
            for field_name, field_values in group_data['fields'].items():
                if not field_values:
                    continue

                # Get buckets for this field
                buckets = self.get_buckets_for_field(field_name, field_values)

                # Create histogram
                histogram = self.create_histogram(field_values, buckets)

                if histogram:
                    # Create histogram metric
                    histogram_tags = group_data['tags'].copy()
                    histogram_tags['aggregation_type'] = 'histogram'
                    histogram_tags['aggregation_period'] = str(self.period)
                    histogram_tags['field'] = field_name
                    histogram_tags['bucket_type'] = self.bucket_type
                    histogram_tags['cumulative'] = str(self.cumulative)

                    # Add bucket configuration to fields
                    histogram_fields = histogram.copy()
                    histogram_fields['bucket_count'] = len(buckets)
                    histogram_fields['min_value'] = min(field_values)
                    histogram_fields['max_value'] = max(field_values)

                    histogram_metric = Metric(
                        name=f"{group_data['name']}_{field_name}_histogram",
                        tags=histogram_tags,
                        fields=histogram_fields,
                        timestamp=window.end_time
                    )

                    aggregated_metrics.append(histogram_metric)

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

    def get_histogram_info(self) -> Dict[str, Any]:
        """Get information about histogram configuration"""
        return {
            'period': self.period,
            'bucket_count': self.bucket_count,
            'bucket_type': self.bucket_type,
            'cumulative': self.cumulative,
            'custom_buckets': self.buckets,
            'min_value': self.min_value,
            'max_value': self.max_value,
            'cached_bucket_configurations': len(self.bucket_cache),
            'drop_original': self.drop_original,
            'filters': {
                'namepass': list(self.namepass) if self.namepass else None,
                'namedrop': list(self.namedrop) if self.namedrop else None,
                'fieldpass': list(self.fieldpass) if self.fieldpass else None,
                'fielddrop': list(self.fielddrop) if self.fielddrop else None
            }
        }