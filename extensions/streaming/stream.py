"""
Main stream processing engine.

Provides the MetricStream class that coordinates windowing and
operator composition for real-time metric processing.
"""

import threading
from typing import Optional, List

from .window import Window
from .operators import StreamOperator


class MetricStream:
    """
    Main stream processing engine combining windows and operators.

    Coordinates window management with composable operator chains
    to process metrics in real-time.

    Args:
        window: Window instance for time-based grouping
        operators: List of StreamOperator instances to apply
    """

    def __init__(self, window: Window, operators: Optional[List[StreamOperator]] = None):
        """
        Initialize a metric stream.

        Args:
            window: Window instance
            operators: List of StreamOperator instances (default: empty list)

        Raises:
            TypeError: If window is not a Window instance
            TypeError: If operators are not StreamOperator instances
        """
        if not isinstance(window, Window):
            raise TypeError("window must be a Window instance")

        self.window = window
        self.operators = operators or []

        # Validate operators
        for op in self.operators:
            if not isinstance(op, StreamOperator):
                raise TypeError(f"All operators must be StreamOperator instances, got {type(op)}")

        self._lock = threading.RLock()
        self._processed_count = 0
        self._output_count = 0

    def add_metric(
        self, timestamp: float, value: float
    ) -> Optional[float]:
        """
        Process a single metric through the stream.

        Coordinates window management and operator chain.

        Args:
            timestamp: Timestamp of the metric (seconds)
            value: Numeric value of the metric

        Returns:
            Processed value if operators emit one, None otherwise
        """
        with self._lock:
            self._processed_count += 1

            # Feed the window ourselves unless an operator already does
            if not self._feeds_window(self.operators):
                self.window.add(timestamp, value)

            # Process through operator chain
            result: Optional[tuple] = (value, timestamp)

            for operator in self.operators:
                if result is None:
                    break

                value, ts = result
                result = operator.process(value, ts)

            # Track output
            if result is not None:
                self._output_count += 1
                return result[0]

            return None

    def _feeds_window(self, operators) -> bool:
        """True if an operator (possibly nested in a pipeline) adds to our window."""
        return any(
            getattr(op, 'window', None) is self.window
            or self._feeds_window(getattr(op, 'operators', ()))
            for op in operators
        )

    def get_window(self) -> Window:
        """Get the underlying window instance."""
        return self.window

    def reset_window(self) -> None:
        """
        Reset the window for the next cycle.

        Clears the window and resets all stateful operators.
        """
        with self._lock:
            # Reinitialize in place so operators sharing the window keep working
            window_name = type(self.window).__name__
            if window_name == 'TumblingWindow':
                self.window.__init__(self.window.size_secs)
            elif window_name == 'SlidingWindow':
                self.window.__init__(self.window.window_secs, self.window.slide_secs)
            elif window_name == 'SessionWindow':
                self.window.__init__(self.window.gap_secs)

            # Reset stateful operators
            for op in self.operators:
                if hasattr(op, 'reset'):
                    op.reset()

    def get_statistics(self) -> dict:
        """
        Get processing statistics.

        Returns:
            Dictionary with processed and output counts
        """
        with self._lock:
            return {
                'processed_metrics': self._processed_count,
                'output_metrics': self._output_count,
                'window_id': self.window.get_window_id(),
                'window_values_count': len(self.window.get_values()),
                'window_is_complete': self.window.is_complete(),
            }

    def add_operator(self, operator: StreamOperator) -> None:
        """
        Add an operator to the chain.

        Args:
            operator: StreamOperator to add

        Raises:
            TypeError: If operator is not a StreamOperator instance
        """
        if not isinstance(operator, StreamOperator):
            raise TypeError("operator must be a StreamOperator instance")

        with self._lock:
            self.operators.append(operator)

    def clear_operators(self) -> None:
        """Remove all operators from the stream."""
        with self._lock:
            self.operators.clear()
