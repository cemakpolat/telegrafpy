"""
Phase 3 Streaming Framework Demonstration

Shows how to use the modular streaming architecture with windowing
and composable operators.
"""

import time
from extensions.streaming import (
    TumblingWindow,
    SlidingWindow,
    SessionWindow,
    MapOperator,
    FilterOperator,
    AggregateOperator,
    RateOfChangeOperator,
    PipelineOperator,
    MetricStream,
    StreamingConfig,
)


def demo_tumbling_window():
    """Demonstrate tumbling window with aggregation."""
    print("\n=== Tumbling Window Demo ===")

    # Create a 60-second tumbling window
    window = TumblingWindow(60.0)

    # Create stream with mean aggregation
    stream = MetricStream(
        window=window,
        operators=[AggregateOperator("mean", window)]
    )

    print("Processing metrics in 60-second tumbling window...")

    # Simulate metric stream
    base_time = time.time()
    metrics = [
        (base_time, 10.5),
        (base_time + 10, 12.3),
        (base_time + 20, 11.8),
        (base_time + 30, 13.2),
        (base_time + 40, 10.9),
    ]

    for ts, value in metrics:
        result = stream.add_metric(ts, value)
        if result is not None:
            print(f"Window complete! Mean value: {result:.2f}")
        else:
            print(f"Added {value} at ts={ts}")

    # Print statistics
    stats = stream.get_statistics()
    print(f"Statistics: {stats}")


def demo_sliding_window():
    """Demonstrate sliding window for trend analysis."""
    print("\n=== Sliding Window Demo ===")

    # Create a 60-second window that slides every 20 seconds
    window = SlidingWindow(window_secs=60.0, slide_secs=20.0)

    # Create stream with min and max aggregations
    stream = MetricStream(window=window)
    stream.add_operator(AggregateOperator("min", window))

    print("Processing metrics with 60s window, 20s slide...")

    base_time = time.time()
    values = [15, 20, 18, 22, 19, 25, 21, 17, 23, 16]

    for i, value in enumerate(values):
        ts = base_time + i * 5
        result = stream.add_metric(ts, value)
        if result is not None:
            print(f"  Min in window: {result:.2f}")
        print(f"  Added {value}")


def demo_session_window():
    """Demonstrate session windows for event grouping."""
    print("\n=== Session Window Demo ===")

    # Create a session window with 2-second gap
    window = SessionWindow(gap_secs=2.0)

    stream = MetricStream(
        window=window,
        operators=[AggregateOperator("sum", window)]
    )

    print("Processing event bursts with 2s inactivity gap...")

    base_time = time.time()

    # First burst of events
    print("\nFirst burst:")
    for i in range(3):
        ts = base_time + i * 0.5
        result = stream.add_metric(ts, float(i + 1))
        print(f"  Event {i+1} at t={i*0.5}s")

    # Gap - session will close after 2 seconds of inactivity
    print("\nWaiting 2.5 seconds (gap > 2s)...")
    time.sleep(2.5)

    # Second burst - new session
    print("Second burst (new session):")
    for i in range(2):
        ts = base_time + 2.5 + i * 0.5
        result = stream.add_metric(ts, float(i + 10))
        print(f"  Event {i+10} at t={2.5 + i*0.5}s")


def demo_operator_chain():
    """Demonstrate operator composition."""
    print("\n=== Operator Pipeline Demo ===")

    window = TumblingWindow(60.0)

    # Create a pipeline: filter > scale > aggregate
    pipeline = PipelineOperator(
        FilterOperator(lambda x: x > 0),      # Only positive values
        MapOperator(lambda x: x * 1.1),       # Scale up 10%
        AggregateOperator("mean", window),    # Compute mean
    )

    stream = MetricStream(window, [pipeline])

    print("Processing with filter -> scale -> aggregate pipeline...")

    base_time = time.time()
    test_values = [50, -10, 60, 0, 75, -20, 55]  # Mix of positive and invalid

    for i, value in enumerate(test_values):
        result = stream.add_metric(base_time + i, value)

        if value <= 0:
            status = "❌ FILTERED (invalid)"
        else:
            scaled = value * 1.1
            status = f"✓ Processed: {value} → {scaled:.2f}"

        print(f"  Input {value:3d}: {status}")
        if result is not None:
            print(f"    Window result: {result:.2f}")


def demo_rate_of_change():
    """Demonstrate rate-of-change operator."""
    print("\n=== Rate of Change Demo ===")

    window = TumblingWindow(60.0)

    stream = MetricStream(
        window=window,
        operators=[RateOfChangeOperator()]
    )

    print("Monitoring temperature with rate-of-change detection...")
    print("Format: timestamp=t, temperature=T, rate=dT/dt")

    base_time = time.time()

    # Simulate temperature changes
    temps = [
        (0, 20.0),
        (1, 22.0),   # Rate: +2.0 per second
        (2, 19.0),   # Rate: -3.0 per second
        (5, 21.0),   # Rate: +0.67 per second
        (8, 18.0),   # Rate: -1.0 per second
    ]

    for offset, temp in temps:
        ts = base_time + offset
        result = stream.add_metric(ts, temp)

        if result is not None:
            rate = result
            direction = "📈" if rate > 0 else "📉" if rate < 0 else "→"
            print(f"  t={offset}s: T={temp}°C {direction} rate={rate:.2f}°C/s")
        else:
            print(f"  t={offset}s: T={temp}°C (first reading)")


def demo_config():
    """Demonstrate configuration management."""
    print("\n=== Configuration Demo ===")

    # Create and validate configuration
    config = StreamingConfig(
        enabled=True,
        window_type="sliding",
        window_size_secs=300.0,  # 5 minutes
        slide_secs=60.0,         # 1 minute slides
        aggregation="mean",
        operators=["filter", "aggregate"]
    )

    print("Streaming Configuration:")
    print(f"  Enabled: {config.enabled}")
    print(f"  Window Type: {config.window_type}")
    print(f"  Window Size: {config.window_size_secs}s")
    print(f"  Slide Interval: {config.slide_secs}s")
    print(f"  Aggregation: {config.aggregation}")
    print(f"  Operators: {config.operators}")

    # Validate
    try:
        config.validate()
        print("✓ Configuration is valid")
    except ValueError as e:
        print(f"✗ Configuration error: {e}")

    # Convert to/from dict
    config_dict = config.to_dict()
    print(f"\nAs dictionary: {config_dict}")

    restored = StreamingConfig.from_dict(config_dict)
    print(f"✓ Restored from dictionary: {restored.window_type} window")


def main():
    """Run all demonstrations."""
    print("=" * 60)
    print("Phase 3 Streaming Architecture Demonstration")
    print("=" * 60)

    demo_tumbling_window()
    demo_sliding_window()
    demo_session_window()
    demo_operator_chain()
    demo_rate_of_change()
    demo_config()

    print("\n" + "=" * 60)
    print("Demonstrations complete!")
    print("=" * 60)


if __name__ == "__main__":
    main()
