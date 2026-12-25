"""
Streaming Base Classes for TelegrafPy
Provides real-time stream processing capabilities
"""

import asyncio
import logging
import time
from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional, Callable, AsyncGenerator
from collections import deque
from dataclasses import dataclass
from enum import Enum

from base import Processor, Metric


class WindowType(Enum):
    """Types of streaming windows"""
    TUMBLING = "tumbling"      # Non-overlapping windows
    SLIDING = "sliding"        # Overlapping windows
    SESSION = "session"        # Gap-based windows


@dataclass
class StreamWindow:
    """Represents a stream processing window"""
    window_id: str
    start_time: float
    end_time: float
    window_type: WindowType
    metrics: List[Metric]
    size: int = 0

    def __post_init__(self):
        self.size = len(self.metrics)

    @property
    def duration(self) -> float:
        return self.end_time - self.start_time

    def add_metric(self, metric: Metric):
        """Add a metric to this window"""
        self.metrics.append(metric)
        self.size = len(self.metrics)

    def is_complete(self, current_time: float) -> bool:
        """Check if window is complete based on current time"""
        return current_time >= self.end_time


class StreamProcessor(Processor, ABC):
    """
    Base class for stream processing

    Provides windowing, buffering, and real-time processing capabilities
    """

    def __init__(self,
                 window_size: float = 60.0,
                 window_type: WindowType = WindowType.TUMBLING,
                 slide_interval: Optional[float] = None,
                 max_buffer_size: int = 10000,
                 processing_interval: float = 1.0,
                 namepass: List[str] = None,
                 namedrop: List[str] = None):
        """
        Initialize stream processor

        Args:
            window_size: Size of processing window in seconds
            window_type: Type of windowing (tumbling, sliding, session)
            slide_interval: Sliding window interval (only for sliding windows)
            max_buffer_size: Maximum metrics to buffer
            processing_interval: How often to process windows (seconds)
            namepass: Only process metrics matching these names
            namedrop: Skip metrics matching these names
        """
        self.window_size = window_size
        self.window_type = window_type
        self.slide_interval = slide_interval or window_size
        self.max_buffer_size = max_buffer_size
        self.processing_interval = processing_interval
        self.namepass = set(namepass) if namepass else None
        self.namedrop = set(namedrop) if namedrop else None

        # Stream processing state
        self.metric_buffer = deque(maxlen=max_buffer_size)
        self.active_windows: Dict[str, StreamWindow] = {}
        self.completed_windows = deque(maxlen=100)  # Keep recent windows

        # Processing statistics
        self.processed_windows = 0
        self.processed_metrics = 0
        self.start_time = time.time()

        # Async processing
        self._processing_task: Optional[asyncio.Task] = None
        self._running = False

        logging.info(f"Stream processor initialized: {window_type.value} windows of {window_size}s")

    def should_process_metric(self, metric: Metric) -> bool:
        """Check if metric should be processed"""
        if self.namepass and metric.name not in self.namepass:
            return False
        if self.namedrop and metric.name in self.namedrop:
            return False
        return True

    @abstractmethod
    async def process_window(self, window: StreamWindow) -> List[Metric]:
        """Process a completed window and return processed metrics"""
        pass

    def create_window_id(self, start_time: float) -> str:
        """Create a unique window identifier"""
        return f"{self.window_type.value}_{int(start_time)}_{self.window_size}"

    def get_window_start_time(self, metric_time: float) -> float:
        """Calculate window start time for a metric"""
        if self.window_type == WindowType.TUMBLING:
            # Align to window boundaries
            return (metric_time // self.window_size) * self.window_size
        elif self.window_type == WindowType.SLIDING:
            # Multiple overlapping windows
            return (metric_time // self.slide_interval) * self.slide_interval
        else:  # SESSION
            # Session windows are created dynamically
            return metric_time

    def assign_metric_to_windows(self, metric: Metric):
        """Assign a metric to appropriate windows"""
        metric_time = float(metric.timestamp)

        if self.window_type == WindowType.TUMBLING:
            # Single window assignment
            start_time = self.get_window_start_time(metric_time)
            end_time = start_time + self.window_size
            window_id = self.create_window_id(start_time)

            if window_id not in self.active_windows:
                self.active_windows[window_id] = StreamWindow(
                    window_id=window_id,
                    start_time=start_time,
                    end_time=end_time,
                    window_type=self.window_type,
                    metrics=[]
                )

            self.active_windows[window_id].add_metric(metric)

        elif self.window_type == WindowType.SLIDING:
            # Multiple overlapping windows
            current_time = time.time()

            # Find all windows this metric should belong to
            window_start = metric_time - self.window_size + self.slide_interval
            window_start = (window_start // self.slide_interval) * self.slide_interval

            while window_start <= metric_time:
                window_end = window_start + self.window_size
                if window_end > metric_time:  # Metric fits in this window
                    window_id = self.create_window_id(window_start)

                    if window_id not in self.active_windows:
                        self.active_windows[window_id] = StreamWindow(
                            window_id=window_id,
                            start_time=window_start,
                            end_time=window_end,
                            window_type=self.window_type,
                            metrics=[]
                        )

                    self.active_windows[window_id].add_metric(metric)

                window_start += self.slide_interval

        # SESSION windows would be implemented here for session-based grouping

    async def start_processing(self):
        """Start the async stream processing loop"""
        if self._running:
            return

        self._running = True
        self._processing_task = asyncio.create_task(self._processing_loop())
        logging.info("Stream processor started")

    async def stop_processing(self):
        """Stop the async stream processing"""
        self._running = False

        if self._processing_task:
            self._processing_task.cancel()
            try:
                await self._processing_task
            except asyncio.CancelledError:
                pass

        logging.info("Stream processor stopped")

    async def _processing_loop(self):
        """Main async processing loop"""
        while self._running:
            try:
                current_time = time.time()

                # Process completed windows
                completed_window_ids = []
                for window_id, window in self.active_windows.items():
                    if window.is_complete(current_time):
                        completed_window_ids.append(window_id)

                # Process and remove completed windows
                for window_id in completed_window_ids:
                    window = self.active_windows.pop(window_id)
                    try:
                        processed_metrics = await self.process_window(window)

                        # Add processed metrics back to the pipeline
                        if processed_metrics:
                            for metric in processed_metrics:
                                # These would be added to the main pipeline
                                pass

                        self.processed_windows += 1
                        self.processed_metrics += len(window.metrics)

                        # Keep track of completed windows
                        self.completed_windows.append(window)

                    except Exception as e:
                        logging.error(f"Error processing window {window_id}: {e}")

                # Wait before next processing cycle
                await asyncio.sleep(self.processing_interval)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logging.error(f"Error in stream processing loop: {e}")
                await asyncio.sleep(1.0)

    def process(self, metrics: List[Metric]) -> List[Metric]:
        """
        Process metrics through streaming pipeline

        This method buffers metrics and assigns them to windows.
        Actual processing happens asynchronously.
        """
        processed_metrics = []

        for metric in metrics:
            if not self.should_process_metric(metric):
                processed_metrics.append(metric)
                continue

            # Buffer the metric
            self.metric_buffer.append(metric)

            # Assign to appropriate windows
            self.assign_metric_to_windows(metric)

            # Pass through the original metric (stream processing is additive)
            processed_metrics.append(metric)

        return processed_metrics

    def get_stream_statistics(self) -> Dict[str, Any]:
        """Get stream processing statistics"""
        current_time = time.time()
        uptime = current_time - self.start_time

        return {
            'window_type': self.window_type.value,
            'window_size': self.window_size,
            'slide_interval': self.slide_interval,
            'active_windows': len(self.active_windows),
            'completed_windows': self.processed_windows,
            'processed_metrics': self.processed_metrics,
            'buffer_size': len(self.metric_buffer),
            'processing_rate': self.processed_metrics / max(uptime, 1),
            'uptime_seconds': uptime,
            'is_running': self._running
        }

    async def get_active_windows(self) -> List[Dict[str, Any]]:
        """Get information about currently active windows"""
        return [
            {
                'window_id': window.window_id,
                'start_time': window.start_time,
                'end_time': window.end_time,
                'metrics_count': window.size,
                'duration': window.duration
            }
            for window in self.active_windows.values()
        ]


class StreamAggregator(StreamProcessor):
    """
    Stream processor that performs aggregations over windows
    """

    def __init__(self, aggregation_functions: List[str] = None, **kwargs):
        """
        Initialize stream aggregator

        Args:
            aggregation_functions: List of functions to compute (mean, sum, count, etc.)
        """
        super().__init__(**kwargs)
        self.aggregation_functions = aggregation_functions or ['count', 'mean']

    async def process_window(self, window: StreamWindow) -> List[Metric]:
        """Aggregate metrics in the window"""
        if not window.metrics:
            return []

        # Group metrics by name and tags
        grouped_metrics = {}
        for metric in window.metrics:
            key = (metric.name, tuple(sorted(metric.tags.items())))
            if key not in grouped_metrics:
                grouped_metrics[key] = []
            grouped_metrics[key].append(metric)

        aggregated_metrics = []

        for (metric_name, tag_items), metric_group in grouped_metrics.items():
            tags = dict(tag_items)
            tags['window_id'] = window.window_id
            tags['window_type'] = window.window_type.value

            # Collect all numeric fields
            field_values = {}
            for metric in metric_group:
                for field_name, field_value in metric.fields.items():
                    try:
                        numeric_value = float(field_value)
                        if field_name not in field_values:
                            field_values[field_name] = []
                        field_values[field_name].append(numeric_value)
                    except (ValueError, TypeError):
                        continue

            # Calculate aggregations
            aggregated_fields = {}
            for field_name, values in field_values.items():
                if 'count' in self.aggregation_functions:
                    aggregated_fields[f'{field_name}_count'] = len(values)
                if 'sum' in self.aggregation_functions:
                    aggregated_fields[f'{field_name}_sum'] = sum(values)
                if 'mean' in self.aggregation_functions:
                    aggregated_fields[f'{field_name}_mean'] = sum(values) / len(values)
                if 'min' in self.aggregation_functions:
                    aggregated_fields[f'{field_name}_min'] = min(values)
                if 'max' in self.aggregation_functions:
                    aggregated_fields[f'{field_name}_max'] = max(values)

            # Add window metadata
            aggregated_fields['window_start'] = window.start_time
            aggregated_fields['window_end'] = window.end_time
            aggregated_fields['window_duration'] = window.duration
            aggregated_fields['window_metrics_count'] = len(metric_group)

            if aggregated_fields:
                aggregated_metric = Metric(
                    name=f"{metric_name}_stream_agg",
                    tags=tags,
                    fields=aggregated_fields,
                    timestamp=int(window.end_time)
                )
                aggregated_metrics.append(aggregated_metric)

        return aggregated_metrics