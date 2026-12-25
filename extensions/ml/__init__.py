# Machine Learning Extension for TelegrafPy
# Optional ML capabilities - gracefully degraded if dependencies missing

from importlib import import_module
from importlib.util import find_spec

# Looked up, not imported: scikit-learn takes most of a second to load, and the
# agentic observer imports this package even when no ML model is configured
ML_AVAILABLE = find_spec("numpy") is not None and find_spec("sklearn") is not None

# Always importable - config and base interfaces work without ML deps
from .config import MLConfig
from .models import (
    AnomalyDetector,
    AnomalyScore,
    StatisticalDetector,
    EnsembleDetector,
)
from .forecasting import (
    Forecaster,
    ExponentialSmoothingForecaster,
)

# ML-dependent components, imported on first use (see __getattr__)
_LAZY = {
    'MLProcessor': '.base',
    'MLModel': '.base',
    'AnomalyDetectionProcessor': '.processors.anomaly_detection',
    'IsolationForestDetector': '.models',
}


def __getattr__(name):
    if ML_AVAILABLE and name in _LAZY:
        return getattr(import_module(_LAZY[name], __name__), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if ML_AVAILABLE:
    __all__ = [
        'ML_AVAILABLE',
        'MLConfig',
        'AnomalyDetector',
        'AnomalyScore',
        'StatisticalDetector',
        'IsolationForestDetector',
        'EnsembleDetector',
        'Forecaster',
        'ExponentialSmoothingForecaster',
        'MLProcessor',
        'MLModel',
        'AnomalyDetectionProcessor',
        'check_ml_dependencies',
    ]
else:
    __all__ = [
        'ML_AVAILABLE',
        'MLConfig',
        'AnomalyDetector',
        'AnomalyScore',
        'StatisticalDetector',
        'EnsembleDetector',
        'Forecaster',
        'ExponentialSmoothingForecaster',
        'check_ml_dependencies',
    ]


def check_ml_dependencies():
    """Check if ML dependencies are available."""
    missing_deps = []

    try:
        import numpy
    except ImportError:
        missing_deps.append("numpy")

    try:
        import sklearn
    except ImportError:
        missing_deps.append("scikit-learn")

    return len(missing_deps) == 0, missing_deps