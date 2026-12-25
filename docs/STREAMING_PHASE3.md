# Phase 3: Streaming Architecture

## Overview

Phase 3 introduces a modular streaming framework for TelegrafPy with reusable windowing strategies and composable stream operators. Built on pure Python with in-memory windowing, it provides real-time metric processing without external dependencies.

## Core Components

### 1. Windowing Strategies

All windows implement the `Window` protocol with these core methods:

```python
class Window(ABC):
    def add(self, timestamp: float, value: float) -> None:
        """Add a timestamped value to the window."""
        
    def get_values(self) -> List[float]:
        """Get all values in the window."""
        
    def is_complete(self) -> bool:
        """Check if window is complete and ready for processing."""
        
    def get_window_id(self) -> str:
        """Get unique window identifier."""
```

#### TumblingWindow

Fixed-size, non-overlapping windows. Each window is independent.

**Use case:** Periodic aggregations (e.g., 60-second metrics rollups)

```python
from extensions.streaming import TumblingWindow

# 60-second tumbling windows
window = TumblingWindow(size_secs=60.0)

window.add(timestamp=1000.0, value=42.5)
window.add(timestamp=1010.0, value=43.2)

values = window.get_values()  # [42.5, 43.2]
is_done = window.is_complete()  # True if current_time >= window_end
window_id = window.get_window_id()  # "tumbling_1000_1060"
```

**Auto-advancement:** When a value arrives outside the current window boundary, the window automatically advances:

```python
window = TumblingWindow(60.0)
window.add(1000.0, 10.0)      # Window: [1000-1060]
window.add(1100.0, 20.0)      # Window advances to [1080-1140], previous data cleared
```

#### SlidingWindow

Overlapping windows that advance at a fixed slide interval.

**Use case:** Smooth trend analysis without gaps

```python
from extensions.streaming import SlidingWindow

# 60-second window that slides every 30 seconds
# Creates overlapping windows: [0-60], [30-90], [60-120], ...
window = SlidingWindow(window_secs=60.0, slide_secs=30.0)

window.add(timestamp=1000.0, value=10.0)
window.add(timestamp=1010.0, value=15.0)
window.add(timestamp=1050.0, value=20.0)  # All retained

# Automatic cleanup: values older than (current_time - window_secs) are removed
window.add(timestamp=1080.0, value=25.0)  # Value at 1000.0 now drops out

values = window.get_values()
is_done = window.is_complete()  # True when window_secs of data has arrived
```

#### SessionWindow

Event-driven windows that close on inactivity gaps.

**Use case:** Grouping bursts of related events

```python
from extensions.streaming import SessionWindow

# Session closes if no data for 5 seconds
window = SessionWindow(gap_secs=5.0)

window.add(timestamp=1000.0, value=10.0)
window.add(timestamp=1001.0, value=20.0)
# ... gap of > 5 seconds ...
window.add(timestamp=1010.0, value=30.0)  # New session starts, previous data cleared

is_complete = window.is_complete()  # True if (current_time - last_activity) > gap_secs
```

---

### 2. Stream Operators

All operators implement the `StreamOperator` protocol:

```python
class StreamOperator(ABC):
    def process(self, value: float, ts: float) -> Optional[Tuple[float, float]]:
        """
        Transform a value. Returns (transformed_value, timestamp) or None.
        """
```

#### MapOperator

Apply a transformation function to each value.

```python
from extensions.streaming import MapOperator

# Convert Celsius to Fahrenheit
scale_op = MapOperator(lambda x: x * 9/5 + 32)

result = scale_op.process(value=20.0, ts=1000.0)
# result = (68.0, 1000.0)
```

#### FilterOperator

Keep only values matching a predicate.

```python
from extensions.streaming import FilterOperator

# Only positive values
positive_filter = FilterOperator(lambda x: x > 0)

positive_filter.process(10.0, 1000.0)   # Returns (10.0, 1000.0)
positive_filter.process(-5.0, 1001.0)   # Returns None
```

#### AggregateOperator

Aggregate windowed values and emit when window completes.

**Supported functions:** `sum`, `mean`, `min`, `max`, `count`, `median`, `stddev`

```python
from extensions.streaming import AggregateOperator, TumblingWindow

window = TumblingWindow(60.0)
agg_op = AggregateOperator(aggregation="mean", window=window)

# Add values to both operator and window
agg_op.process(10.0, 1000.0)
agg_op.process(20.0, 1010.0)
agg_op.process(30.0, 1020.0)

# Once window completes (current_time >= 1060), next call returns aggregation
# ... wait for window to complete ...
result = agg_op.process(40.0, 1061.0)
# result = (20.0, 1061.0)  # Mean of [10, 20, 30]

# Reset for next window
agg_op.reset()
```

#### RateOfChangeOperator

Compute derivatives (change per unit time).

```python
from extensions.streaming import RateOfChangeOperator

rate_op = RateOfChangeOperator()

rate_op.process(10.0, 1000.0)  # First value, returns None
result = rate_op.process(15.0, 1001.0)
# result = (5.0, 1001.0)  # (15-10)/(1001-1000) = 5.0

result = rate_op.process(12.0, 1005.0)
# result = (-0.75, 1005.0)  # (12-15)/(1005-1001) = -0.75
```

#### PipelineOperator

Chain multiple operators for composable transformations.

```python
from extensions.streaming import (
    PipelineOperator,
    FilterOperator,
    MapOperator,
    AggregateOperator,
    TumblingWindow
)

window = TumblingWindow(60.0)

# Create a pipeline: filter -> scale -> aggregate
pipeline = PipelineOperator(
    FilterOperator(lambda x: x > 0),           # Only positive
    MapOperator(lambda x: x * 1.1),            # Scale up 10%
    AggregateOperator("mean", window),         # Compute mean
)

result = pipeline.process(50.0, 1000.0)  # Returns None (window not complete)
result = pipeline.process(-10.0, 1010.0) # Returns None (filtered out)
result = pipeline.process(60.0, 1020.0)  # Returns None (window not complete)
# ... window completes ...
result = pipeline.process(55.0, 1061.0)
# result = (61.6, 1061.0)  # Mean of [50*1.1, 60*1.1] = 60/1.1 ≈ 60/1.1
```

---

### 3. MetricStream Engine

Coordinates windowing and operator composition.

```python
from extensions.streaming import (
    MetricStream,
    TumblingWindow,
    AggregateOperator,
    FilterOperator,
)

window = TumblingWindow(60.0)
stream = MetricStream(
    window=window,
    operators=[
        FilterOperator(lambda x: x > 0),
        AggregateOperator("mean", window),
    ]
)

# Process metrics
result = stream.add_metric(timestamp=1000.0, value=42.5)  # Returns None (window not complete)
result = stream.add_metric(timestamp=1010.0, value=45.0)  # Returns None

# ... when window completes ...
result = stream.add_metric(timestamp=1061.0, value=43.5)
# result = 43.75  # Mean of [42.5, 45.0]

# Get statistics
stats = stream.get_statistics()
# {
#   'processed_metrics': 3,
#   'output_metrics': 1,
#   'window_id': 'tumbling_1000_1060',
#   'window_values_count': 2,
#   'window_is_complete': True,
# }

# Add operators dynamically
stream.add_operator(MapOperator(lambda x: x * 2))

# Reset for next cycle
stream.reset_window()
```

---

### 4. StreamingConfig

Configuration dataclass for serialization and validation.

```python
from extensions.streaming import StreamingConfig

config = StreamingConfig(
    enabled=True,
    window_type="sliding",          # or "tumbling", "session"
    window_size_secs=60.0,
    slide_secs=30.0,                # Required for "sliding"
    gap_secs=5.0,                   # Required for "session"
    aggregation="mean",             # or "sum", "min", "max", "count", "median", "stddev"
    operators=["filter", "aggregate"]
)

# Validate configuration
try:
    config.validate()
except ValueError as e:
    print(f"Invalid config: {e}")

# Serialize/deserialize
config_dict = config.to_dict()
restored = StreamingConfig.from_dict(config_dict)
```

---

## Usage Examples

### Example 1: Real-time CPU Monitoring

Monitor CPU usage and compute 1-minute averages:

```python
from extensions.streaming import MetricStream, TumblingWindow, AggregateOperator

window = TumblingWindow(60.0)  # 60-second windows
stream = MetricStream(
    window=window,
    operators=[AggregateOperator("mean", window)]
)

# Simulate incoming CPU metrics
import time
base_time = time.time()

cpu_values = [45.2, 48.3, 52.1, 50.5, 49.8, 51.2, 47.9]
for i, cpu in enumerate(cpu_values):
    result = stream.add_metric(base_time + i * 10, cpu)
    if result is not None:
        print(f"1-minute CPU average: {result:.2f}%")
```

### Example 2: Anomaly Detection with Rate Thresholding

Detect rapid temperature changes:

```python
from extensions.streaming import (
    MetricStream,
    TumblingWindow,
    RateOfChangeOperator,
    FilterOperator,
    PipelineOperator,
)

# Pipeline: compute rate -> filter for rapid changes (|rate| > 5°C/s)
pipeline = PipelineOperator(
    RateOfChangeOperator(),
    FilterOperator(lambda rate: abs(rate) > 5.0),
)

stream = MetricStream(TumblingWindow(60.0), [pipeline])

# Process temperature stream
temps = [20.0, 22.0, 35.0, 34.0]  # Rapid spike from 22 to 35
ts_base = time.time()

for i, temp in enumerate(temps):
    result = stream.add_metric(ts_base + i * 1.0, temp)
    if result is not None:
        print(f"Anomaly detected! Rate of change: {result:.2f}°C/s")
```

### Example 3: Multi-stage Processing Pipeline

Combine multiple transformations:

```python
from extensions.streaming import (
    MetricStream,
    SlidingWindow,
    PipelineOperator,
    FilterOperator,
    MapOperator,
    AggregateOperator,
)

window = SlidingWindow(window_secs=300.0, slide_secs=60.0)

# Pipeline:
# 1. Filter out negative values (bad sensors)
# 2. Scale to standard units
# 3. Compute rolling average
pipeline = PipelineOperator(
    FilterOperator(lambda x: x >= 0),
    MapOperator(lambda x: x * 0.1),  # Convert to SI units
    AggregateOperator("mean", window),
)

stream = MetricStream(window, [pipeline])

# Process incoming data
raw_values = [100, -50, 95, 98, -10, 102, 97]
for i, val in enumerate(raw_values):
    result = stream.add_metric(time.time() + i * 30, val)
    if result is not None:
        print(f"Rolling average: {result:.3f}")
```

---

## Design Principles

### 1. **Pure Python, No External Dependencies**

All windowing and operators use only Python standard library. No Flink, Spark, or Kafka required.

### 2. **Composable and Functional**

Operators are stateless transformations. The `PipelineOperator` enables Unix-like piping:

```
FilterOperator | MapOperator | AggregateOperator | RateOfChangeOperator
```

### 3. **Thread-Safe**

`MetricStream` uses locks for concurrent metric addition:

```python
stream = MetricStream(window, operators)

# Safe to call from multiple threads
threads = [threading.Thread(target=lambda: stream.add_metric(ts, val)) for _ in range(10)]
```

### 4. **Window Auto-Advancement**

Windows automatically handle time progression:

- **TumblingWindow:** Auto-resets at boundaries
- **SlidingWindow:** Auto-removes old values
- **SessionWindow:** Auto-detects gaps and starts new sessions

### 5. **Type Hints Throughout**

Full static typing support for IDE autocomplete and type checking:

```python
from extensions.streaming import MetricStream

stream: MetricStream = MetricStream(window, operators)
result: Optional[float] = stream.add_metric(1000.0, 42.5)
```

---

## Performance Characteristics

| Component | Time | Space |
|-----------|------|-------|
| TumblingWindow.add() | O(1) | O(n) where n = values in window |
| SlidingWindow.add() | O(1) amortized | O(w) where w = window_size/resolution |
| SessionWindow.add() | O(n) | O(n) |
| FilterOperator.process() | O(1) | O(1) |
| MapOperator.process() | O(1) | O(1) |
| AggregateOperator.process() | O(n) | O(1) |
| RateOfChangeOperator.process() | O(1) | O(1) |
| MetricStream.add_metric() | O(k) | O(1) where k = number of operators |

---

## Thread Safety Notes

The `MetricStream` class is thread-safe for concurrent `add_metric()` calls:

```python
import threading

stream = MetricStream(window, operators)

def worker(thread_id):
    for i in range(100):
        stream.add_metric(time.time() + i * 0.01, float(thread_id * 100 + i))

threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
for t in threads:
    t.start()
for t in threads:
    t.join()

stats = stream.get_statistics()
print(f"Processed {stats['processed_metrics']} metrics from 4 threads")
```

Windows themselves are **not** thread-safe; share a single `MetricStream` instance rather than multiple threads calling the same window.

---

## Error Handling

All operators gracefully handle edge cases:

```python
# Map operator with error in function
op = MapOperator(lambda x: 1 / x)
result = op.process(0.0, 1000.0)  # Returns None (error handled)

# Filter with error in predicate
op = FilterOperator(lambda x: x.startswith("test"))
result = op.process(10.0, 1000.0)  # Returns None (error handled)

# Aggregate with empty window
result = agg_op.process(42.0, ts)  # Returns None if window has no values
```

---

## Extending the Framework

Create custom operators by implementing `StreamOperator`:

```python
from extensions.streaming import StreamOperator
from typing import Optional, Tuple

class ExponentialMovingAverageOperator(StreamOperator):
    def __init__(self, alpha: float = 0.3):
        self.alpha = alpha
        self.ema: Optional[float] = None
    
    def process(self, value: float, ts: float) -> Optional[Tuple[float, float]]:
        if self.ema is None:
            self.ema = value
        else:
            self.ema = self.alpha * value + (1 - self.alpha) * self.ema
        
        return (self.ema, ts)
```

Use in pipelines:

```python
stream = MetricStream(window, [ExponentialMovingAverageOperator(alpha=0.2)])
```

---

## Testing

Comprehensive test suite in `tests/test_streaming_phase3.py`:

```bash
pytest tests/test_streaming_phase3.py -v
```

Tests cover:

- Window initialization and behavior
- Window auto-advancement
- Operator composition
- Thread safety
- Configuration validation
- Integration scenarios (CPU monitoring, rate detection, etc.)

---

## Integration with Phase 2

The modular streaming framework complements the existing `StreamProcessor` and `StreamAggregator` classes. The new architecture:

- Provides **simpler, composable** primitives
- Enables **functional pipelines** without class hierarchies
- Maintains **backward compatibility** with legacy code
- Uses the same `Metric` class from `base.py`

You can migrate gradually from the old architecture or use both in parallel.

---

## Troubleshooting

### Window not completing

Ensure `is_complete()` logic is correct for your window type:

```python
# TumblingWindow: completes when current_time >= window.window_end
# SlidingWindow: completes when we have window_secs of data
# SessionWindow: completes when inactivity_duration >= gap_secs

# Debug:
window = TumblingWindow(60.0)
window.add(time.time(), 10.0)
print(f"Window complete: {window.is_complete()}")
print(f"Current time: {time.time()}, Window end: {window.window_end}")
```

### Pipeline filtering all values

Check filter predicate:

```python
pipeline = PipelineOperator(
    FilterOperator(lambda x: x > 0)
)

# Debug:
result = pipeline.process(10.0, 1000.0)
if result is None:
    print("Value was filtered! Check predicate.")
```

### High memory usage with SlidingWindow

Large windows or high data rates may accumulate values. Monitor with:

```python
stats = stream.get_statistics()
print(f"Values in window: {stats['window_values_count']}")
```

If too high, reduce window size or slide interval.
