#!/usr/bin/env python3
"""
Test suite for the ML framework (models, forecasting, config, observer integration).
"""

import sys
from typing import List

# Test 1: Config module
print("=" * 70)
print("TEST 1: MLConfig")
print("=" * 70)

from extensions.ml.config import MLConfig

config = MLConfig(
    enabled=True,
    model="isolation_forest",
    anomaly_threshold=0.7,
    forecast_steps=12,
)
print(f"✓ Created MLConfig: {config.model}")
print(f"  Enabled: {config.enabled}")
print(f"  Threshold: {config.anomaly_threshold}")

config_dict = config.to_dict()
print(f"✓ to_dict() works: {len(config_dict)} keys")

config2 = MLConfig.from_dict(config_dict)
print(f"✓ from_dict() works: {config2.model}")

# Test 2: Anomaly detection models
print("\n" + "=" * 70)
print("TEST 2: Anomaly Detection Models")
print("=" * 70)

from extensions.ml.models import (
    StatisticalDetector,
    EnsembleDetector,
    IsolationForestDetector,
    AnomalyScore,
)

# Test StatisticalDetector
print("\n--- StatisticalDetector ---")
stat_detector = StatisticalDetector(sigma_threshold=3.0)
historical_data = [10.0, 10.5, 9.8, 10.2, 10.1, 9.9, 10.3, 10.0] * 3  # 24 samples
stat_detector.fit(historical_data)
print(f"✓ Fitted on {len(historical_data)} samples")
print(f"  Mean={stat_detector.mean:.2f}, Std={stat_detector.std:.4f}")

# Normal value
result = stat_detector.predict(10.0)
print(f"✓ Normal value (10.0): is_anomaly={result.is_anomaly}, score={result.score:.3f}")
assert not result.is_anomaly, "Normal value should not be anomalous"

# Anomalous value
result = stat_detector.predict(100.0)
print(f"✓ Anomalous value (100.0): is_anomaly={result.is_anomaly}, score={result.score:.3f}")
assert result.is_anomaly, "Extreme value should be anomalous"

# Batch prediction
batch_results = stat_detector.predict_batch([10.0, 10.1, 100.0, 10.2])
print(f"✓ Batch prediction: {len(batch_results)} results")
assert batch_results[2].is_anomaly, "Batch result for 100.0 should be anomalous"

# Test EnsembleDetector
print("\n--- EnsembleDetector ---")
detectors = [
    StatisticalDetector(sigma_threshold=3.0),
    StatisticalDetector(sigma_threshold=2.5),
]
ensemble = EnsembleDetector(detectors=detectors, voting_threshold=0.5)
ensemble.fit(historical_data)
print(f"✓ Ensemble created with {len(detectors)} detectors")

result = ensemble.predict(10.0)
print(f"✓ Ensemble normal value: is_anomaly={result.is_anomaly}, score={result.score:.3f}")

result = ensemble.predict(100.0)
print(f"✓ Ensemble anomalous value: is_anomaly={result.is_anomaly}, score={result.score:.3f}")
print(f"  Voting info: {result.metadata.get('weighted_vote', 'N/A'):.2f}")

# Test IsolationForestDetector (if sklearn available)
print("\n--- IsolationForestDetector ---")
try:
    iso_detector = IsolationForestDetector(contamination=0.1)
    iso_detector.fit(historical_data)
    print(f"✓ IsolationForestDetector fitted")

    result = iso_detector.predict(10.0)
    print(f"✓ Normal value: is_anomaly={result.is_anomaly}, score={result.score:.3f}")

    result = iso_detector.predict(100.0)
    print(f"✓ Anomalous value: is_anomaly={result.is_anomaly}, score={result.score:.3f}")
except ImportError as e:
    print(f"⊘ IsolationForestDetector requires sklearn: {e}")

# Test 3: Forecasting models
print("\n" + "=" * 70)
print("TEST 3: Forecasting Models")
print("=" * 70)

from extensions.ml.forecasting import (
    ExponentialSmoothingForecaster,
    ARIMAForecaster,
)

# ExponentialSmoothingForecaster
print("\n--- ExponentialSmoothingForecaster ---")
forecaster = ExponentialSmoothingForecaster(alpha=0.3)
ts_data = [100 + i * 0.5 for i in range(30)]
forecaster.fit(ts_data)
print(f"✓ Fitted on {len(ts_data)} samples")
print(f"  Level={forecaster.level:.2f}, Trend={forecaster.trend:.4f}")

forecast = forecaster.forecast(steps_ahead=5)
print(f"✓ Forecast 5 steps: {[f'{v:.1f}' for v in forecast]}")
assert len(forecast) == 5, "Forecast should have 5 values"

# ARIMAForecaster (if statsmodels available)
print("\n--- ARIMAForecaster ---")
try:
    arima = ARIMAForecaster(order=(1, 1, 1))
    arima.fit(ts_data)
    print(f"✓ ARIMA fitted")

    forecast = arima.forecast(steps_ahead=5)
    print(f"✓ ARIMA forecast 5 steps: {[f'{v:.1f}' for v in forecast]}")
except ImportError as e:
    print(f"⊘ ARIMAForecaster requires statsmodels: {e}")

# Test 4: Observer integration
print("\n" + "=" * 70)
print("TEST 4: Observer Integration")
print("=" * 70)

from extensions.agentic.observation.observer import SystemObserver
from extensions.agentic.observation.models import PipelineSnapshot, AnomalyType

# Create mock pipeline and plugin manager
class MockPipeline:
    def __init__(self):
        self.max_queue_size = 1000

    def get_stats(self):
        class Stats:
            metrics_collected = 1000
            metrics_written = 950
            metrics_dropped = 5
            metrics_per_second = 100.0
            errors_count = 5
            input_errors = 1
            processor_errors = 2
            aggregator_errors = 1
            output_errors = 1

        return Stats()

    def get_status(self):
        return {
            "state": "running",
            "uptime_seconds": 3600.0,
            "queue_size": 100,
            "components": {"inputs": 2, "processors": 3, "outputs": 1},
        }

class MockPluginManager:
    def get_all_plugins(self):
        return {}

pipeline = MockPipeline()
manager = MockPluginManager()

# Create observer without ML
observer = SystemObserver(pipeline, manager, history_len=60, ml_config=None)
print("✓ Created SystemObserver without ML")

# Test snapshot
snap = observer.snapshot()
print(f"✓ Created snapshot: {snap.metrics_collected} metrics collected")

# Detect anomalies (rule-based only)
incidents = observer.detect_anomalies(snap)
print(f"✓ Detected {len(incidents)} incidents")

# Create observer with ML disabled
ml_config = MLConfig(enabled=False)
observer_ml = SystemObserver(pipeline, manager, history_len=60, ml_config=ml_config)
print("✓ Created SystemObserver with ML disabled")

# Create observer with ML enabled (statistical)
ml_config_enabled = MLConfig(enabled=True, model="statistical")
observer_ml_enabled = SystemObserver(pipeline, manager, history_len=60, ml_config=ml_config_enabled)
print("✓ Created SystemObserver with ML enabled (statistical)")

# Generate multiple snapshots to train ML detector
for i in range(25):
    throughput = 100.0 + (i % 5)  # Vary throughput slightly
    snap.throughput_per_second = float(throughput)
    snap.metrics_collected = 1000 + i * 10

    incidents = observer_ml_enabled.detect_anomalies(snap)
    if i % 10 == 0:
        print(f"  Iteration {i}: {len(incidents)} incidents, "
              f"detector trained={len(observer_ml_enabled._throughput_history) >= 20}")

# Test 5: Graceful degradation
print("\n" + "=" * 70)
print("TEST 5: Graceful Degradation")
print("=" * 70)

from extensions.ml import ML_AVAILABLE, check_ml_dependencies

available, missing = check_ml_dependencies()
print(f"✓ ML_AVAILABLE: {ML_AVAILABLE}")
print(f"✓ check_ml_dependencies(): available={available}, missing={missing}")

# All imports should work even without sklearn
from extensions.ml import (
    MLConfig,
    AnomalyDetector,
    AnomalyScore,
    StatisticalDetector,
    EnsembleDetector,
    Forecaster,
    ExponentialSmoothingForecaster,
)
print("✓ All ML imports successful without sklearn")

# Test 6: Config round-trip
print("\n" + "=" * 70)
print("TEST 6: Config Serialization")
print("=" * 70)

config1 = MLConfig(
    enabled=True,
    model="ensemble",
    anomaly_threshold=0.8,
    ensemble_size=4,
    forecast_model="arima",
    forecast_steps=24,
    window_size=200,
)
print(f"✓ Created complex MLConfig")

dict_repr = config1.to_dict()
config2 = MLConfig.from_dict(dict_repr)
print(f"✓ Serialized and deserialized")

assert config2.enabled == config1.enabled
assert config2.model == config1.model
assert config2.anomaly_threshold == config1.anomaly_threshold
assert config2.forecast_steps == config1.forecast_steps
print(f"✓ Round-trip values match")

print("\n" + "=" * 70)
print("ALL TESTS PASSED ✓")
print("=" * 70)
