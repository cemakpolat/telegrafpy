"""
Windowed Aggregation Processor for Stream Processing
Provides real-time aggregations over time windows
"""

import asyncio
import logging
import time
from typing import List, Dict, Any, Optional
from collections import defaultdict

from base import Metric
from filter import Filter
from ..base import StreamProcessor, StreamWindow, WindowType


class WindowedAggregationProcessor(StreamProcessor):
    """
    Processor that performs windowed aggregations on streaming metrics

    Supports various aggregation functions over configurable time windows
    """

    def __init__(self,
                 aggregation_functions: List[str] = None,
                 group_by_tags: List[str] = None,
                 output_prefix: str = "windowed",
                 include_raw_count: bool = True,
                 include_window_metadata: bool = True,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 max_active_windows: Optional[int] = None,
                 **kwargs):
        """
        Initialize windowed aggregation processor

        Args:
            aggregation_functions: Functions to compute (mean, sum, count, min, max, stddev)
            group_by_tags: Tag keys to group metrics by
            output_prefix: Prefix for output metric names
            include_raw_count: Include count of raw metrics in window
            include_window_metadata: Include window timing metadata
            namespace: Optional namespace filter
            namedrop: Optional name drop filter
            fielddrop: Optional field drop filter
            fieldpass: Optional field pass filter
            max_active_windows: Most windows kept open; beyond it the oldest is emitted early
        """
        # Agent-level keys the base class does not take; the agent applies them
        for agent_key in ('interval', 'tagpass', 'tagdrop'):
            kwargs.pop(agent_key, None)

        # Config files give the window type as a string ("tumbling", "sliding")
        if isinstance(kwargs.get('window_type'), str):
            kwargs['window_type'] = WindowType(kwargs['window_type'].lower())
        if kwargs.get('window_type') is WindowType.SESSION:
            raise ValueError("session windows are not implemented; use 'tumbling' or 'sliding'")

        super().__init__(namedrop=namedrop, **kwargs)

        # Same glob semantics as the agent's namepass/namedrop
        self._name_filter = Filter(kwargs.get('namepass'), namedrop)

        self.aggregation_functions = set(aggregation_functions or ['mean', 'count', 'min', 'max'])
        self.group_by_tags = set(group_by_tags or [])
        self.output_prefix = output_prefix
        self.include_raw_count = include_raw_count
        self.include_window_metadata = include_window_metadata
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass
        self.max_active_windows = max_active_windows
        self._last_check = 0.0  # when closed windows were last looked for

        # Validate aggregation functions
        valid_functions = {'mean', 'sum', 'count', 'min', 'max', 'stddev', 'median'}
        invalid_functions = self.aggregation_functions - valid_functions
        if invalid_functions:
            raise ValueError(f"Invalid aggregation functions: {invalid_functions}")

        logging.info(f"WindowedAggregationProcessor initialized: "
                    f"functions={list(self.aggregation_functions)}, "
                    f"window={self.window_size}s, "
                    f"type={self.window_type.value}")

    def _create_group_key(self, metric: Metric) -> tuple:
        """Create grouping key based on metric name and specified tags"""
        key_parts = [metric.name]

        if self.group_by_tags:
            for tag_key in sorted(self.group_by_tags):
                tag_value = metric.tags.get(tag_key, '__missing__')
                key_parts.append(f"{tag_key}={tag_value}")

        return tuple(key_parts)

    def _calculate_aggregations(self, values: List[float]) -> Dict[str, float]:
        """Calculate requested aggregation functions on values"""
        if not values:
            return {}

        aggregations = {}

        if 'count' in self.aggregation_functions:
            aggregations['count'] = len(values)

        if 'sum' in self.aggregation_functions:
            aggregations['sum'] = sum(values)

        if 'mean' in self.aggregation_functions:
            aggregations['mean'] = sum(values) / len(values)

        if 'min' in self.aggregation_functions:
            aggregations['min'] = min(values)

        if 'max' in self.aggregation_functions:
            aggregations['max'] = max(values)

        if 'stddev' in self.aggregation_functions:
            if len(values) > 1:
                mean_val = sum(values) / len(values)
                variance = sum((x - mean_val) ** 2 for x in values) / (len(values) - 1)
                aggregations['stddev'] = variance ** 0.5
            else:
                aggregations['stddev'] = 0.0

        if 'median' in self.aggregation_functions:
            sorted_values = sorted(values)
            n = len(sorted_values)
            if n % 2 == 0:
                aggregations['median'] = (sorted_values[n//2 - 1] + sorted_values[n//2]) / 2
            else:
                aggregations['median'] = sorted_values[n//2]

        return aggregations

    def should_process_metric(self, metric: Metric) -> bool:
        return self._name_filter.filter_metric(metric)

    def process(self, metrics: List[Metric]) -> List[Metric]:
        """Window the metrics, pass them through, and append the aggregates of every
        window that has closed, looking for those every `processing_interval` seconds."""
        # ponytail: windows are closed when a batch arrives (plus flush() on shutdown),
        # not by the base class's async loop, which discards its results; add a timer
        # if an idle pipeline must still emit on time.
        result = super().process(metrics)
        now = time.time()
        if now - self._last_check >= self.processing_interval:
            self._last_check = now
            result = result + self._emit_closed_windows(now)
        if self.max_active_windows:
            excess = len(self.active_windows) - self.max_active_windows
            if excess > 0:
                oldest = sorted(self.active_windows.values(), key=lambda w: w.end_time)[:excess]
                result = result + self._emit([w.window_id for w in oldest])
        return result

    def flush(self) -> List[Metric]:
        """Aggregate every open window now (called by the agent on shutdown)."""
        if self.window_type is WindowType.SLIDING and self.active_windows:
            # Overlapping windows hold the same metrics; emit only the one due next
            oldest = min(self.active_windows.values(), key=lambda w: w.end_time)
            self.active_windows = {oldest.window_id: oldest}
        return self._emit_closed_windows(float('inf'))

    def _emit_closed_windows(self, now: float) -> List[Metric]:
        return self._emit([wid for wid, w in self.active_windows.items() if w.is_complete(now)])

    def _emit(self, window_ids: List[str]) -> List[Metric]:
        emitted = []
        for window_id in window_ids:
            window = self.active_windows.pop(window_id)
            emitted.extend(self.aggregate_window(window))
            self.processed_windows += 1
            self.processed_metrics += len(window.metrics)
        return emitted

    async def process_window(self, window: StreamWindow) -> List[Metric]:
        """Process completed window and generate aggregated metrics"""
        return self.aggregate_window(window)

    def aggregate_window(self, window: StreamWindow) -> List[Metric]:
        """Aggregated metrics for one window"""
        if not window.metrics:
            return []

        # Group metrics by name and selected tags
        grouped_data = defaultdict(lambda: defaultdict(list))

        for metric in window.metrics:
            group_key = self._create_group_key(metric)

            # Collect numeric field values
            for field_name, field_value in metric.fields.items():
                try:
                    numeric_value = float(field_value)
                    grouped_data[group_key][field_name].append(numeric_value)
                except (ValueError, TypeError):
                    # Skip non-numeric fields
                    continue

        aggregated_metrics = []

        for group_key, field_data in grouped_data.items():
            # Extract metric name and grouping tags
            metric_name = group_key[0]

            # Build tags for output metric
            output_tags = {}

            # Add grouping tags if specified
            if self.group_by_tags:
                for tag_part in group_key[1:]:
                    if '=' in tag_part:
                        tag_key, tag_value = tag_part.split('=', 1)
                        if tag_value != '__missing__':
                            output_tags[tag_key] = tag_value

            # Add window metadata tags
            output_tags['window_id'] = window.window_id
            output_tags['window_type'] = window.window_type.value
            output_tags['aggregation_type'] = 'windowed'

            # Calculate aggregations for each field
            output_fields = {}

            for field_name, values in field_data.items():
                aggregations = self._calculate_aggregations(values)

                # Add aggregated values with field prefix
                for agg_func, agg_value in aggregations.items():
                    output_fields[f"{field_name}_{agg_func}"] = agg_value

            # Add window metadata if requested
            if self.include_window_metadata:
                output_fields['window_start_time'] = window.start_time
                output_fields['window_end_time'] = window.end_time
                output_fields['window_duration_seconds'] = window.duration

            # Add raw metric count if requested
            if self.include_raw_count:
                output_fields['raw_metrics_count'] = len([m for m in window.metrics
                                                         if self._create_group_key(m) == group_key])

            if output_fields:
                # Create aggregated metric
                output_metric_name = f"{self.output_prefix}_{metric_name}"

                aggregated_metric = Metric(
                    name=output_metric_name,
                    tags=output_tags,
                    fields=output_fields,
                    timestamp=int(window.end_time)
                )

                aggregated_metrics.append(aggregated_metric)

        logging.debug(f"Generated {len(aggregated_metrics)} aggregated metrics from "
                     f"window {window.window_id} with {len(window.metrics)} raw metrics")

        return aggregated_metrics

    def get_processor_info(self) -> Dict[str, Any]:
        """Get processor configuration and statistics"""
        base_info = self.get_stream_statistics()

        processor_info = {
            'processor_type': 'windowed_aggregation',
            'aggregation_functions': list(self.aggregation_functions),
            'group_by_tags': list(self.group_by_tags),
            'output_prefix': self.output_prefix,
            'include_raw_count': self.include_raw_count,
            'include_window_metadata': self.include_window_metadata
        }

        return {**base_info, **processor_info}


class RealTimeAggregator(WindowedAggregationProcessor):
    """
    Specialized windowed aggregator optimized for real-time monitoring

    Uses tumbling windows with fast processing intervals
    """

    def __init__(self, **kwargs):
        # Override defaults for real-time use
        kwargs.setdefault('window_size', 30.0)  # 30 second windows
        kwargs.setdefault('window_type', WindowType.TUMBLING)
        kwargs.setdefault('processing_interval', 5.0)  # Process every 5 seconds
        kwargs.setdefault('aggregation_functions', ['mean', 'count', 'max'])
        kwargs.setdefault('output_prefix', 'realtime')

        super().__init__(**kwargs)


class SlidingWindowAnalyzer(WindowedAggregationProcessor):
    """
    Analyzer using sliding windows for trend analysis

    Uses overlapping windows to provide smooth trend data
    """

    def __init__(self, **kwargs):
        # Override defaults for sliding analysis
        kwargs.setdefault('window_size', 300.0)  # 5 minute windows
        kwargs.setdefault('window_type', WindowType.SLIDING)
        kwargs.setdefault('slide_interval', 60.0)  # Slide every minute
        kwargs.setdefault('processing_interval', 30.0)  # Process every 30 seconds
        kwargs.setdefault('aggregation_functions', ['mean', 'min', 'max', 'stddev'])
        kwargs.setdefault('output_prefix', 'trending')

        super().__init__(**kwargs)