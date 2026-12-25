# ML Framework Implementation for TelegrafPy Phase 2

## Overview

Implemented a modular ML framework for the agentic layer providing anomaly detection and forecasting capabilities. The framework follows SOLID principles with graceful degradation when ML dependencies are unavailable.

## Architecture

```
extensions/ml/
├── __init__.py           # Module entry point, exports all components
├── config.py            # MLConfig dataclass for configuration
├── models.py            # Anomaly detection implementations
├── forecasting.py       # Time-series forecasting implementations
├── USAGE.md            # Usage guide and examples
└── [existing files]
    ├── base.py         # MLModel and MLProcessor base classes
    └── processors/     # Processor implementations
```

## Components Implemented

### 1. Configuration (`extensions/ml/config.py`)

**MLConfig** dataclass provides centralized configuration:
- `enabled`: Enable/disable ML features
- `model`: Detector type (isolation_forest, statistical, ensemble)
- `anomaly_threshold`: Score threshold for anomalies (0-1)
- `ensemble_size`: Number of detectors in ensemble
- `forecast_model`: Forecaster type (exponential_smoothing, arima)
- `forecast_steps`: Forecast horizon
- `window_size`: Training window size
- `contamination_ratio`: For isolation forest
- `exponential_smoothing_alpha`: Smoothing parameter
- `arima_order`: ARIMA (p, d, q) parameters

**Methods:**
- `to_dict()`: Serialize to dictionary
- `from_dict()`: Deserialize from dictionary

### 2. Anomaly Detection Models (`extensions/ml/models.py`)

#### AnomalyScore (Return Type)
```python
@dataclass
class AnomalyScore:
    is_anomaly: bool        # True if anomalous
    score: float            # 0-1 normalized score
    method: str             # Detector name
    metadata: Dict[str, Any]  # Detection details
```

#### AnomalyDetector (Protocol)
Abstract base class defining detector interface:
- `fit(data: List[float]) -> None`: Train on historical data
- `predict(value: float) -> AnomalyScore`: Single value detection
- `predict_batch(values: List[float]) -> List[AnomalyScore]`: Batch detection

#### StatisticalDetector
Simple 3-sigma anomaly detection.

**Features:**
- No ML dependencies
- Uses mean and standard deviation
- Threshold configurable (default 3.0 σ)
- Interprets z-score and normalizes to 0-1

**Usage:**
```python
detector = StatisticalDetector(sigma_threshold=3.0)
detector.fit(historical_data)
result = detector.predict(value)
```

#### IsolationForestDetector
Scikit-learn isolation forest implementation.

**Features:**
- Requires numpy and sklearn
- Handles non-normal distributions
- Good for complex multivariate patterns
- Contamination ratio configurable (default 0.1)

**Usage:**
```python
detector = IsolationForestDetector(contamination=0.1)
detector.fit(historical_data)
result = detector.predict(value)
```

#### EnsembleDetector
Combines multiple detectors via voting.

**Features:**
- Majority voting by default
- Weighted voting support
- Configurable voting threshold (default 0.5)
- Returns average score across detectors

**Usage:**
```python
detectors = [StatisticalDetector(), IsolationForestDetector()]
ensemble = EnsembleDetector(detectors=detectors)
ensemble.fit(historical_data)
result = ensemble.predict(value)
```

### 3. Forecasting Models (`extensions/ml/forecasting.py`)

#### Forecaster (Protocol)
Abstract base class:
- `fit(historical: List[float]) -> None`: Train on time-series data
- `forecast(steps_ahead: int) -> List[float]`: Generate forecast

#### ExponentialSmoothingForecaster
Simple exponential smoothing with trend.

**Features:**
- No external dependencies
- Smoothing parameter alpha (0-1, default 0.3)
- Maintains level and trend
- Fast inference

**Usage:**
```python
forecaster = ExponentialSmoothingForecaster(alpha=0.3)
forecaster.fit(historical_data)
forecast = forecaster.forecast(steps_ahead=12)
```

#### ARIMAForecaster
ARIMA(p, d, q) forecasting using statsmodels.

**Features:**
- Requires statsmodels
- Default order (1, 1, 1) for general use
- Handles autoregressive and moving average patterns
- Returns point forecasts

**Usage:**
```python
forecaster = ARIMAForecaster(order=(1, 1, 1))
forecaster.fit(historical_data)
forecast = forecaster.forecast(steps_ahead=12)
```

### 4. Observer Integration (`extensions/agentic/observation/observer.py`)

Enhanced SystemObserver with optional ML-based anomaly detection.

**New Features:**
- `ml_config` parameter in `__init__()`
- Automatic detector initialization (isolation_forest, statistical, ensemble)
- `_throughput_history`: Sliding window for detector training
- `_error_rate_history`: Separate history for error rate anomalies
- `_check_ml_anomalies()`: ML detection method

**Behavior:**
1. Trains detector on 20+ historical values (sliding window)
2. Detects throughput anomalies using configured detector
3. Detects error rate anomalies using statistical detector
4. Returns incidents with `tags=["ml-detection"]` and `ml_metadata`
5. Gracefully skips ML if `ML_AVAILABLE=False` or `ml_config.enabled=False`

**Integration:**
```python
from extensions.ml.config import MLConfig
from extensions.agentic.observation.observer import SystemObserver

ml_config = MLConfig(enabled=True, model="statistical")
observer = SystemObserver(
    pipeline,
    plugin_manager,
    ml_config=ml_config,
)

snapshot = observer.snapshot()
incidents = observer.detect_anomalies(snapshot)  # Includes ML detections
```

### 5. Module Exports (`extensions/ml/__init__.py`)

**Always Available:**
- `MLConfig`
- `AnomalyDetector`
- `AnomalyScore`
- `StatisticalDetector`
- `EnsembleDetector`
- `Forecaster`
- `ExponentialSmoothingForecaster`
- `check_ml_dependencies()`

**Conditional (ML_AVAILABLE):**
- `IsolationForestDetector`
- `MLProcessor`
- `MLModel`
- `AnomalyDetectionProcessor`

## Graceful Degradation

The framework provides seamless fallback when ML dependencies are missing:

1. **Check availability:**
   ```python
   from extensions.ml import ML_AVAILABLE
   if ML_AVAILABLE:
       # Use IsolationForestDetector
   else:
       # Use StatisticalDetector
   ```

2. **Automatic fallback in observer:**
   ```python
   # Works with or without sklearn
   observer = SystemObserver(..., ml_config=MLConfig(enabled=True))
   ```

3. **All imports succeed:**
   ```python
   # These work even if sklearn is not installed
   from extensions.ml.config import MLConfig
   from extensions.ml.models import StatisticalDetector
   from extensions.ml.forecasting import ExponentialSmoothingForecaster
   ```

## Key Design Decisions

### 1. Protocol-Based Interfaces
Used abstract base classes (ABC) instead of Protocol types for better IDE support and explicit interface definition.

### 2. Normalized Scores (0-1)
All detectors return normalized anomaly scores (0-1) for consistent thresholding across different detection methods.

### 3. Metadata Rich Returns
AnomalyScore includes method name and detector-specific metadata for debugging and analysis.

### 4. Ensemble by Default
EnsembleDetector creates a sensible default combining statistical and isolation forest (if available).

### 5. No Required Dependencies
StatisticalDetector, ExponentialSmoothingForecaster, and MLConfig require only standard library, ensuring core functionality works everywhere.

### 6. Sliding Windows
Observer maintains rolling windows for training detectors on recent data, enabling adaptation to changing baselines.

### 7. Separate Detection Channels
Different metrics (throughput, error_rate) use independent detectors/histories for better anomaly isolation.

## Testing

Comprehensive test suite in `test_ml_framework.py`:

1. **Config module**: Serialization round-trip
2. **Anomaly detectors**: All three detector types
3. **Forecasters**: Exponential smoothing and ARIMA
4. **Observer integration**: Snapshot and incident generation
5. **Graceful degradation**: Works without sklearn
6. **Type consistency**: AnomalyScore structure

**Run tests:**
```bash
python3 tests/scripts/test_ml_framework.py
```

## Files Modified/Created

### New Files
- `extensions/ml/models.py` - Anomaly detection implementations
- `extensions/ml/forecasting.py` - Forecasting implementations
- `extensions/ml/config.py` - Configuration dataclass
- `extensions/ml/USAGE.md` - Usage guide
- `test_ml_framework.py` - Comprehensive test suite

### Modified Files
- `extensions/ml/__init__.py` - Updated exports, added graceful degradation
- `extensions/agentic/observation/observer.py` - Added ML detector integration

## Usage Examples

### Basic Anomaly Detection
```python
from extensions.ml.models import StatisticalDetector

detector = StatisticalDetector()
detector.fit([10, 10.5, 9.8, 10.2, 10.1, 9.9, 10.3, 10.0] * 3)
result = detector.predict(10.0)
print(f"Anomaly: {result.is_anomaly}, Score: {result.score}")
```

### Forecasting
```python
from extensions.ml.forecasting import ExponentialSmoothingForecaster

forecaster = ExponentialSmoothingForecaster(alpha=0.3)
forecaster.fit([100 + i * 0.5 for i in range(30)])
forecast = forecaster.forecast(steps_ahead=5)
```

### Observer with ML
```python
from extensions.ml.config import MLConfig
from extensions.agentic.observation.observer import SystemObserver

config = MLConfig(enabled=True, model="ensemble")
observer = SystemObserver(pipeline, manager, ml_config=config)
incidents = observer.detect_anomalies(observer.snapshot())
```

## Future Extensions

1. **Deep Learning Models**: LSTM/Transformer-based anomaly detection
2. **Streaming Algorithms**: Online learning without storing full history
3. **Clustering**: Unsupervised grouping of similar anomalies
4. **Explainability**: SHAP values and feature importance
5. **Adaptive Thresholds**: Dynamic threshold based on confidence
6. **Model Persistence**: Save/load trained detectors
7. **Performance Monitoring**: Track detector accuracy over time

## Compliance

✓ Graceful degradation - works without sklearn  
✓ Modular design - independent components  
✓ Type hints throughout - fully typed  
✓ SOLID principles - single responsibility, DI  
✓ No breaking changes - optional layer  
✓ Real implementations - not stubs  
✓ Protocol-based interfaces - extensible  
✓ Comprehensive testing - test suite included  
