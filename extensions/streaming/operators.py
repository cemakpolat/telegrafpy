"""
Composable stream operators for metric transformation.

Provides chainable transformations that can be composed into pipelines:
- MapOperator: Apply a function to each value
- FilterOperator: Keep only values matching a predicate
- AggregateOperator: Aggregate values when window is complete
- RateOfChangeOperator: Compute derivatives
- PipelineOperator: Chain multiple operators
"""

from abc import ABC, abstractmethod
from typing import Optional, Tuple, Callable, List
from statistics import mean, median, stdev

from .window import Window


class StreamOperator(ABC):
    """
    Protocol for stream operators.

    Each operator transforms (value, timestamp) tuples and returns
    an optional processed (value, timestamp) or None.
    """

    @abstractmethod
    def process(self, value: float, ts: float) -> Optional[Tuple[float, float]]:
        """
        Process a single value.

        Args:
            value: Numeric value to process
            ts: Timestamp of the value

        Returns:
            (processed_value, timestamp) or None if value is filtered out
        """
        pass


class MapOperator(StreamOperator):
    """
    Transform each value using a function.

    Example: MapOperator(lambda x: x * 2) doubles each value.

    Args:
        func: Function that takes a float and returns a float
    """

    def __init__(self, func: Callable[[float], float]):
        """
        Initialize map operator.

        Args:
            func: Transformation function

        Raises:
            TypeError: If func is not callable
        """
        if not callable(func):
            raise TypeError("func must be callable")
        self.func = func

    def process(self, value: float, ts: float) -> Optional[Tuple[float, float]]:
        """Apply the transformation function."""
        try:
            transformed = self.func(value)
            return (transformed, ts)
        except Exception:
            # Skip values that cause errors
            return None


class FilterOperator(StreamOperator):
    """
    Keep only values matching a predicate.

    Example: FilterOperator(lambda x: x > 0) filters out non-positive values.

    Args:
        predicate: Function that returns True for values to keep
    """

    def __init__(self, predicate: Callable[[float], bool]):
        """
        Initialize filter operator.

        Args:
            predicate: Predicate function

        Raises:
            TypeError: If predicate is not callable
        """
        if not callable(predicate):
            raise TypeError("predicate must be callable")
        self.predicate = predicate

    def process(self, value: float, ts: float) -> Optional[Tuple[float, float]]:
        """Keep the value only if predicate returns True."""
        try:
            if self.predicate(value):
                return (value, ts)
            return None
        except Exception:
            # Skip values that cause errors in predicate
            return None


class AggregateOperator(StreamOperator):
    """
    Aggregate values from a window.

    Holds values from a window and emits an aggregated result when
    the window is complete.

    Args:
        aggregation: One of 'sum', 'mean', 'min', 'max', 'count', 'median'
        window: The Window instance to track completion
    """

    def __init__(self, aggregation: str, window: Window):
        """
        Initialize aggregate operator.

        Args:
            aggregation: Aggregation function name
            window: Window instance for completion checking

        Raises:
            ValueError: If aggregation is not supported
        """
        valid_aggs = {'sum', 'mean', 'min', 'max', 'count', 'median', 'stddev'}
        if aggregation not in valid_aggs:
            raise ValueError(f"aggregation must be one of {valid_aggs}")

        self.aggregation = aggregation
        self.window = window

    def process(self, value: float, ts: float) -> Optional[Tuple[float, float]]:
        """
        Buffer values and emit aggregation when window completes.

        Args:
            value: Value to add to window
            ts: Timestamp of value

        Returns:
            (aggregated_value, timestamp) when window is complete, None otherwise
        """
        # Aggregate the finished window *before* adding: the add is what
        # rolls the window over and drops the values we need to emit.
        result = None
        slide = getattr(self.window, 'slide_secs', None)  # only sliding windows have one
        last_emit = getattr(self, '_last_emit_ts', None)
        due = slide is None or last_emit is None or ts - last_emit >= slide
        if due and self.window.is_complete():
            values = self.window.get_values()
            if values:
                result = (self._compute_aggregation(values), ts)
                self._last_emit_ts = ts

        self.window.add(ts, value)
        return result

    def _compute_aggregation(self, values: List[float]) -> float:
        """Compute the requested aggregation."""
        if self.aggregation == 'sum':
            return sum(values)
        elif self.aggregation == 'mean':
            return mean(values)
        elif self.aggregation == 'min':
            return min(values)
        elif self.aggregation == 'max':
            return max(values)
        elif self.aggregation == 'count':
            return float(len(values))
        elif self.aggregation == 'median':
            return median(values)
        elif self.aggregation == 'stddev':
            return stdev(values) if len(values) > 1 else 0.0
        else:
            raise ValueError(f"Unknown aggregation: {self.aggregation}")

    def reset(self) -> None:
        """Drop buffered values, so none from before the reset are emitted."""
        self.window.reset()
        self._last_emit_ts = None


class RateOfChangeOperator(StreamOperator):
    """
    Compute the rate of change (derivative) between consecutive values.

    Emits (current - previous) / (ts - ts_prev) for each new value after
    the first.

    Example: RateOfChangeOperator() on values [10, 15, 12] at times
    [0, 1, 2] emits [(15-10)/(1-0)=5, (12-15)/(2-1)=-3]
    """

    def __init__(self):
        """Initialize rate-of-change operator."""
        self.previous_value: Optional[float] = None
        self.previous_ts: Optional[float] = None

    def process(self, value: float, ts: float) -> Optional[Tuple[float, float]]:
        """
        Compute rate of change from previous value.

        Args:
            value: Current value
            ts: Current timestamp

        Returns:
            (rate_of_change, timestamp) or None for the first value
        """
        if self.previous_value is None or self.previous_ts is None:
            # First value: no previous to compare against
            self.previous_value = value
            self.previous_ts = ts
            return None

        dt = ts - self.previous_ts
        if dt == 0:
            # No time elapsed; skip to avoid division by zero
            return None

        dv = value - self.previous_value
        rate = dv / dt

        self.previous_value = value
        self.previous_ts = ts

        return (rate, ts)


class PipelineOperator(StreamOperator):
    """
    Chain multiple operators into a pipeline.

    Each operator processes the output of the previous one, forming
    a composable transformation chain.

    Example:
        pipeline = PipelineOperator(
            FilterOperator(lambda x: x > 0),
            MapOperator(lambda x: x * 2),
            AggregateOperator("mean", window)
        )
    """

    def __init__(self, *operators: StreamOperator):
        """
        Initialize pipeline with a sequence of operators.

        Args:
            operators: Sequence of StreamOperator instances

        Raises:
            ValueError: If no operators provided
        """
        if not operators:
            raise ValueError("At least one operator is required")

        self.operators = operators

    def process(self, value: float, ts: float) -> Optional[Tuple[float, float]]:
        """
        Apply all operators in sequence.

        Args:
            value: Initial value
            ts: Timestamp

        Returns:
            Final (value, ts) after all operators, or None if filtered out
        """
        result: Optional[Tuple[float, float]] = (value, ts)

        for operator in self.operators:
            if result is None:
                return None

            value, ts = result
            result = operator.process(value, ts)

        return result

    def reset(self) -> None:
        """Reset all operators in the pipeline."""
        for op in self.operators:
            if hasattr(op, 'reset'):
                op.reset()
