# Phase 3 Streaming - Quick Start Guide

## Installation

The streaming framework is built-in to TelegrafPy. Just import what you need:

```python
from extensions.streaming import (
    TumblingWindow, SlidingWindow, SessionWindow,  # Windows
    MapOperator, FilterOperator, AggregateOperator, RateOfChangeOperator,  # Operators
    MetricStream, StreamingConfig,  # Main components
)
```

## 5-Minute Examples

### 1. Simple Averaging (Most Common)

```python
from extensions.streaming import TumblingWindow, AggregateOperator, MetricStream
import time

# Create a stream that averages metrics in 60-second windows
window = TumblingWindow(60.0)
stream = MetricStream(
    window=window,
    operators=[AggregateOperator("mean", window)]
)

# Process metrics
base_time = time.time()
stream.add_metric(base_time + 0, 42.0)
stream.add_metric(base_time + 10, 45.0)
stream.add_metric(base_time + 20, 43.0)
# ... window complete ...
stream.add_metric(base_time + 61, 44.0)
# Returns 43.33 (mean of previous 3 values)
```

### 2. Filter Bad Sensors

```python
from extensions.streaming import FilterOperator, TumblingWindow, MetricStream

# Only keep positive readings
stream = MetricStream(
    TumblingWindow(60.0),
    [FilterOperator(lambda x: x > 0)]
)

stream.add_metric(1000.0, 50.0)   # Kept
stream.add_metric(1001.0, -10.0)  # Filtered out
```

### 3. Scale Values

```python
from extensions.streaming import MapOperator, TumblingWindow, MetricStream

# Convert percentage to decimal
stream = MetricStream(
    TumblingWindow(60.0),
    [MapOperator(lambda x: x / 100)]
)

result = stream.add_metric(1000.0, 75.5)
# Returns 0.755
```

### 4. Rate of Change (Detect Spikes)

```python
from extensions.streaming import RateOfChangeOperator, TumblingWindow, MetricStream

stream = MetricStream(
    TumblingWindow(60.0),
    [RateOfChangeOperator()]
)

stream.add_metric(1000.0, 20.0)   # First reading, returns None
stream.add_metric(1001.0, 22.0)   # Returns 2.0 (2°C per second)
stream.add_metric(1005.0, 35.0)   # Returns 3.25 (rapid change!)
```

### 5. Multi-Stage Pipeline

```python
from extensions.streaming import (
    PipelineOperator, FilterOperator, MapOperator, AggregateOperator,
    TumblingWindow, MetricStream
)

# Pipeline: filter invalid -> scale to SI -> compute mean
pipeline = PipelineOperator(
    FilterOperator(lambda x: x >= 0),  # Remove negatives
    MapOperator(lambda x: x * 0.1),    # Convert units
    AggregateOperator("mean", TumblingWindow(60.0))
)

stream = MetricStream(TumblingWindow(60.0), [pipeline])
```

## Window Types

### TumblingWindow
Non-overlapping, resets automatically.
```python
window = TumblingWindow(60.0)  # 60-second windows
```
**Use when:** You want periodic rollups (1-minute averages, hourly counts, etc.)

### SlidingWindow
Overlapping windows for smooth trends.
```python
window = SlidingWindow(window_secs=300.0, slide_secs=60.0)
# 5-minute window that slides every 1 minute
```
**Use when:** You want smooth trend lines without gaps

### SessionWindow
Event-driven, closes on inactivity.
```python
window = SessionWindow(gap_secs=5.0)
# Session closes after 5 seconds of no data
```
**Use when:** You want to group event bursts

## Operator Cheat Sheet

| Operator | Input | Output | Use Case |
|----------|-------|--------|----------|
| `MapOperator(f)` | value | f(value) | Transform values (scale, convert units) |
| `FilterOperator(p)` | value | value or None | Remove invalid data |
| `AggregateOperator(f, w)` | value | agg(values) when window complete | Compute statistics |
| `RateOfChangeOperator()` | value | dvalue/dt | Detect changes/spikes |
| `PipelineOperator(op1, op2, ...)` | value | chained transformation | Compose operators |

## Aggregation Functions

```python
AggregateOperator("mean", window)     # Average
AggregateOperator("sum", window)      # Total
AggregateOperator("min", window)      # Minimum
AggregateOperator("max", window)      # Maximum
AggregateOperator("count", window)    # Count
AggregateOperator("median", window)   # Median
AggregateOperator("stddev", window)   # Standard deviation
```

## Configuration

Create reusable configurations:

```python
from extensions.streaming import StreamingConfig

config = StreamingConfig(
    enabled=True,
    window_type="tumbling",
    window_size_secs=60.0,
    aggregation="mean",
)

# Validate
config.validate()  # Raises ValueError if invalid

# Serialize
config_dict = config.to_dict()
restored = StreamingConfig.from_dict(config_dict)
```

## Common Patterns

### Pattern 1: Real-time Averages
```python
MetricStream(
    TumblingWindow(60.0),
    [AggregateOperator("mean", TumblingWindow(60.0))]
)
```

### Pattern 2: Outlier Removal + Aggregation
```python
from extensions.streaming import PipelineOperator

MetricStream(
    TumblingWindow(60.0),
    [PipelineOperator(
        FilterOperator(lambda x: -1e6 < x < 1e6),  # Remove huge outliers
        AggregateOperator("mean", TumblingWindow(60.0))
    )]
)
```

### Pattern 3: Anomaly Detection
```python
# Alert on rapid changes
MetricStream(
    TumblingWindow(60.0),
    [RateOfChangeOperator()]
).add_operator(FilterOperator(lambda rate: abs(rate) > 5.0))
# Returns only rates > 5 (rapid changes)
```

### Pattern 4: Unit Conversion + Stats
```python
MetricStream(
    TumblingWindow(60.0),
    [PipelineOperator(
        MapOperator(lambda f_temp: (f_temp - 32) * 5/9),  # F to C
        AggregateOperator("mean", TumblingWindow(60.0))
    )]
)
```

## Debugging

### Check window state
```python
stream = MetricStream(window, operators)
stats = stream.get_statistics()
print(f"Window ID: {stats['window_id']}")
print(f"Values in window: {stats['window_values_count']}")
print(f"Complete: {stats['window_is_complete']}")
```

### Check intermediate values
```python
# Add a map operator to log values
stream.add_operator(MapOperator(lambda x: print(f"Value: {x}") or x))
```

### Validate configuration
```python
config = StreamingConfig(window_size_secs=-60)  # Invalid!
try:
    config.validate()
except ValueError as e:
    print(f"Error: {e}")
```

## Performance Tips

1. **Use TumblingWindow for most cases** — simplest, lowest overhead
2. **SlidingWindow memory:** Proportional to (window_size / slide_interval)
3. **Operator chains:** Each operator is O(1) except AggregateOperator
4. **Thread safety:** Use a single MetricStream, call from multiple threads safely

## Full Documentation

- **Detailed Guide:** `docs/STREAMING_PHASE3.md`
- **Implementation Details:** `STREAMING_PHASE3_IMPLEMENTATION.md`
- **Examples:** `examples/streaming_phase3_demo.py`
- **Tests:** `tests/test_streaming_phase3.py`

## Example: CPU Monitoring

```python
import time
from extensions.streaming import TumblingWindow, AggregateOperator, MetricStream

# Monitor CPU usage with 1-minute averages
stream = MetricStream(
    TumblingWindow(60.0),
    [AggregateOperator("mean", TumblingWindow(60.0))]
)

# Simulate CPU readings every 10 seconds
base_time = time.time()
cpu_readings = [45, 48, 52, 50, 49, 51, 47, 53, 49, 50, 46, 51]

for i, reading in enumerate(cpu_readings):
    result = stream.add_metric(base_time + i * 10, float(reading))
    if result is not None:
        print(f"1-minute average: {result:.1f}%")
    else:
        print(f"Reading {i+1}: {reading}%")
```

## Example: Temperature Alert on Spike

```python
from extensions.streaming import (
    RateOfChangeOperator, FilterOperator, TumblingWindow, MetricStream
)

# Alert on temperature changes > 2°C/second
stream = MetricStream(
    TumblingWindow(60.0),
    [RateOfChangeOperator()]
)

temps = [20.0, 21.0, 25.0, 40.0, 39.0]  # Rapid spike at 25->40
ts = time.time()

for i, temp in enumerate(temps):
    result = stream.add_metric(ts + i, temp)
    if result is not None and abs(result) > 2.0:
        print(f"ALERT: Temperature spike! Rate: {result:.2f}°C/s")
```

## Getting Help

1. Check `docs/STREAMING_PHASE3.md` for detailed explanations
2. Look at `examples/streaming_phase3_demo.py` for more examples
3. Review `tests/test_streaming_phase3.py` for edge cases
4. Read the docstrings: `help(TumblingWindow)`, `help(MetricStream)`, etc.
