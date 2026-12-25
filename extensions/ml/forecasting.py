"""
Forecasting models for time-series prediction.

Provides simple forecasting without deep learning:
- Forecaster: Base interface for forecasting
- ExponentialSmoothingForecaster: Simple exponential smoothing (no dependencies)
- ARIMAForecaster: ARIMA forecasting (requires statsmodels)
"""

import logging
from abc import ABC, abstractmethod
from typing import List, Optional, Dict, Any

logger = logging.getLogger(__name__)

# Check for optional dependencies
try:
    import numpy as np
    NUMPY_AVAILABLE = True
except ImportError:
    NUMPY_AVAILABLE = False
    np = None

try:
    from statsmodels.tsa.arima.model import ARIMA
    STATSMODELS_AVAILABLE = True
except ImportError:
    STATSMODELS_AVAILABLE = False
    ARIMA = None


class Forecaster(ABC):
    """Abstract base class for forecasters."""

    @abstractmethod
    def fit(self, historical: List[float]) -> None:
        """Train forecaster on historical data."""
        pass

    @abstractmethod
    def forecast(self, steps_ahead: int) -> List[float]:
        """Generate forecast for N steps ahead."""
        pass


class ExponentialSmoothingForecaster(Forecaster):
    """
    Simple exponential smoothing forecaster.
    No external dependencies required.
    Suitable for trending data with seasonal patterns.
    """

    def __init__(self, alpha: float = 0.3):
        """
        Initialize forecaster.

        Args:
            alpha: Smoothing parameter (0-1). Higher = more weight to recent values.
                  Default 0.3.
        """
        if not 0 <= alpha <= 1:
            raise ValueError(f"alpha must be in [0, 1], got {alpha}")

        self.alpha = alpha
        self.level: Optional[float] = None
        self.trend: Optional[float] = None
        self.min_samples = 2

    def fit(self, historical: List[float]) -> None:
        """
        Fit forecaster on historical data.

        Uses simple exponential smoothing with trend.
        """
        if len(historical) < self.min_samples:
            logger.warning(
                f"ExponentialSmoothingForecaster needs at least {self.min_samples} "
                f"samples, got {len(historical)}"
            )
            return

        try:
            values = [float(v) for v in historical]
            if not values:
                return

            # Initialize level from first value
            self.level = values[0]

            # Initialize trend from first two values
            self.trend = (values[1] - values[0]) if len(values) > 1 else 0.0

            # Apply exponential smoothing to estimate level
            for val in values[1:]:
                prev_level = self.level
                self.level = self.alpha * val + (1 - self.alpha) * (prev_level + self.trend)
                self.trend = 0.1 * (self.level - prev_level) + 0.9 * self.trend

            logger.info(
                f"ExponentialSmoothingForecaster fitted: level={self.level:.2f}, "
                f"trend={self.trend:.4f}"
            )
        except (ValueError, TypeError) as e:
            logger.error(f"Error fitting ExponentialSmoothingForecaster: {e}")

    def forecast(self, steps_ahead: int) -> List[float]:
        """
        Generate forecast for N steps ahead.

        Returns a list of predicted values with constant trend.
        """
        if self.level is None:
            logger.warning("ExponentialSmoothingForecaster not fitted")
            return []

        if steps_ahead <= 0:
            return []

        try:
            forecast = []
            current_level = self.level
            current_trend = self.trend or 0.0

            for step in range(steps_ahead):
                # Forecast = current level + trend * steps
                predicted_value = current_level + (step + 1) * current_trend
                forecast.append(float(predicted_value))

            return forecast
        except Exception as e:
            logger.error(f"Error in ExponentialSmoothingForecaster.forecast: {e}")
            return []


class ARIMAForecaster(Forecaster):
    """
    ARIMA forecaster using statsmodels.
    Provides more sophisticated forecasting with autoregressive and moving average.

    Requires: statsmodels
    Default parameters: ARIMA(1, 1, 1) for general use.
    """

    def __init__(self, order: tuple = (1, 1, 1)):
        """
        Initialize ARIMA forecaster.

        Args:
            order: ARIMA order (p, d, q).
                  p: Autoregressive order
                  d: Differencing order
                  q: Moving average order
                  Default (1, 1, 1) for general stationary series.
        """
        if not STATSMODELS_AVAILABLE:
            raise ImportError(
                "ARIMAForecaster requires statsmodels. "
                "Install with: pip install statsmodels"
            )

        if len(order) != 3:
            raise ValueError(f"order must be (p, d, q), got {order}")

        self.order = order
        self.model = None
        self.fitted_model = None
        self.min_samples = 10 + max(order)  # Need enough samples for ARIMA

    def fit(self, historical: List[float]) -> None:
        """Fit ARIMA model on historical data."""
        if len(historical) < self.min_samples:
            logger.warning(
                f"ARIMAForecaster needs at least {self.min_samples} samples "
                f"(for order {self.order}), got {len(historical)}"
            )
            return

        try:
            if not NUMPY_AVAILABLE:
                logger.error("numpy required for ARIMAForecaster")
                return

            values = np.array([float(v) for v in historical])
            self.model = ARIMA(values, order=self.order)
            self.fitted_model = self.model.fit()

            logger.info(
                f"ARIMAForecaster fitted with order {self.order}: "
                f"AIC={self.fitted_model.aic:.2f}"
            )
        except Exception as e:
            logger.error(f"Error fitting ARIMAForecaster: {e}")

    def forecast(self, steps_ahead: int) -> List[float]:
        """
        Generate forecast for N steps ahead using fitted ARIMA model.
        """
        if self.fitted_model is None:
            logger.warning("ARIMAForecaster not fitted")
            return []

        if steps_ahead <= 0:
            return []

        try:
            forecast_result = self.fitted_model.get_forecast(steps=steps_ahead)
            forecast_values = forecast_result.predicted_mean

            if NUMPY_AVAILABLE:
                return [float(v) for v in forecast_values]
            else:
                return list(forecast_values)
        except Exception as e:
            logger.error(f"Error in ARIMAForecaster.forecast: {e}")
            return []
