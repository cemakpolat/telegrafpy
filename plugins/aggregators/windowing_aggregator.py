"""
Windowing Aggregator Plugin
Advanced windowing with tumbling, sliding, and session windows
"""

import time
from typing import List, Dict, Any, Optional, Tuple
from filter import Filter
from base import AggregatorPlugin, Metric, TimeWindow


class WindowingAggregator(AggregatorPlugin):
    """
    Aggregates metrics using advanced windowing strategies.

    Window Types:
    - tumbling: Fixed non-overlapping windows
    - sliding: Overlapping windows (e.g., 60s window, 30s slide)
    - session: Event-driven based on gaps (inactivity triggers window close)

    Aggregation Methods:
    - sum: Sum of all values
    - mean: Average of values
    - min: Minimum value
    - max: Maximum value
    - count: Number of values

    Produces aggregated metrics at window boundaries.
    """

    def __init__(self,
                 period: int = 60,
                 drop_original: bool = True,
                 window_type: str = "tumbling",
                 window_size_secs: int = 60,
                 slide_secs: Optional[int] = None,
                 gap_secs: int = 30,
                 aggregation: str = "mean",
                 namepass: List[str] = None,
                 namedrop: List[str] = None,
                 fieldpass: List[str] = None,
                 fielddrop: List[str] = None):
        """
        Initialize Windowing aggregator

        Args:
            period: Aggregation period in seconds
            drop_original: Whether to drop original metrics
            window_type: "tumbling", "sliding", or "session"
            window_size_secs: Size of window in seconds
            slide_secs: Slide interval for sliding windows (default = window_size)
            gap_secs: Gap threshold for session windows
            aggregation: "sum", "mean", "min", "max", or "count"
            namepass: Only process metrics matching these name patterns
            namedrop: Skip metrics matching these name patterns
            fieldpass: Only process these fields
            fielddrop: Skip these fields
        """
        super().__init__(period, drop_original)

        if window_type not in ["tumbling", "sliding", "session"]:
            raise ValueError(f"Invalid window_type: {window_type}")

        if aggregation not in ["sum", "mean", "min", "max", "count"]:
            raise ValueError(f"Invalid aggregation: {aggregation}")

        self.window_type = window_type
        self.window_size_secs = window_size_secs
        self.slide_secs = slide_secs if slide_secs else window_size_secs
        self.gap_secs = gap_secs
        self.aggregation = aggregation

        # Filters
        self.namepass = set(namepass) if namepass else None
        self.namedrop = set(namedrop) if namedrop else None
        self.fieldpass = set(fieldpass) if fieldpass else None
        self.fielddrop = set(fielddrop) if fielddrop else None

        # Window storage: {window_id: {'start': ts, 'end': ts, 'values': {metric_key: [...]}}}
        self.windows: Dict[str, Dict[str, Any]] = {}

        # Session state: {metric_key: {'last_time': ts, 'values': [...]}}
        self.session_state: Dict[str, Dict[str, Any]] = {}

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

    def get_tumbling_window_id(self, timestamp: float) -> str:
        """Get window ID for tumbling window"""
        window_start = int(timestamp // self.window_size_secs) * self.window_size_secs
        return f"tumbling_{window_start}"

    def get_sliding_window_ids(self, timestamp: float) -> List[str]:
        """Get all sliding window IDs that contain this timestamp"""
        window_ids = []
        # Calculate which sliding windows this timestamp belongs to
        window_start = (int(timestamp // self.slide_secs) * self.slide_secs) - self.window_size_secs + self.slide_secs

        current_start = window_start
        while current_start <= timestamp:
            window_end = current_start + self.window_size_secs
            if current_start <= timestamp < window_end:
                window_ids.append(f"sliding_{current_start}")
            current_start += self.slide_secs

        return window_ids

    def aggregate_values(self, values: List[float]) -> float:
        """Aggregate values based on configured aggregation method"""
        if not values:
            return 0.0

        if self.aggregation == "sum":
            return sum(values)
        elif self.aggregation == "mean":
            return sum(values) / len(values)
        elif self.aggregation == "min":
            return min(values)
        elif self.aggregation == "max":
            return max(values)
        elif self.aggregation == "count":
            return float(len(values))
        else:
            return 0.0

    def process_tumbling_window(self, metrics: List[Metric], current_time: int) -> List[Metric]:
        """Process tumbling windows"""
        aggregated_metrics = []

        # Group metrics by window and key
        for metric in metrics:
            if not self.should_process_metric(metric):
                continue

            numeric_fields = self.get_numeric_fields(metric)
            if not numeric_fields:
                continue

            # One window per time slot *and* series (name + tags)
            metric_key = f"{metric.name}:{':'.join(f'{k}={v}' for k, v in sorted(metric.tags.items()))}"
            window_id = (self.get_tumbling_window_id(metric.timestamp), metric_key)

            # Initialize window if needed
            if window_id not in self.windows:
                window_start = int(window_id[0].split('_')[1])
                self.windows[window_id] = {
                    'start': window_start,
                    'end': window_start + self.window_size_secs,
                    'metric_key': metric_key,
                    'tags': metric.tags.copy(),
                    'name': metric.name,
                    'values': {}
                }

            # Add values to window
            for field_name, field_value in numeric_fields.items():
                if field_name not in self.windows[window_id]['values']:
                    self.windows[window_id]['values'][field_name] = []
                self.windows[window_id]['values'][field_name].append(field_value)

        # Emit closed windows
        current_window_id = self.get_tumbling_window_id(current_time)
        for window_id in list(self.windows.keys()):
            if window_id[0] != current_window_id:
                window = self.windows[window_id]
                metric = self._create_aggregated_metric(
                    window['name'],
                    window['tags'],
                    window['values'],
                    window['end']
                )
                if metric:
                    aggregated_metrics.append(metric)
                del self.windows[window_id]

        return aggregated_metrics

    def process_sliding_window(self, metrics: List[Metric], current_time: int) -> List[Metric]:
        """Process sliding windows"""
        aggregated_metrics = []

        # Add metrics to appropriate sliding windows
        for metric in metrics:
            if not self.should_process_metric(metric):
                continue

            numeric_fields = self.get_numeric_fields(metric)
            if not numeric_fields:
                continue

            window_ids = self.get_sliding_window_ids(metric.timestamp)

            metric_key = f"{metric.name}:{':'.join(f'{k}={v}' for k, v in sorted(metric.tags.items()))}"
            for window_id in window_ids:
                window_id = (window_id, metric_key)
                if window_id not in self.windows:
                    window_start = int(window_id[0].split('_')[1])
                    self.windows[window_id] = {
                        'start': window_start,
                        'end': window_start + self.window_size_secs,
                        'metric_key': metric_key,
                        'tags': metric.tags.copy(),
                        'name': metric.name,
                        'values': {}
                    }

                for field_name, field_value in numeric_fields.items():
                    if field_name not in self.windows[window_id]['values']:
                        self.windows[window_id]['values'][field_name] = []
                    self.windows[window_id]['values'][field_name].append(field_value)

        # Emit windows that have ended
        cutoff_time = current_time - self.window_size_secs
        for window_id in list(self.windows.keys()):
            window = self.windows[window_id]
            if window['end'] <= current_time:
                metric = self._create_aggregated_metric(
                    window['name'],
                    window['tags'],
                    window['values'],
                    window['end']
                )
                if metric:
                    aggregated_metrics.append(metric)
                del self.windows[window_id]

        return aggregated_metrics

    def process_session_window(self, metrics: List[Metric], current_time: int) -> List[Metric]:
        """Process session windows (event-driven based on gaps)"""
        aggregated_metrics = []

        # Process incoming metrics
        for metric in metrics:
            if not self.should_process_metric(metric):
                continue

            numeric_fields = self.get_numeric_fields(metric)
            if not numeric_fields:
                continue

            metric_key = f"{metric.name}:{':'.join(f'{k}={v}' for k, v in sorted(metric.tags.items()))}"

            # Check if session needs to be closed due to gap
            if metric_key in self.session_state:
                last_time = self.session_state[metric_key]['last_time']
                if metric.timestamp - last_time > self.gap_secs:
                    # Session gap exceeded, emit previous session
                    old_session = self.session_state[metric_key]
                    emitted_metric = self._create_aggregated_metric(
                        metric.name,
                        metric.tags,
                        old_session['values'],
                        last_time
                    )
                    if emitted_metric:
                        aggregated_metrics.append(emitted_metric)

                    # Start new session
                    self.session_state[metric_key] = {
                        'last_time': metric.timestamp,
                        'values': {k: [v] for k, v in numeric_fields.items()},
                        'tags': metric.tags.copy(),
                        'name': metric.name
                    }
                else:
                    # Continue session
                    for field_name, field_value in numeric_fields.items():
                        if field_name not in self.session_state[metric_key]['values']:
                            self.session_state[metric_key]['values'][field_name] = []
                        self.session_state[metric_key]['values'][field_name].append(field_value)
                    self.session_state[metric_key]['last_time'] = metric.timestamp
            else:
                # Start new session
                self.session_state[metric_key] = {
                    'last_time': metric.timestamp,
                    'values': {k: [v] for k, v in numeric_fields.items()},
                    'tags': metric.tags.copy(),
                    'name': metric.name
                }

        return aggregated_metrics

    def _create_aggregated_metric(self, name: str, tags: Dict[str, str],
                                  values: Dict[str, List[float]], timestamp: int) -> Optional[Metric]:
        """Create an aggregated metric from window values"""
        if not values:
            return None

        aggregated_fields = {}
        for field_name, field_values in values.items():
            agg_value = self.aggregate_values(field_values)
            aggregated_fields[f"{field_name}_{self.aggregation}"] = agg_value

        if aggregated_fields:
            aggregated_tags = tags.copy()
            aggregated_tags['agg_method'] = 'window'
            aggregated_tags['window_type'] = self.window_type
            aggregated_tags['aggregation'] = self.aggregation

            return Metric(
                name=f"{name}_windowed",
                tags=aggregated_tags,
                fields=aggregated_fields,
                timestamp=timestamp
            )

        return None

    def flush(self) -> List[Metric]:
        """Emit everything, including windows/sessions that are still open (shutdown)."""
        results = super().flush()
        for window in self.windows.values():
            results.append(self._create_aggregated_metric(
                window['name'], window['tags'], window['values'], window['end']))
        for session in self.session_state.values():
            results.append(self._create_aggregated_metric(
                session['name'], session['tags'], session['values'], session['last_time']))
        self.windows.clear()
        self.session_state.clear()
        return [m for m in results if m]

    def aggregate(self, metrics: List[Metric], window: TimeWindow) -> List[Metric]:
        """Aggregate metrics using the configured windowing strategy"""
        if not metrics:
            return []

        current_time = int(time.time())

        if self.window_type == "tumbling":
            return self.process_tumbling_window(metrics, current_time)
        elif self.window_type == "sliding":
            return self.process_sliding_window(metrics, current_time)
        elif self.window_type == "session":
            return self.process_session_window(metrics, current_time)
        else:
            return []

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
