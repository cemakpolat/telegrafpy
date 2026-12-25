# ML Framework Quick Start

## Installation Check

```bash
# Check if ML dependencies are available
python3 -c "from extensions.ml import ML_AVAILABLE, check_ml_dependencies; \
print(f'ML_AVAILABLE: {ML_AVAILABLE}'); \
print(f'Dependencies: {check_ml_dependencies()}')"
```

## Basic Usage

### Anomaly Detection

```python
from extensions.ml.models import StatisticalDetector

# Create and train
detector = StatisticalDetector(sigma_threshold=3.0)
historical = [10.0, 10.5, 9.8, 10.2, 10.1, 9.9, 10.3, 10.0] * 3
detector.fit(historical)

# Predict single value
result = detector.predict(10.0)
print(f"Anomaly: {result.is_anomaly}, Score: {result.score:.2f}")

# Predict batch
results = detector.predict_batch([10.0, 100.0, 10.1])
for r in results:
    print(f"Score: {r.score:.2f}")
```

### Forecasting

```python
from extensions.ml.forecasting import ExponentialSmoothingForecaster

# Create and train
forecaster = ExponentialSmoothingForecaster(alpha=0.3)
ts_data = [100 + i * 0.5 for i in range(30)]
forecaster.fit(ts_data)

# Forecast
forecast = forecaster.forecast(steps_ahead=5)
print(f"Forecast: {forecast}")
```

### Observer Integration

```python
from extensions.ml.config import MLConfig
from extensions.agentic.observation.observer import SystemObserver

# Create config
config = MLConfig(
    enabled=True,
    model="statistical",  # or "isolation_forest", "ensemble"
    anomaly_threshold=0.7
)

# Create observer
observer = SystemObserver(pipeline, plugin_manager, ml_config=config)

# Get snapshot and detect anomalies
snapshot = observer.snapshot()
incidents = observer.detect_anomalies(snapshot)

# Check for ML detections
for incident in incidents:
    if "ml-detection" in incident.tags:
        print(f"ML Alert: {incident.description}")
        print(f"Metadata: {incident.context.get('ml_metadata')}")
```

## Configuration

```python
from extensions.ml.config import MLConfig

config = MLConfig(
    # Core settings
    enabled=True,                           # Enable ML features
    model="isolation_forest",               # or "statistical", "ensemble"
    anomaly_threshold=0.7,                  # Score threshold 0-1
    
    # Ensemble settings
    ensemble_size=3,                        # Number of detectors
    
    # Forecasting settings
    forecast_model="exponential_smoothing", # or "arima"
    forecast_steps=12,                      # Steps ahead
    
    # Detector settings
    window_size=100,                        # Training window
    contamination_ratio=0.1,                # For isolation forest
    exponential_smoothing_alpha=0.3,        # For exp smoothing
    arima_order=(1, 1, 1),                 # For ARIMA
)

# Serialize
config_dict = config.to_dict()

# Deserialize
config2 = MLConfig.from_dict(config_dict)
```

## Model Types

### Anomaly Detection

| Model | Dependencies | Speed | Accuracy | Use Case |
|-------|--------------|-------|----------|----------|
| StatisticalDetector | None | Fast | Medium | Normal distributions, real-time |
| IsolationForestDetector | sklearn | Medium | High | Complex patterns, multivariate |
| EnsembleDetector | Varies | Slow | Very High | Critical systems, robustness |

### Forecasting

| Model | Dependencies | Speed | Accuracy | Use Case |
|-------|--------------|-------|----------|----------|
| ExponentialSmoothing | None | Fast | Medium | Trending data, real-time |
| ARIMA | statsmodels | Medium | High | Stationary series |

## Common Patterns

### Using Only Statistical Detection (No ML Deps)

```python
from extensions.ml.models import StatisticalDetector
from extensions.ml.config import MLConfig

# Works without numpy/sklearn
detector = StatisticalDetector()
config = MLConfig(enabled=True)  # model="isolation_forest" will fallback
```

### Ensemble for Robustness

```python
from extensions.ml.models import StatisticalDetector, EnsembleDetector

detectors = [
    StatisticalDetector(sigma_threshold=3.0),
    StatisticalDetector(sigma_threshold=2.5),
]
ensemble = EnsembleDetector(
    detectors=detectors,
    voting_threshold=0.5  # Anomaly if >50% vote yes
)
```

### Custom Weights

```python
from extensions.ml.models import EnsembleDetector

ensemble = EnsembleDetector(
    detectors=[det1, det2, det3],
    weights={"0": 1.0, "1": 2.0, "2": 1.0},  # detector 1 has double weight
    voting_threshold=0.6
)
```

## Return Types

### AnomalyScore

```python
from extensions.ml.models import AnomalyScore

result = detector.predict(value)

# Fields
result.is_anomaly          # bool - Is value anomalous?
result.score               # float 0-1 - Anomaly confidence
result.method              # str - Detector name
result.metadata            # dict - Detection details

# Example metadata
result.metadata = {
    "z_score": 3.5,
    "mean": 10.0,
    "std": 0.5
}
```

## Error Handling

```python
from extensions.ml.models import StatisticalDetector

detector = StatisticalDetector()

try:
    # Handle insufficient data
    if len(data) < 10:
        print("Not enough data to train detector")
        return
    
    detector.fit(data)
    result = detector.predict(value)
    
    if result.is_anomaly:
        print(f"Anomaly detected! Score: {result.score}")
        
except Exception as e:
    print(f"Detection error: {e}")
    # Fall back to rule-based detection
```

## Testing

```bash
# Run full test suite
python3 tests/scripts/test_ml_framework.py

# Test specific detector
python3 -c "
from extensions.ml.models import StatisticalDetector
d = StatisticalDetector()
d.fit([10.0] * 20)
r = d.predict(10.0)
print(f'Works: {not r.is_anomaly}')"
```

## Debugging

```python
from extensions.ml import ML_AVAILABLE, check_ml_dependencies

# Check availability
print(f"ML Available: {ML_AVAILABLE}")

available, missing = check_ml_dependencies()
print(f"Missing: {missing}")

# Check detector info
if result.is_anomaly:
    print(f"Method: {result.method}")
    print(f"Score: {result.score}")
    print(f"Details: {result.metadata}")
```

## Performance Tips

1. **Use sliding window** (default 100 samples) to bound memory
2. **Batch predictions** for efficiency
3. **Statistical detector** for real-time (no training overhead)
4. **Ensemble** only when precision is critical
5. **Retrain periodically** when baseline changes

## Troubleshooting

### "Module not found"
```python
# Make sure you're in project root
import sys
sys.path.insert(0, '/Users/cemakpolat/Development/own-projects/telegrafpy')
from extensions.ml.models import StatisticalDetector
```

### "IsolationForestDetector not available"
```python
from extensions.ml import ML_AVAILABLE
if not ML_AVAILABLE:
    print("Install: pip install numpy scikit-learn")
    # Fall back to StatisticalDetector
```

### "Not enough data to train"
```python
detector.fit(data)  # Logs warning if len(data) < min_samples
# Statistical: min 10 samples
# IsolationForest: min 20 samples
```

## Advanced: Custom Detector

```python
from extensions.ml.models import AnomalyDetector, AnomalyScore

class CustomDetector(AnomalyDetector):
    def fit(self, data):
        # Your implementation
        pass
    
    def predict(self, value):
        # Your implementation
        return AnomalyScore(
            is_anomaly=False,
            score=0.5,
            method="custom",
            metadata={}
        )
    
    def predict_batch(self, values):
        return [self.predict(v) for v in values]

# Use with ensemble
from extensions.ml.models import EnsembleDetector
custom = CustomDetector()
ensemble = EnsembleDetector(detectors=[custom])
```

## Resources

- Usage Guide: `extensions/ml/USAGE.md`
- Implementation Details: `ML_FRAMEWORK_IMPLEMENTATION.md`
- Full Tests: `test_ml_framework.py`
- API Reference: Docstrings in source files

---

**Version**: Phase 2, TelegrafPy ML Framework  
**Last Updated**: 2026-06-21
