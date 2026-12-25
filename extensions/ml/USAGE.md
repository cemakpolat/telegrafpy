# ML Framework Usage Guide

The ML framework provides modular anomaly detection and forecasting for TelegrafPy's agentic layer.

## Quick Start

### Anomaly Detection

```python
from extensions.ml.models import StatisticalDetector

# Create detector
detector = StatisticalDetector(sigma_threshold=3.0)

# Train on historical data
historical_data = [10.0, 10.5, 9.8, 10.2, 10.1, 9.9, 10.3, 10.0]
detector.fit(historical_data)

# Predict single value
result = detector.predict(10.0)
print(f"Is anomaly: {result.is_anomaly}")
print(f"Anomaly score: {result.score}")  # 0-1, higher = more anomalous

# Batch prediction
results = detector.predict_batch([10.0, 10.1, 100.0])
for r in results:
    print(f"Score: {r.score:.2f}, Anomaly: {r.is_anomaly}")
```

### Forecasting

```python
from extensions.ml.forecasting import ExponentialSmoothingForecaster

# Create forecaster
forecaster = ExponentialSmoothingForecaster(alpha=0.3)

# Train on time-series data
ts_data = [100, 101, 102, 103, 105, 104, 106, 107]
forecaster.fit(ts_data)

# Forecast ahead
future_values = forecaster.forecast(steps_ahead=5)
print(f"Forecast: {future_values}")
```

## Detectors

### StatisticalDetector
Simple 3-sigma anomaly detection using mean and standard deviation.

**Pros:**
- No ML dependencies
- Fast and interpretable
- Works with small datasets

**Cons:**
- Assumes normal distribution
- Less sensitive to complex patterns

```python
from extensions.ml.models import StatisticalDetector

detector = StatisticalDetector(sigma_threshold=3.0)  # 99.7% confidence
detector.fit(historical_data)
result = detector.predict(value)
```

### IsolationForestDetector
Scikit-learn's isolation forest for complex anomaly patterns.

**Pros:**
- Handles non-normal distributions
- Detects multivariate anomalies
- Good for high-dimensional data

**Cons:**
- Requires scikit-learn
- Needs more training data
- Slower inference

```python
from extensions.ml.models import IsolationForestDetector

detector = IsolationForestDetector(contamination=0.1)  # 10% anomalies
detector.fit(historical_data)
result = detector.predict(value)
```

### EnsembleDetector
Combines multiple detectors via voting.

**Pros:**
- Robust to individual detector failures
- Can combine different detection approaches
- Weighted voting support

**Cons:**
- More complex configuration
- Slower (runs all detectors)

```python
from extensions.ml.models import EnsembleDetector, StatisticalDetector

detectors = [
    StatisticalDetector(sigma_threshold=3.0),
    StatisticalDetector(sigma_threshold=2.5),
]
ensemble = EnsembleDetector(
    detectors=detectors,
    voting_threshold=0.5,  # Anomaly if >50% vote yes
)
ensemble.fit(historical_data)
result = ensemble.predict(value)
```

## Forecasters

### ExponentialSmoothingForecaster
Simple exponential smoothing (no dependencies).

**Best for:**
- Trending data
- Real-time forecasting
- Systems without statsmodels

```python
from extensions.ml.forecasting import ExponentialSmoothingForecaster

forecaster = ExponentialSmoothingForecaster(alpha=0.3)
forecaster.fit(historical_data)
forecast = forecaster.forecast(steps_ahead=12)
```

### ARIMAForecaster
ARIMA(p, d, q) forecasting (requires statsmodels).

**Best for:**
- Stationary or difference-stationary series
- When you need confidence intervals
- More sophisticated forecasting

```python
from extensions.ml.forecasting import ARIMAForecaster

forecaster = ARIMAForecaster(order=(1, 1, 1))
forecaster.fit(historical_data)
forecast = forecaster.forecast(steps_ahead=12)
```

## Configuration

```python
from extensions.ml.config import MLConfig

config = MLConfig(
    enabled=True,
    model="isolation_forest",        # Detector type
    anomaly_threshold=0.7,            # Anomaly score threshold
    ensemble_size=3,                  # For ensemble mode
    forecast_model="exponential_smoothing",
    forecast_steps=12,                # Forecast horizon
    window_size=100,                  # Training window
    contamination_ratio=0.1,          # For isolation forest
    exponential_smoothing_alpha=0.3,  # For exp smoothing
    arima_order=(1, 1, 1),           # For ARIMA
)

# Serialize
config_dict = config.to_dict()

# Deserialize
config2 = MLConfig.from_dict(config_dict)
```

## Observer Integration

ML-based anomaly detection is integrated into the SystemObserver:

```python
from extensions.agentic.observation.observer import SystemObserver
from extensions.ml.config import MLConfig

ml_config = MLConfig(enabled=True, model="statistical")
observer = SystemObserver(
    pipeline,
    plugin_manager,
    history_len=60,
    ml_config=ml_config,
)

# Snapshots automatically include ML detections
snapshot = observer.snapshot()
incidents = observer.detect_anomalies(snapshot)
```

Incidents from ML detection include:
- `source="ml"` tag
- `ml_metadata` with detector details
- Normalized anomaly scores (0-1)

## Graceful Degradation

The framework gracefully handles missing ML dependencies:

```python
from extensions.ml import ML_AVAILABLE

if ML_AVAILABLE:
    # Use IsolationForestDetector
else:
    # Fall back to StatisticalDetector
```

All config and statistical detectors work without sklearn:

```python
from extensions.ml.models import StatisticalDetector, AnomalyScore
from extensions.ml.config import MLConfig

# These always work
detector = StatisticalDetector()
config = MLConfig()
```

## Return Types

### AnomalyScore
```python
@dataclass
class AnomalyScore:
    is_anomaly: bool         # True if value is anomalous
    score: float             # 0-1, higher = more anomalous
    method: str              # Detector name
    metadata: Dict[str, Any] # Detection details
```

## Best Practices

1. **Fit on representative data**: Train on at least 20-30 samples that represent normal behavior.

2. **Use ensemble for critical systems**: Combine multiple detectors for robustness.

3. **Choose threshold carefully**: Higher threshold (0.8+) = fewer false positives but might miss real anomalies.

4. **Monitor detector performance**: Log anomaly rates and false positive rates.

5. **Retrain periodically**: Update detectors when baseline behavior changes.

6. **Handle edge cases**: Check for empty data, NaN, or infinite values before fitting.

## Error Handling

```python
try:
    detector.fit(data)
    result = detector.predict(value)
    
    if result.is_anomaly:
        print(f"Anomaly detected: {result.metadata}")
except Exception as e:
    logger.error(f"Detection error: {e}")
    # Fall back to rule-based detection
```

## Examples

See `test_ml_framework.py` for comprehensive examples including:
- All detector types
- All forecaster types
- Observer integration
- Config serialization
- Graceful degradation
