# Machine Learning Extension for TelegrafPy
# Optional ML capabilities - gracefully degraded if dependencies missing

try:
    import numpy as np
    import sklearn
    ML_AVAILABLE = True
except ImportError:
    ML_AVAILABLE = False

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

# Conditionally import ML-dependent components
if ML_AVAILABLE:
    from .base import MLProcessor, MLModel
    from .processors.anomaly_detection import AnomalyDetectionProcessor
    from .models import IsolationForestDetector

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