"""
Moving Average Aggregator Plugin
Computes moving averages (SMA, EMA, WMA) for numeric metrics
"""

import time
from typing import List, Dict, Any, Optional
from filter import Filter
from base import AggregatorPlugin, Metric, TimeWindow


class MovingAverageAggregator(AggregatorPlugin):
    """
    Aggregates metrics to calculate moving averages.

    Methods:
    - simple (SMA): Simple Moving Average
    - exponential (EMA): Exponential Moving Average with decay
    - weighted (WMA): Weighted Moving Average with custom weights

    Produces new metrics: metric_name.ma_{window_size}s
    """

    def __init__(self,
                 period: int = 60,
                 drop_original: bool = True,
                 method: str = "simple",
                 window_size_secs: int = 60,
                 alpha: float = 0.3,
                 weights: List[float] = None,
                 namepass: List[str] = None,
                 namedrop: List[str] = None,
                 fieldpass: List[str] = None,
                 fielddrop: List[str] = None):
        """
        Initialize Moving Average aggregator

        Args:
            period: Aggregation period in seconds
            drop_original: Whether to drop original metrics
            method: "simple", "exponential", or "weighted"
            window_size_secs: Size of sliding window in seconds
            alpha: Decay factor for EMA (0.0-1.0, default 0.3)
            weights: Weights for WMA (should sum to 1.0)
            namepass: Only process metrics matching these name patterns
            namedrop: Skip metrics matching these name patterns
            fieldpass: Only process these fields
            fielddrop: Skip these fields
        """
        super().__init__(period, drop_original)

        if method not in ["simple", "exponential", "weighted"]:
            raise ValueError(f"Invalid method: {method}. Must be 'simple', 'exponential', or 'weighted'")

        self.method = method
        self.window_size_secs = window_size_secs
        self.alpha = max(0.0, min(1.0, alpha))  # Clamp alpha to [0, 1]

        # For WMA: use linear weights by default (closer values have higher weight)
        self.weights = weights if weights else None

        # Filters
        self.namepass = set(namepass) if namepass else None
        self.namedrop = set(namedrop) if namedrop else None
        self.fieldpass = set(fieldpass) if fieldpass else None
        self.fielddrop = set(fielddrop) if fielddrop else None

        # Per-metric-field sliding window with timestamps
        self.metric_windows: Dict[str, List[tuple]] = {}

        # Store EMA state (current_ema, last_timestamp)
        self.ema_state: Dict[str, tuple] = {}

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

    def get_window_values(self, metric_key: str, current_time: int) -> List[tuple]:
        """Get (timestamp, value) tuples within the current window"""
        if metric_key not in self.metric_windows:
            return []

        # The window ends at the newest sample, not at the wall clock: a flush runs up to
        # a period (plus batching delay) later, and must not expire what it should report.
        newest = max((ts for ts, _ in self.metric_windows[metric_key]), default=current_time)
        cutoff_time = min(current_time, newest) - self.window_size_secs

        # Filter to values within window
        valid_entries = []
        for timestamp, value in self.metric_windows[metric_key]:
            if timestamp >= cutoff_time:
                valid_entries.append((timestamp, value))

        # Update the window
        self.metric_windows[metric_key] = valid_entries

        return sorted(valid_entries, key=lambda x: x[0])

    def calculate_sma(self, values: List[float]) -> float:
        """Calculate Simple Moving Average"""
        if not values:
            return 0.0
        return sum(values) / len(values)

    def calculate_ema(self, metric_key: str, new_value: float, current_time: int) -> float:
        """
        Calculate Exponential Moving Average with time decay.
        EMA = (new_value * alpha) + (previous_ema * (1 - alpha))
        """
        if metric_key not in self.ema_state:
            # First value
            self.ema_state[metric_key] = (new_value, current_time)
            return new_value

        prev_ema, prev_time = self.ema_state[metric_key]
        # Simple exponential smoothing
        new_ema = (new_value * self.alpha) + (prev_ema * (1.0 - self.alpha))
        self.ema_state[metric_key] = (new_ema, current_time)

        return new_ema

    def calculate_wma(self, values: List[float]) -> float:
        """Calculate Weighted Moving Average"""
        if not values:
            return 0.0

        n = len(values)
        if self.weights:
            # Use provided weights
            weights = self.weights[:n] if len(self.weights) >= n else self.weights
            # Pad with zeros if not enough weights
            weights = weights + [0.0] * (n - len(weights))
        else:
            # Linear weights: more recent values have more weight
            # weights = [1, 2, 3, ..., n] / sum
            weights = [i + 1.0 for i in range(n)]

        # Normalize weights
        total_weight = sum(weights)
        if total_weight == 0:
            return 0.0

        normalized_weights = [w / total_weight for w in weights]
        wma = sum(v * w for v, w in zip(values, normalized_weights))

        return wma

    def aggregate(self, metrics: List[Metric], window: TimeWindow) -> List[Metric]:
        """Aggregate metrics to compute moving averages"""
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
                    groups[group_key]['fields'][field_name] = metric_field_key

        # Calculate moving averages
        for group_key, group_data in groups.items():
            aggregated_fields = {}

            for field_name, metric_field_key in group_data['fields'].items():
                window_entries = self.get_window_values(metric_field_key, current_time)

                if not window_entries:
                    continue

                values = [v for _, v in window_entries]

                try:
                    if self.method == "simple":
                        ma_value = self.calculate_sma(values)
                    elif self.method == "exponential":
                        # For EMA, use the latest value with accumulated state
                        ma_value = self.calculate_ema(metric_field_key, values[-1], current_time)
                    elif self.method == "weighted":
                        ma_value = self.calculate_wma(values)
                    else:
                        ma_value = self.calculate_sma(values)

                    aggregated_fields[f"{field_name}_ma_{self.window_size_secs}s"] = ma_value

                except (ValueError, IndexError):
                    continue

            # Create aggregated metric
            if aggregated_fields:
                aggregated_tags = group_data['tags'].copy()
                aggregated_tags['agg_method'] = 'moving_average'
                aggregated_tags['ma_method'] = self.method
                aggregated_tags['window_secs'] = str(self.window_size_secs)

                aggregated_metric = Metric(
                    name=f"{group_data['name']}_ma",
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
