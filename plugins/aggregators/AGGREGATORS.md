# Aggregator Plugins Documentation

This directory contains aggregator plugins for TelegrafPy. Aggregators compute statistical operations on metrics over time windows.

## Overview

All aggregators inherit from `AggregatorPlugin` and implement the `aggregate(metrics: List[Metric], window: TimeWindow) -> List[Metric]` interface.

## Available Aggregators

### 1. PercentileAggregator

**File**: `percentile_aggregator.py`

Computes percentiles (p50, p95, p99, etc.) for numeric metrics using efficient sliding windows.

#### Features
- Percentile calculation with configurable percentiles
- Sliding window of configurable size
- Memory-efficient using sorted value lists
- Per-metric-field independent windows

#### Configuration

```python
from plugins.aggregators import PercentileAggregator

agg = PercentileAggregator(
    period=60,                    # Aggregation period (seconds)
    drop_original=False,          # Keep original metrics
    percentiles=[50, 95, 99],     # Percentiles to calculate
    window_size_secs=60,          # Sliding window size
    namepass=['cpu', 'memory'],   # Only process these metrics
    namedrop=[],                  # Skip these metrics
    fieldpass=['value'],          # Only process these fields
    fielddrop=[]                  # Skip these fields
)
```

#### Example Output

Input metrics: `cpu_usage` (values: 20.5, 30.2, 50.8, 75.1, 95.5)

Output metric:
- Name: `cpu_usage_percentiles`
- Tags: `{agg_method: "percentile", percentiles: "[50, 95, 99]"}`
- Fields:
  - `usage_p50`: 50.8
  - `usage_p95`: 75.1
  - `usage_p99`: 95.5

---

### 2. MovingAverageAggregator

**File**: `moving_average_aggregator.py`

Computes moving averages (SMA, EMA, WMA) for metrics over sliding windows.

#### Features
- Simple Moving Average (SMA): Arithmetic mean over window
- Exponential Moving Average (EMA): Time-decay weighted average
- Weighted Moving Average (WMA): Custom weighted average
- Configurable window size and weights

#### Configuration

```python
from plugins.aggregators import MovingAverageAggregator

# Simple Moving Average (SMA)
agg = MovingAverageAggregator(
    period=60,
    drop_original=False,
    method="simple",              # "simple", "exponential", or "weighted"
    window_size_secs=60,
    alpha=0.3,                    # Decay factor for EMA (0.0-1.0)
    weights=None,                 # Custom weights for WMA
)

# Exponential Moving Average (EMA)
agg = MovingAverageAggregator(
    method="exponential",
    alpha=0.3                     # Higher alpha = more recent values weighted
)

# Weighted Moving Average (WMA)
agg = MovingAverageAggregator(
    method="weighted",
    weights=[0.1, 0.3, 0.6]       # Linear weights (most recent highest)
)
```

#### Example Output

Input: throughput metrics [100, 200, 300]

**SMA Output**:
- Field: `bytes_ma_60s`: 200.0 (average)

**EMA Output**:
- Field: `bytes_ma_60s`: Exponentially decayed average

**WMA Output**:
- Field: `bytes_ma_60s`: (100*0.1 + 200*0.3 + 300*0.6) / 1.0 = 240.0

---

### 3. RateAggregator

**File**: `rate_aggregator.py`

Computes rate of change (delta and rate per second) for counter metrics.

#### Features
- Delta: Current - Previous value
- Rate per second: (Current - Previous) / time_delta_secs
- A falling value is a counter that was restarted at 0: the change is the new value. Set `allow_negative = true` for values that may fall, such as a temperature
- Per-metric-field state tracking

#### Configuration

```python
from plugins.aggregators import RateAggregator

# Rate per second (default)
agg = RateAggregator(
    period=60,
    drop_original=False,
    method="rate_per_sec",        # "delta" or "rate_per_sec"
    exclude_fields=['skip_me'],   # Fields to ignore
    namepass=['bytes_sent'],      # Only process these metrics
    namedrop=[],
    fieldpass=None,
    fielddrop=['internal_counter']
)

# Simple delta
agg = RateAggregator(
    method="delta"                # Just current - previous
)
```

#### Example Output

Input: bytes_sent counter
- T=0s: value=1000
- T=10s: value=1500

Output:
- **Delta**: `delta_total`: 500 (bytes)
- **Rate**: `rate_total`: 50 (bytes/sec)

---

### 4. WindowingAggregator

**File**: `windowing_aggregator.py`

Advanced windowing with tumbling, sliding, and session windows for aggregating metrics.

#### Features
- **Tumbling windows**: Fixed non-overlapping windows
- **Sliding windows**: Overlapping windows with configurable slide
- **Session windows**: Event-driven based on activity gaps
- Multiple aggregation methods: sum, mean, min, max, count

#### Configuration

```python
from plugins.aggregators import WindowingAggregator

# Tumbling window (60s fixed windows, non-overlapping)
agg = WindowingAggregator(
    period=60,
    drop_original=False,
    window_type="tumbling",       # "tumbling", "sliding", or "session"
    window_size_secs=60,
    aggregation="mean"            # "sum", "mean", "min", "max", "count"
)

# Sliding window (60s window, 30s slide)
agg = WindowingAggregator(
    window_type="sliding",
    window_size_secs=60,
    slide_secs=30,                # Overlap: 30s
    aggregation="sum"
)

# Session window (gap-based)
agg = WindowingAggregator(
    window_type="session",
    gap_secs=30,                  # Close window after 30s of inactivity
    aggregation="count"
)
```

#### Example Output

**Tumbling (mean)**:
Input: throughput [10, 20, 30] in one 60s window
- Field: `throughput_mean`: 20.0
- Tags: `{window_type: "tumbling", aggregation: "mean"}`

**Sliding (sum)**:
Input: requests [5, 10] at t=30s, [15] at t=60s
- Output windows at 30s and 60s boundaries
- Each window includes overlapping data

**Session (count)**:
Input: events at t=0s, t=5s, t=40s (gap > 30s)
- Window 1 (closed at t=40s): 2 events
- Window 2 (ongoing): 1 event

---

## Common Patterns

### Filtering Metrics

All aggregators support filtering by metric name and field name:

```python
agg = PercentileAggregator(
    namepass=['cpu', 'memory'],        # Only these metrics
    namedrop=['temp_cpu'],              # Exclude these
    fieldpass=['value'],                # Only these fields
    fielddrop=['internal']              # Exclude these fields
)
```

### Tagging Aggregated Metrics

All aggregators add tags to produced metrics for tracking:

```python
aggregated_metric.tags.update({
    'agg_method': 'percentile',        # Type of aggregation
    'aggregation_type': 'basicstats',  # Specific aggregator
    'aggregation_period': '60'         # Period in seconds
})
```

### Drop Original vs Keep Original

```python
# Drop original metrics (only keep aggregated)
agg = PercentileAggregator(drop_original=True)

# Keep original metrics too
agg = PercentileAggregator(drop_original=False)
```

---

## Implementation Details

### Memory Management

- **PercentileAggregator**: Uses sorted lists with bounded window
- **MovingAverageAggregator**: Maintains per-field sliding window
- **RateAggregator**: Stores only (value, timestamp) pairs per field
- **WindowingAggregator**: Stores values per window ID

### Thread Safety

All aggregators use dictionaries and should be protected with locks if used in multi-threaded contexts.

### Timestamp Handling

- Metrics timestamps are preserved from input
- Aggregated metrics use window.end_time or current_time
- Sliding windows track per-timestamp entries

### Edge Cases

All aggregators handle:
- Empty input metrics
- Non-numeric fields (skipped)
- Missing previous values (RateAggregator starts fresh)
- Large value ranges
- Negative values (for rate aggregation)

---

## Usage Examples

### CPU Percentiles

```python
from plugins.aggregators import PercentileAggregator

cpu_agg = PercentileAggregator(
    period=60,
    percentiles=[50, 90, 95, 99],
    namepass=['cpu_usage'],
    drop_original=False
)

# Process metrics through aggregator
aggregated = cpu_agg.process_metrics(input_metrics)
# Output: cpu_usage_percentiles with p50, p90, p95, p99 fields
```

### Request Rate Monitoring

```python
from plugins.aggregators import RateAggregator

rate_agg = RateAggregator(
    period=30,
    method="rate_per_sec",
    namepass=['http_requests']
)

# Process counter metrics
results = rate_agg.process_metrics(counter_metrics)
# Output: rate_http_requests with requests_per_second field
```

### Time-Series Smoothing

```python
from plugins.aggregators import MovingAverageAggregator

smoothing = MovingAverageAggregator(
    method="exponential",
    alpha=0.3,
    window_size_secs=60,
    namepass=['latency_ms']
)

# Smooth noisy latency data
smoothed = smoothing.process_metrics(latency_metrics)
# Output: latency_ms_ma with exponentially weighted average
```

### Per-Minute Rollups

```python
from plugins.aggregators import WindowingAggregator

rollup = WindowingAggregator(
    period=60,
    window_type="tumbling",
    window_size_secs=60,
    aggregation="sum"
)

# Aggregate metrics to minute boundaries
rollups = rollup.process_metrics(fine_grain_metrics)
# Output: metric_windowed with sum per minute
```

---

## Testing

Run tests:

```bash
python -m pytest tests/unit/test_aggregators.py -v
```

Test coverage includes:
- Basic aggregation calculations
- Filtering (namepass/namedrop/fieldpass/fielddrop)
- Edge cases (empty input, no previous values)
- Window management
- Tag preservation
- Output metric naming

---

## Performance Notes

- **PercentileAggregator**: O(n log n) for sorted percentile calculation
- **MovingAverageAggregator**: O(n) for SMA and WMA, O(1) for EMA
- **RateAggregator**: O(1) per metric (only stores last value)
- **WindowingAggregator**: O(n) per window emission

For high-throughput scenarios, prefer:
- RateAggregator (lowest memory footprint)
- MovingAverageAggregator with exponential method
- Windowing with minimal window count
