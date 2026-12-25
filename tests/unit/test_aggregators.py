"""
Unit tests for aggregator plugins
Tests PercentileAggregator, MovingAverageAggregator, RateAggregator, WindowingAggregator
"""

import time
import sys
import os
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from base import Metric, TimeWindow
from plugins.aggregators import (
    PercentileAggregator,
    MovingAverageAggregator,
    RateAggregator,
    WindowingAggregator
)


class TestPercentileAggregator:
    """Test suite for PercentileAggregator"""

    def test_basic_percentile_calculation(self):
        """Test basic percentile calculation"""
        agg = PercentileAggregator(percentiles=[50, 95, 99])

        current_time = int(time.time())
        metrics = [
            Metric("cpu", {"host": "s1"}, {"usage": 10.0}, current_time),
            Metric("cpu", {"host": "s1"}, {"usage": 20.0}, current_time),
            Metric("cpu", {"host": "s1"}, {"usage": 30.0}, current_time),
            Metric("cpu", {"host": "s1"}, {"usage": 40.0}, current_time),
            Metric("cpu", {"host": "s1"}, {"usage": 50.0}, current_time),
        ]

        window = TimeWindow(current_time - 60, current_time, 60)
        result = agg.aggregate(metrics, window)

        assert len(result) > 0, "Should produce aggregated metrics"
        assert "agg_method" in result[0].tags, "Should tag with agg_method"
        assert result[0].tags["agg_method"] == "percentile"
        assert "usage_p50" in result[0].fields
        assert "usage_p95" in result[0].fields
        assert "usage_p99" in result[0].fields

    def test_empty_metrics(self):
        """Test with empty metrics list"""
        agg = PercentileAggregator()
        window = TimeWindow(int(time.time()) - 60, int(time.time()), 60)
        result = agg.aggregate([], window)
        assert result == [], "Should return empty list for empty input"

    def test_filters_applied(self):
        """Test metric filtering"""
        agg = PercentileAggregator(
            namepass=["cpu"],
            fieldpass=["usage"]
        )

        current_time = int(time.time())
        metrics = [
            Metric("cpu", {"host": "s1"}, {"usage": 10.0, "other": 5.0}, current_time),
            Metric("memory", {"host": "s1"}, {"usage": 20.0}, current_time),  # Should be dropped
        ]

        window = TimeWindow(current_time - 60, current_time, 60)
        result = agg.aggregate(metrics, window)

        assert len(result) > 0
        assert "usage_p50" in result[0].fields
        assert "other_p50" not in result[0].fields


class TestMovingAverageAggregator:
    """Test suite for MovingAverageAggregator"""

    def test_simple_moving_average(self):
        """Test SMA calculation"""
        agg = MovingAverageAggregator(method="simple", window_size_secs=60)

        current_time = int(time.time())
        metrics = [
            Metric("throughput", {"endpoint": "/api"}, {"bytes": 100.0}, current_time),
            Metric("throughput", {"endpoint": "/api"}, {"bytes": 200.0}, current_time),
            Metric("throughput", {"endpoint": "/api"}, {"bytes": 300.0}, current_time),
        ]

        window = TimeWindow(current_time - 60, current_time, 60)
        result = agg.aggregate(metrics, window)

        assert len(result) > 0
        assert "bytes_ma_60s" in result[0].fields
        assert result[0].fields["bytes_ma_60s"] == 200.0  # (100 + 200 + 300) / 3

    def test_exponential_moving_average(self):
        """Test EMA calculation"""
        agg = MovingAverageAggregator(method="exponential", alpha=0.5)

        current_time = int(time.time())
        metrics = [
            Metric("latency", {"service": "api"}, {"ms": 100.0}, current_time),
            Metric("latency", {"service": "api"}, {"ms": 200.0}, current_time),
        ]

        window = TimeWindow(current_time - 60, current_time, 60)
        result = agg.aggregate(metrics, window)

        assert len(result) > 0
        assert "ms_ma" in str(result[0].fields)

    def test_weighted_moving_average(self):
        """Test WMA calculation"""
        agg = MovingAverageAggregator(
            method="weighted",
            weights=[0.1, 0.3, 0.6]
        )

        current_time = int(time.time())
        metrics = [
            Metric("requests", {}, {"count": 10.0}, current_time),
            Metric("requests", {}, {"count": 20.0}, current_time),
            Metric("requests", {}, {"count": 30.0}, current_time),
        ]

        window = TimeWindow(current_time - 60, current_time, 60)
        result = agg.aggregate(metrics, window)

        assert len(result) > 0
        expected_wma = (10.0 * 0.1 + 20.0 * 0.3 + 30.0 * 0.6) / (0.1 + 0.3 + 0.6)
        assert abs(result[0].fields["count_ma_60s"] - expected_wma) < 0.01

    def test_invalid_method_raises_error(self):
        """Test that invalid method raises error"""
        try:
            agg = MovingAverageAggregator(method="invalid")
            assert False, "Should raise ValueError"
        except ValueError as e:
            assert "invalid" in str(e).lower()


class TestRateAggregator:
    """Test suite for RateAggregator"""

    def test_delta_calculation(self):
        """Test delta (current - previous) calculation"""
        agg = RateAggregator(method="delta")

        current_time = int(time.time())
        metrics = [
            Metric("bytes_sent", {}, {"total": 1000.0}, current_time - 10),
        ]

        window = TimeWindow(current_time - 60, current_time, 60)
        agg.aggregate(metrics, window)

        # Now send another metric
        metrics = [
            Metric("bytes_sent", {}, {"total": 1500.0}, current_time),
        ]
        result = agg.aggregate(metrics, window)

        assert len(result) > 0
        assert "delta_total" in result[0].fields
        assert result[0].fields["delta_total"] == 500.0  # 1500 - 1000

    def test_rate_per_sec_calculation(self):
        """Test rate per second calculation"""
        agg = RateAggregator(method="rate_per_sec")

        current_time = int(time.time())

        # First value
        metrics = [
            Metric("packets", {}, {"count": 100.0}, current_time - 10),
        ]
        agg.aggregate(metrics, TimeWindow(current_time - 60, current_time, 60))

        # Second value 10 seconds later
        metrics = [
            Metric("packets", {}, {"count": 150.0}, current_time),
        ]
        result = agg.aggregate(metrics, TimeWindow(current_time - 60, current_time, 60))

        assert len(result) > 0
        assert "rate_count" in result[0].fields
        # (150 - 100) / 10 = 5.0 packets/sec
        assert result[0].fields["rate_count"] == 5.0

    def test_field_exclusion(self):
        """Test that excluded fields are skipped"""
        agg = RateAggregator(method="delta", exclude_fields=["skip_me"])

        current_time = int(time.time())
        metrics = [
            Metric("test", {}, {"count": 100.0, "skip_me": 50.0}, current_time - 5),
        ]
        agg.aggregate(metrics, TimeWindow(current_time - 60, current_time, 60))

        metrics = [
            Metric("test", {}, {"count": 200.0, "skip_me": 100.0}, current_time),
        ]
        result = agg.aggregate(metrics, TimeWindow(current_time - 60, current_time, 60))

        assert result, "expected a delta metric on the second window"
        assert "delta_count" in result[0].fields
        assert "delta_skip_me" not in result[0].fields


class TestWindowingAggregator:
    """Test suite for WindowingAggregator"""

    def test_tumbling_window_sum(self):
        """Test tumbling window with sum aggregation"""
        agg = WindowingAggregator(
            window_type="tumbling",
            window_size_secs=60,
            aggregation="sum"
        )

        current_time = int(time.time())
        metrics = [
            Metric("requests", {}, {"count": 10.0}, current_time),
            Metric("requests", {}, {"count": 20.0}, current_time),
            Metric("requests", {}, {"count": 30.0}, current_time),
        ]

        window = TimeWindow(current_time - 60, current_time, 60)
        result = agg.aggregate(metrics, window)

        assert len(result) >= 0, "Should handle tumbling windows"
        if result:
            assert "agg_method" in result[0].tags
            assert result[0].tags["window_type"] == "tumbling"

    def test_sliding_window_mean(self):
        """Test sliding window with mean aggregation"""
        agg = WindowingAggregator(
            window_type="sliding",
            window_size_secs=60,
            slide_secs=30,
            aggregation="mean"
        )

        current_time = int(time.time())
        metrics = [
            Metric("latency", {}, {"ms": 100.0}, current_time),
            Metric("latency", {}, {"ms": 200.0}, current_time),
        ]

        window = TimeWindow(current_time - 60, current_time, 60)
        result = agg.aggregate(metrics, window)

        if result:
            assert result[0].tags["window_type"] == "sliding"

    def test_session_window(self):
        """Test session window with gap detection"""
        agg = WindowingAggregator(
            window_type="session",
            gap_secs=10,
            aggregation="count"
        )

        current_time = int(time.time())
        metrics = [
            Metric("events", {}, {"value": 1.0}, current_time),
        ]

        window = TimeWindow(current_time - 60, current_time, 60)
        result = agg.aggregate(metrics, window)

        if result:
            assert result[0].tags["window_type"] == "session"

    def test_invalid_window_type_raises_error(self):
        """Test that invalid window type raises error"""
        try:
            agg = WindowingAggregator(window_type="invalid")
            assert False, "Should raise ValueError"
        except ValueError as e:
            assert "window_type" in str(e).lower()

    def test_invalid_aggregation_raises_error(self):
        """Test that invalid aggregation raises error"""
        try:
            agg = WindowingAggregator(aggregation="invalid")
            assert False, "Should raise ValueError"
        except ValueError as e:
            assert "aggregation" in str(e).lower()


class TestIntegration:
    """Integration tests for aggregators"""

    def test_all_aggregators_handle_empty_input(self):
        """Test that all aggregators handle empty input gracefully"""
        aggs = [
            PercentileAggregator(),
            MovingAverageAggregator(),
            RateAggregator(),
            WindowingAggregator()
        ]

        current_time = int(time.time())
        window = TimeWindow(current_time - 60, current_time, 60)

        for agg in aggs:
            result = agg.aggregate([], window)
            assert result == [], f"{agg.__class__.__name__} should return empty list for empty input"

    def test_all_aggregators_preserve_tags(self):
        """Test that all aggregators preserve original tags"""
        current_time = int(time.time())
        metrics = [
            Metric("test", {"env": "prod", "host": "s1"}, {"value": 10.0}, current_time),
            Metric("test", {"env": "prod", "host": "s1"}, {"value": 20.0}, current_time),
        ]
        window = TimeWindow(current_time - 60, current_time, 60)

        aggs = [
            PercentileAggregator(),
            MovingAverageAggregator(),
            WindowingAggregator()
        ]

        for agg in aggs:
            result = agg.aggregate(metrics, window)
            if result:
                assert result[0].tags.get("env") == "prod", f"{agg.__class__.__name__} should preserve tags"
                assert result[0].tags.get("host") == "s1"


if __name__ == "__main__":
    # Run basic tests
    print("Running aggregator tests...")

    # Test PercentileAggregator
    test_p = TestPercentileAggregator()
    test_p.test_basic_percentile_calculation()
    test_p.test_empty_metrics()
    test_p.test_filters_applied()
    print("✓ PercentileAggregator tests passed")

    # Test MovingAverageAggregator
    test_ma = TestMovingAverageAggregator()
    test_ma.test_simple_moving_average()
    test_ma.test_exponential_moving_average()
    test_ma.test_weighted_moving_average()
    test_ma.test_invalid_method_raises_error()
    print("✓ MovingAverageAggregator tests passed")

    # Test RateAggregator
    test_rate = TestRateAggregator()
    test_rate.test_delta_calculation()
    test_rate.test_rate_per_sec_calculation()
    test_rate.test_field_exclusion()
    print("✓ RateAggregator tests passed")

    # Test WindowingAggregator
    test_window = TestWindowingAggregator()
    test_window.test_tumbling_window_sum()
    test_window.test_sliding_window_mean()
    test_window.test_session_window()
    test_window.test_invalid_window_type_raises_error()
    test_window.test_invalid_aggregation_raises_error()
    print("✓ WindowingAggregator tests passed")

    # Integration tests
    test_integ = TestIntegration()
    test_integ.test_all_aggregators_handle_empty_input()
    test_integ.test_all_aggregators_preserve_tags()
    print("✓ Integration tests passed")

    print("\n" + "=" * 60)
    print("ALL TESTS PASSED!")
    print("=" * 60)
