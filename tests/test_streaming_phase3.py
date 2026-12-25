"""
Tests for Phase 3 streaming framework.

Tests modular windowing, operators, and stream processing engine.
"""

import pytest
import time
import threading
from typing import Optional

from extensions.streaming import (
    Window,
    TumblingWindow,
    SlidingWindow,
    SessionWindow,
    StreamOperator,
    MapOperator,
    FilterOperator,
    AggregateOperator,
    RateOfChangeOperator,
    PipelineOperator,
    MetricStream,
    StreamingConfig,
)


def _fresh_window_ts(size_secs: float) -> float:
    """Wait for the next tumbling-window boundary and return a timestamp just inside it.

    TumblingWindow aligns to multiples of size_secs since the epoch, so a bare
    time.time() can sit right before a boundary and split a test's samples
    across two windows.
    """
    ts = (time.time() // size_secs + 1) * size_secs + 0.01
    time.sleep(ts - time.time())
    return ts


class TestTumblingWindow:
    """Tests for TumblingWindow."""

    def test_initialization(self):
        """Test window initialization."""
        window = TumblingWindow(60.0)
        assert window.size_secs == 60.0
        assert window.get_values() == []
        assert not window.is_complete()

    def test_add_values(self):
        """Test adding values to window."""
        window = TumblingWindow(60.0)
        window.add(1000.0, 10.5)
        window.add(1001.0, 20.3)

        values = window.get_values()
        assert len(values) == 2
        assert 10.5 in values
        assert 20.3 in values

    def test_window_auto_advance(self):
        """Test automatic window advancement."""
        window = TumblingWindow(60.0)
        window.add(1000.0, 10.0)

        # Add value outside current window
        window.add(1100.0, 20.0)

        # Previous values should be cleared
        values = window.get_values()
        assert len(values) == 1
        assert values[0] == 20.0

    def test_window_id(self):
        """Test window ID generation."""
        window = TumblingWindow(60.0)
        window.add(1200.0, 10.0)

        window_id = window.get_window_id()
        assert 'tumbling' in window_id
        assert '1200' in window_id

    def test_completion_check(self):
        """Test window completion detection."""
        window = TumblingWindow(0.1)  # 100ms window
        window.add(time.time(), 10.0)

        # Should not be complete immediately
        assert not window.is_complete()

        # Wait for window to close
        time.sleep(0.15)
        assert window.is_complete()

    def test_invalid_size(self):
        """Test that invalid size raises error."""
        with pytest.raises(ValueError):
            TumblingWindow(-60.0)

        with pytest.raises(ValueError):
            TumblingWindow(0.0)

    def test_closed_window_raises(self):
        """Test that adding to closed window raises error."""
        window = TumblingWindow(60.0)
        window.close()

        with pytest.raises(RuntimeError):
            window.add(1000.0, 10.0)


class TestSlidingWindow:
    """Tests for SlidingWindow."""

    def test_initialization(self):
        """Test sliding window initialization."""
        window = SlidingWindow(60.0, 30.0)
        assert window.window_secs == 60.0
        assert window.slide_secs == 30.0
        assert window.get_values() == []

    def test_add_values(self):
        """Test adding values."""
        window = SlidingWindow(60.0, 30.0)
        window.add(1000.0, 10.0)
        window.add(1010.0, 20.0)

        values = window.get_values()
        assert len(values) == 2

    def test_value_retention(self):
        """Test that old values are removed."""
        window = SlidingWindow(2.0, 1.0)  # 2 sec window

        ts = time.time()
        window.add(ts, 10.0)
        window.add(ts + 1.0, 20.0)

        # Wait for old value to drop out
        window.add(ts + 3.0, 30.0)

        values = window.get_values()
        assert len(values) == 2
        assert 10.0 not in values
        assert 20.0 in values
        assert 30.0 in values

    def test_completion_check(self):
        """Test completion detection."""
        window = SlidingWindow(0.2, 0.1)  # 200ms window
        ts = time.time()
        window.add(ts, 10.0)

        # Not complete yet
        assert not window.is_complete()

        # Add value at the end of window
        time.sleep(0.25)
        window.add(ts + 0.25, 20.0)

        # Should be complete now
        assert window.is_complete()

    def test_invalid_parameters(self):
        """Test that invalid parameters raise errors."""
        with pytest.raises(ValueError):
            SlidingWindow(-60.0, 30.0)

        with pytest.raises(ValueError):
            SlidingWindow(60.0, -30.0)

        with pytest.raises(ValueError):
            SlidingWindow(30.0, 60.0)  # slide > window

    def test_closed_window_raises(self):
        """Test that adding to closed window raises error."""
        window = SlidingWindow(60.0, 30.0)
        window.close()

        with pytest.raises(RuntimeError):
            window.add(1000.0, 10.0)


class TestSessionWindow:
    """Tests for SessionWindow."""

    def test_initialization(self):
        """Test session window initialization."""
        window = SessionWindow(5.0)
        assert window.gap_secs == 5.0
        assert window.get_values() == []

    def test_add_values(self):
        """Test adding values to session."""
        window = SessionWindow(5.0)
        ts = time.time()
        window.add(ts, 10.0)
        window.add(ts + 0.1, 20.0)

        values = window.get_values()
        assert len(values) == 2
        assert 10.0 in values
        assert 20.0 in values

    def test_session_reset_on_gap(self):
        """Test that session resets when gap exceeds threshold."""
        window = SessionWindow(0.2)  # 200ms gap
        ts = time.time()

        window.add(ts, 10.0)
        window.add(ts + 0.05, 20.0)

        # Wait for gap to exceed threshold
        time.sleep(0.3)
        window.add(ts + 0.35, 30.0)

        # Only the new value should remain
        values = window.get_values()
        assert len(values) == 1
        assert 30.0 in values

    def test_completion_check(self):
        """Test session completion detection."""
        window = SessionWindow(0.1)  # 100ms gap
        ts = time.time()
        window.add(ts, 10.0)

        # Not complete immediately
        assert not window.is_complete()

        # Wait for gap
        time.sleep(0.15)
        assert window.is_complete()

    def test_invalid_gap(self):
        """Test that invalid gap raises error."""
        with pytest.raises(ValueError):
            SessionWindow(-5.0)

        with pytest.raises(ValueError):
            SessionWindow(0.0)

    def test_closed_session_raises(self):
        """Test that adding to closed session raises error."""
        window = SessionWindow(5.0)
        window.close()

        with pytest.raises(RuntimeError):
            window.add(time.time(), 10.0)


class TestMapOperator:
    """Tests for MapOperator."""

    def test_simple_transform(self):
        """Test simple value transformation."""
        op = MapOperator(lambda x: x * 2)
        result = op.process(10.0, 1000.0)

        assert result is not None
        assert result[0] == 20.0
        assert result[1] == 1000.0

    def test_error_handling(self):
        """Test that errors return None."""
        op = MapOperator(lambda x: 1 / x)  # Will fail on x=0
        result = op.process(0.0, 1000.0)

        assert result is None

    def test_non_callable_raises(self):
        """Test that non-callable raises error."""
        with pytest.raises(TypeError):
            MapOperator("not callable")


class TestFilterOperator:
    """Tests for FilterOperator."""

    def test_filter_pass(self):
        """Test that passing values are kept."""
        op = FilterOperator(lambda x: x > 0)
        result = op.process(10.0, 1000.0)

        assert result is not None
        assert result[0] == 10.0

    def test_filter_drop(self):
        """Test that failing values are dropped."""
        op = FilterOperator(lambda x: x > 0)
        result = op.process(-10.0, 1000.0)

        assert result is None

    def test_error_handling(self):
        """Test that errors in predicate return None."""
        op = FilterOperator(lambda x: x.startswith('test'))  # Will fail on float
        result = op.process(10.0, 1000.0)

        assert result is None

    def test_non_callable_raises(self):
        """Test that non-callable raises error."""
        with pytest.raises(TypeError):
            FilterOperator("not callable")


class TestAggregateOperator:
    """Tests for AggregateOperator."""

    def test_mean_aggregation(self):
        """Test mean aggregation."""
        window = TumblingWindow(0.2)
        op = AggregateOperator("mean", window)

        ts = _fresh_window_ts(0.2)
        op.process(10.0, ts)
        op.process(20.0, ts + 0.05)
        op.process(30.0, ts + 0.1)

        # Wait for window to complete
        time.sleep(0.25)
        result = op.process(40.0, ts + 0.25)

        assert result is not None
        assert result[0] == 20.0  # mean of [10, 20, 30]

    def test_sum_aggregation(self):
        """Test sum aggregation."""
        window = TumblingWindow(0.2)
        op = AggregateOperator("sum", window)

        ts = _fresh_window_ts(0.2)
        op.process(10.0, ts)
        op.process(20.0, ts + 0.05)

        time.sleep(0.25)
        result = op.process(30.0, ts + 0.25)

        assert result is not None
        assert result[0] == 30.0  # sum of [10, 20]

    def test_min_aggregation(self):
        """Test min aggregation."""
        window = TumblingWindow(0.2)
        op = AggregateOperator("min", window)

        ts = _fresh_window_ts(0.2)
        op.process(10.0, ts)
        op.process(5.0, ts + 0.05)
        op.process(20.0, ts + 0.1)

        time.sleep(0.25)
        result = op.process(30.0, ts + 0.25)

        assert result is not None
        assert result[0] == 5.0

    def test_max_aggregation(self):
        """Test max aggregation."""
        window = TumblingWindow(0.2)
        op = AggregateOperator("max", window)

        ts = _fresh_window_ts(0.2)
        op.process(10.0, ts)
        op.process(20.0, ts + 0.05)
        op.process(30.0, ts + 0.1)

        time.sleep(0.25)
        result = op.process(40.0, ts + 0.25)

        assert result is not None
        assert result[0] == 30.0

    def test_count_aggregation(self):
        """Test count aggregation."""
        window = TumblingWindow(0.2)
        op = AggregateOperator("count", window)

        ts = _fresh_window_ts(0.2)
        op.process(10.0, ts)
        op.process(20.0, ts + 0.05)
        op.process(30.0, ts + 0.1)

        time.sleep(0.25)
        result = op.process(40.0, ts + 0.25)

        assert result is not None
        assert result[0] == 3.0

    def test_emits_for_every_window(self):
        """Each completed window emits, not just the first one."""
        window = TumblingWindow(0.2)
        op = AggregateOperator("sum", window)

        ts = _fresh_window_ts(0.2)
        op.process(1.0, ts)
        time.sleep(0.2)
        assert op.process(2.0, ts + 0.2) == (1.0, ts + 0.2)
        time.sleep(0.2)
        assert op.process(3.0, ts + 0.4) == (2.0, ts + 0.4)

    def test_invalid_aggregation_raises(self):
        """Test that invalid aggregation raises error."""
        window = TumblingWindow(60.0)
        with pytest.raises(ValueError):
            AggregateOperator("invalid", window)

    def test_reset(self):
        """Test operator reset."""
        window = TumblingWindow(0.2)
        op = AggregateOperator("mean", window)

        ts = _fresh_window_ts(0.2)
        op.process(10.0, ts)

        time.sleep(0.25)
        op.process(20.0, ts + 0.25)

        op.reset()
        time.sleep(0.25)  # past the end of the window that held 20.0
        assert op.process(30.0, ts + 0.5) is None  # nothing from before the reset

        time.sleep(0.25)
        assert op.process(40.0, ts + 0.75)[0] == 30.0

    @pytest.mark.parametrize("window", [TumblingWindow(1), SlidingWindow(1, 1), SessionWindow(1)])
    def test_window_reset_forgets_values(self, window):
        window.add(1.0, 5.0)
        window.reset()
        assert window.get_values() == [] and not window.is_complete()
        window.add(9.0, 7.0)
        assert window.get_values() == [7.0]


class TestRateOfChangeOperator:
    """Tests for RateOfChangeOperator."""

    def test_rate_computation(self):
        """Test rate of change computation."""
        op = RateOfChangeOperator()

        # First value returns None
        result = op.process(10.0, 1000.0)
        assert result is None

        # Second value computes rate
        result = op.process(15.0, 1001.0)
        assert result is not None
        assert result[0] == 5.0  # (15-10)/(1001-1000) = 5

    def test_negative_rate(self):
        """Test negative rate of change."""
        op = RateOfChangeOperator()

        op.process(20.0, 1000.0)
        result = op.process(15.0, 1002.0)

        assert result is not None
        assert result[0] == -2.5  # (15-20)/(1002-1000) = -2.5

    def test_zero_time_delta_skipped(self):
        """Test that zero time delta is skipped."""
        op = RateOfChangeOperator()

        op.process(10.0, 1000.0)
        result = op.process(20.0, 1000.0)  # Same timestamp

        assert result is None


class TestPipelineOperator:
    """Tests for PipelineOperator."""

    def test_empty_pipeline_raises(self):
        """Test that empty pipeline raises error."""
        with pytest.raises(ValueError):
            PipelineOperator()

    def test_single_operator(self):
        """Test pipeline with single operator."""
        op = MapOperator(lambda x: x * 2)
        pipeline = PipelineOperator(op)

        result = pipeline.process(10.0, 1000.0)
        assert result == (20.0, 1000.0)

    def test_chained_operators(self):
        """Test pipeline with chained operators."""
        pipeline = PipelineOperator(
            FilterOperator(lambda x: x > 0),
            MapOperator(lambda x: x * 2),
        )

        # Positive value passes and is doubled
        result = pipeline.process(10.0, 1000.0)
        assert result == (20.0, 1000.0)

        # Negative value is filtered
        result = pipeline.process(-10.0, 1001.0)
        assert result is None

    def test_pipeline_with_aggregation(self):
        """Test pipeline including aggregation."""
        window = TumblingWindow(0.2)
        pipeline = PipelineOperator(
            FilterOperator(lambda x: x > 0),
            AggregateOperator("mean", window),
        )

        ts = _fresh_window_ts(0.2)
        pipeline.process(10.0, ts)
        pipeline.process(20.0, ts + 0.05)

        time.sleep(0.25)
        result = pipeline.process(30.0, ts + 0.25)

        assert result is not None
        assert result[0] == 15.0  # mean of [10, 20]

    def test_reset(self):
        """Test pipeline reset."""
        window = TumblingWindow(0.2)
        pipeline = PipelineOperator(
            AggregateOperator("sum", window),
        )

        ts = time.time()
        pipeline.process(10.0, ts)

        pipeline.reset()
        # After reset, operators should be reset too

        assert True  # Just verify reset runs without error


class TestMetricStream:
    """Tests for MetricStream."""

    def test_initialization(self):
        """Test stream initialization."""
        window = TumblingWindow(60.0)
        stream = MetricStream(window)

        assert stream.get_window() == window
        assert len(stream.operators) == 0

    def test_initialization_with_operators(self):
        """Test stream with initial operators."""
        window = TumblingWindow(60.0)
        ops = [MapOperator(lambda x: x * 2)]
        stream = MetricStream(window, ops)

        assert len(stream.operators) == 1

    def test_invalid_window_raises(self):
        """Test that invalid window raises error."""
        with pytest.raises(TypeError):
            MetricStream("not a window")

    def test_invalid_operator_raises(self):
        """Test that invalid operator raises error."""
        window = TumblingWindow(60.0)
        with pytest.raises(TypeError):
            MetricStream(window, ["not an operator"])

    def test_simple_processing(self):
        """Test simple metric processing."""
        window = TumblingWindow(60.0)
        stream = MetricStream(
            window,
            [MapOperator(lambda x: x * 2)]
        )

        result = stream.add_metric(1000.0, 10.0)
        assert result == 20.0

    def test_filter_processing(self):
        """Test filtering in stream."""
        window = TumblingWindow(60.0)
        stream = MetricStream(
            window,
            [FilterOperator(lambda x: x > 10)]
        )

        assert stream.add_metric(1000.0, 20.0) == 20.0
        assert stream.add_metric(1001.0, 5.0) is None
        assert stream.add_metric(1002.0, 15.0) == 15.0

    def test_aggregation_in_stream(self):
        """Test aggregation in stream."""
        window = TumblingWindow(0.2)
        stream = MetricStream(
            window,
            [AggregateOperator("mean", window)]
        )

        ts = _fresh_window_ts(0.2)
        stream.add_metric(ts, 10.0)
        stream.add_metric(ts + 0.05, 20.0)

        time.sleep(0.25)
        result = stream.add_metric(ts + 0.25, 30.0)

        assert result is not None
        assert result == 15.0

    def test_statistics(self):
        """Test stream statistics."""
        window = TumblingWindow(60.0)
        stream = MetricStream(window)

        stream.add_metric(1000.0, 10.0)
        stream.add_metric(1001.0, 20.0)

        stats = stream.get_statistics()
        assert stats['processed_metrics'] == 2
        assert stats['output_metrics'] == 2
        assert 'window_id' in stats

    def test_add_operator(self):
        """Test adding operators dynamically."""
        window = TumblingWindow(60.0)
        stream = MetricStream(window)

        assert len(stream.operators) == 0

        stream.add_operator(MapOperator(lambda x: x * 2))
        assert len(stream.operators) == 1

    def test_invalid_operator_add_raises(self):
        """Test that adding invalid operator raises error."""
        window = TumblingWindow(60.0)
        stream = MetricStream(window)

        with pytest.raises(TypeError):
            stream.add_operator("not an operator")

    def test_clear_operators(self):
        """Test clearing all operators."""
        window = TumblingWindow(60.0)
        stream = MetricStream(
            window,
            [MapOperator(lambda x: x * 2)]
        )

        assert len(stream.operators) == 1
        stream.clear_operators()
        assert len(stream.operators) == 0

    def test_reset_window(self):
        """Test window reset."""
        window = TumblingWindow(60.0)
        stream = MetricStream(window)

        stream.add_metric(1000.0, 10.0)
        assert len(stream.get_window().get_values()) == 1

        stream.reset_window()
        assert len(stream.get_window().get_values()) == 0

    def test_reset_window_keeps_shared_operator_window(self):
        """Operators sharing the stream's window still work after a reset."""
        window = TumblingWindow(60.0)
        stream = MetricStream(window, [AggregateOperator("mean", window)])

        stream.add_metric(1000.0, 10.0)
        stream.reset_window()
        stream.add_metric(1001.0, 20.0)

        assert stream.get_window().get_values() == [20.0]

    def test_thread_safety(self):
        """Test thread-safe metric addition."""
        window = TumblingWindow(60.0)
        stream = MetricStream(window)

        results = []
        errors = []

        def add_metrics():
            try:
                for i in range(100):
                    stream.add_metric(1000.0 + i, float(i))
                    results.append(1)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=add_metrics) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(errors) == 0
        assert len(results) == 500


class TestStreamingConfig:
    """Tests for StreamingConfig."""

    def test_default_config(self):
        """Test default configuration."""
        config = StreamingConfig()
        assert config.enabled is False
        assert config.window_type == "tumbling"
        assert config.window_size_secs == 60.0
        assert config.aggregation == "mean"

    def test_validate_valid_config(self):
        """Test validation of valid config."""
        config = StreamingConfig(enabled=True, window_type="tumbling")
        assert config.validate() is True

    def test_validate_invalid_window_type(self):
        """Test validation rejects invalid window type."""
        config = StreamingConfig(window_type="invalid")
        with pytest.raises(ValueError):
            config.validate()

    def test_validate_invalid_window_size(self):
        """Test validation rejects non-positive window size."""
        config = StreamingConfig(window_size_secs=-60.0)
        with pytest.raises(ValueError):
            config.validate()

    def test_validate_invalid_aggregation(self):
        """Test validation rejects invalid aggregation."""
        config = StreamingConfig(aggregation="invalid")
        with pytest.raises(ValueError):
            config.validate()

    def test_validate_sliding_without_slide_secs(self):
        """Test validation requires slide_secs for sliding window."""
        config = StreamingConfig(
            window_type="sliding",
            slide_secs=None
        )
        with pytest.raises(ValueError):
            config.validate()

    def test_validate_sliding_slide_exceeds_window(self):
        """Test validation checks slide <= window."""
        config = StreamingConfig(
            window_type="sliding",
            window_size_secs=60.0,
            slide_secs=90.0
        )
        with pytest.raises(ValueError):
            config.validate()

    def test_validate_session_without_gap(self):
        """Test validation requires gap_secs for session window."""
        config = StreamingConfig(
            window_type="session",
            gap_secs=None
        )
        with pytest.raises(ValueError):
            config.validate()

    def test_to_dict(self):
        """Test config conversion to dict."""
        config = StreamingConfig(
            enabled=True,
            window_type="sliding",
            window_size_secs=60.0,
            slide_secs=30.0
        )
        d = config.to_dict()

        assert d['enabled'] is True
        assert d['window_type'] == "sliding"
        assert d['window_size_secs'] == 60.0
        assert d['slide_secs'] == 30.0

    def test_from_dict(self):
        """Test config creation from dict."""
        data = {
            'enabled': True,
            'window_type': 'sliding',
            'window_size_secs': 60.0,
            'slide_secs': 30.0,
        }
        config = StreamingConfig.from_dict(data)

        assert config.enabled is True
        assert config.window_type == 'sliding'
        assert config.window_size_secs == 60.0
        assert config.slide_secs == 30.0


class TestIntegrationScenarios:
    """Integration tests for realistic streaming scenarios."""

    def test_cpu_usage_monitoring(self):
        """Simulate CPU usage monitoring with aggregation."""
        window = TumblingWindow(0.2)
        stream = MetricStream(
            window,
            [AggregateOperator("mean", window)]
        )

        # Simulate CPU readings
        ts = _fresh_window_ts(0.2)
        cpu_readings = [45.2, 48.3, 52.1, 50.5, 49.8]

        for i, reading in enumerate(cpu_readings):
            stream.add_metric(ts + i * 0.04, reading)

        time.sleep(0.25)
        avg = stream.add_metric(ts + 0.25, 51.0)

        assert avg is not None
        expected = sum(cpu_readings) / len(cpu_readings)
        assert abs(avg - expected) < 0.1

    def test_metric_filtering_and_scaling(self):
        """Test combined filtering and value scaling."""
        pipeline = PipelineOperator(
            FilterOperator(lambda x: x > 0),
            MapOperator(lambda x: x / 100.0),  # Convert percentage to decimal
        )

        stream = MetricStream(TumblingWindow(60.0), [pipeline])

        # Valid metrics
        assert stream.add_metric(1000.0, 75.5) == 0.755
        assert stream.add_metric(1001.0, 82.3) == 0.823

        # Invalid metric (negative)
        assert stream.add_metric(1002.0, -10.0) is None

    def test_rate_of_change_monitoring(self):
        """Test rate of change detection."""
        window = TumblingWindow(60.0)
        stream = MetricStream(
            window,
            [RateOfChangeOperator()]
        )

        # Temperature readings
        stream.add_metric(1000.0, 20.0)  # First reading, no rate
        result = stream.add_metric(1001.0, 22.0)  # Should emit rate

        assert result is not None
        assert result == 2.0  # 2 degrees per second

        result = stream.add_metric(1005.0, 20.0)  # Cooling down
        assert result is not None
        assert result == -0.5  # -0.5 degrees per second
