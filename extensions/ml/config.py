"""
Configuration for ML framework.
"""

from dataclasses import dataclass, field
from typing import Dict, Any


@dataclass
class MLConfig:
    """
    Configuration for ML-powered anomaly detection and forecasting.

    Attributes:
        enabled: Whether to enable ML features. Default False.
        model: Anomaly detection model type.
                Options: "isolation_forest", "statistical", "ensemble"
                Default: "isolation_forest"
        anomaly_threshold: Score threshold for marking anomalies (0-1).
                          Default: 0.7 (70% confidence)
        ensemble_size: Number of detectors in ensemble mode. Default: 3
        forecast_model: Time-series forecasting model.
                       Options: "exponential_smoothing", "arima"
                       Default: "exponential_smoothing"
        forecast_steps: Number of steps to forecast ahead. Default: 12
        window_size: Size of rolling window for training detectors.
                    Default: 100 (keep last 100 data points)
        contamination_ratio: Expected proportion of anomalies for isolation forest.
                            Default: 0.1 (10%)
        exponential_smoothing_alpha: Smoothing parameter for exponential smoothing.
                                     Default: 0.3
        arima_order: ARIMA order (p, d, q). Default: (1, 1, 1)
    """
    enabled: bool = False
    model: str = "isolation_forest"
    anomaly_threshold: float = 0.7
    ensemble_size: int = 3
    forecast_model: str = "exponential_smoothing"
    forecast_steps: int = 12
    window_size: int = 100
    contamination_ratio: float = 0.1
    exponential_smoothing_alpha: float = 0.3
    arima_order: tuple = field(default_factory=lambda: (1, 1, 1))
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Convert config to dictionary."""
        return {
            "enabled": self.enabled,
            "model": self.model,
            "anomaly_threshold": self.anomaly_threshold,
            "ensemble_size": self.ensemble_size,
            "forecast_model": self.forecast_model,
            "forecast_steps": self.forecast_steps,
            "window_size": self.window_size,
            "contamination_ratio": self.contamination_ratio,
            "exponential_smoothing_alpha": self.exponential_smoothing_alpha,
            "arima_order": self.arima_order,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MLConfig":
        """Create config from dictionary."""
        return cls(
            enabled=data.get("enabled", False),
            model=data.get("model", "isolation_forest"),
            anomaly_threshold=data.get("anomaly_threshold", 0.7),
            ensemble_size=data.get("ensemble_size", 3),
            forecast_model=data.get("forecast_model", "exponential_smoothing"),
            forecast_steps=data.get("forecast_steps", 12),
            window_size=data.get("window_size", 100),
            contamination_ratio=data.get("contamination_ratio", 0.1),
            exponential_smoothing_alpha=data.get("exponential_smoothing_alpha", 0.3),
            arima_order=tuple(data.get("arima_order", (1, 1, 1))),
            metadata=data.get("metadata", {}),
        )
