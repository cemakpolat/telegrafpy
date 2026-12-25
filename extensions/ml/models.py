"""
Machine learning models for anomaly detection and forecasting.

Provides protocol-based interfaces and concrete implementations:
- AnomalyDetector: Base interface for anomaly detection
- IsolationForestDetector: Uses sklearn isolation forest
- StatisticalDetector: Simple 3-sigma statistical anomaly detection
- EnsembleDetector: Ensemble voting of multiple detectors
"""

import logging
from importlib.util import find_spec
from abc import ABC, abstractmethod
from typing import List, Tuple, Optional, Dict, Any
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# Check for ML dependencies
try:
    import numpy as np
    # scikit-learn is slow to load, so IsolationForestDetector imports it when created
    ML_DEPS_AVAILABLE = find_spec("sklearn") is not None
except ImportError:
    ML_DEPS_AVAILABLE = False
    np = None


@dataclass
class AnomalyScore:
    """Result of anomaly detection."""
    is_anomaly: bool
    score: float  # Normalized 0-1, higher = more anomalous
    method: str = "unknown"
    metadata: Dict[str, Any] = None

    def __post_init__(self):
        if self.metadata is None:
            self.metadata = {}


class AnomalyDetector(ABC):
    """Abstract base class for anomaly detectors."""

    @abstractmethod
    def fit(self, data: List[float]) -> None:
        """Train the detector on historical data."""
        pass

    @abstractmethod
    def predict(self, value: float) -> AnomalyScore:
        """Detect if a single value is anomalous."""
        pass

    @abstractmethod
    def predict_batch(self, values: List[float]) -> List[AnomalyScore]:
        """Detect anomalies in a batch of values."""
        pass


class StatisticalDetector(AnomalyDetector):
    """
    Simple statistical anomaly detector using 3-sigma rule.
    No ML dependencies required.
    """

    def __init__(self, sigma_threshold: float = 3.0):
        """
        Initialize detector.

        Args:
            sigma_threshold: Number of standard deviations for anomaly threshold.
                           Default 3.0 (99.7% of normal data).
        """
        self.sigma_threshold = sigma_threshold
        self.mean: Optional[float] = None
        self.std: Optional[float] = None
        self.min_samples = 10

    def fit(self, data: List[float]) -> None:
        """Fit detector on historical data."""
        if len(data) < self.min_samples:
            logger.warning(
                f"StatisticalDetector needs at least {self.min_samples} samples, "
                f"got {len(data)}"
            )
            return

        try:
            values = [float(v) for v in data]
            if not values:
                return

            self.mean = sum(values) / len(values)
            variance = sum((x - self.mean) ** 2 for x in values) / len(values)
            self.std = variance ** 0.5

            if self.std is not None and self.std > 0:
                logger.info(
                    f"StatisticalDetector fitted: mean={self.mean:.2f}, "
                    f"std={self.std:.4f}"
                )
        except (ValueError, TypeError) as e:
            logger.error(f"Error fitting StatisticalDetector: {e}")

    def predict(self, value: float) -> AnomalyScore:
        """Predict if value is anomalous using z-score."""
        if self.mean is None or self.std is None or self.std == 0:
            return AnomalyScore(
                is_anomaly=False,
                score=0.0,
                method="statistical",
                metadata={"reason": "detector_not_fitted"}
            )

        try:
            z_score = abs((float(value) - self.mean) / self.std)
            is_anomaly = z_score > self.sigma_threshold
            # Normalize z-score to 0-1, cap at 1.0
            normalized_score = min(1.0, z_score / (self.sigma_threshold * 2))

            return AnomalyScore(
                is_anomaly=is_anomaly,
                score=normalized_score,
                method="statistical",
                metadata={
                    "z_score": float(z_score),
                    "mean": float(self.mean),
                    "std": float(self.std)
                }
            )
        except (ValueError, TypeError) as e:
            logger.error(f"Error in StatisticalDetector.predict: {e}")
            return AnomalyScore(
                is_anomaly=False,
                score=0.0,
                method="statistical",
                metadata={"error": str(e)}
            )

    def predict_batch(self, values: List[float]) -> List[AnomalyScore]:
        """Predict anomalies for batch of values."""
        return [self.predict(v) for v in values]


class IsolationForestDetector(AnomalyDetector):
    """
    Anomaly detector using scikit-learn's IsolationForest.
    Requires: numpy, scikit-learn
    """

    def __init__(self, contamination: float = 0.1, random_state: int = 42):
        """
        Initialize detector.

        Args:
            contamination: Expected proportion of anomalies (0.0-0.5).
                          Default 0.1 (10%).
            random_state: Random seed for reproducibility.
        """
        if not ML_DEPS_AVAILABLE:
            raise ImportError(
                "IsolationForestDetector requires numpy and scikit-learn. "
                "Install with: pip install numpy scikit-learn"
            )

        self.contamination = contamination
        self.random_state = random_state
        from sklearn.ensemble import IsolationForest
        self.model = IsolationForest(
            contamination=contamination,
            random_state=random_state,
            n_estimators=100
        )
        self._is_fitted = False
        self.min_samples = 20

    def fit(self, data: List[float]) -> None:
        """Fit detector on historical data."""
        if len(data) < self.min_samples:
            logger.warning(
                f"IsolationForestDetector needs at least {self.min_samples} samples, "
                f"got {len(data)}"
            )
            return

        try:
            X = np.array([float(v) for v in data]).reshape(-1, 1)
            self.model.fit(X)
            self._is_fitted = True
            logger.info(f"IsolationForestDetector fitted on {len(data)} samples")
        except Exception as e:
            logger.error(f"Error fitting IsolationForestDetector: {e}")

    def predict(self, value: float) -> AnomalyScore:
        """Predict if value is anomalous."""
        if not self._is_fitted:
            return AnomalyScore(
                is_anomaly=False,
                score=0.0,
                method="isolation_forest",
                metadata={"reason": "detector_not_fitted"}
            )

        try:
            X = np.array([[float(value)]])
            prediction = self.model.predict(X)[0]
            is_anomaly = prediction == -1

            # Get anomaly score (decision function: negative = more anomalous)
            decision_score = self.model.score_samples(X)[0]
            # Normalize to 0-1: decision_score ranges from ~-1 to ~0
            # Map: -1 → 1.0 (very anomalous), 0 → 0.0 (normal)
            normalized_score = min(1.0, max(0.0, -decision_score))

            return AnomalyScore(
                is_anomaly=is_anomaly,
                score=float(normalized_score),
                method="isolation_forest",
                metadata={
                    "decision_score": float(decision_score),
                    "prediction": int(prediction)
                }
            )
        except Exception as e:
            logger.error(f"Error in IsolationForestDetector.predict: {e}")
            return AnomalyScore(
                is_anomaly=False,
                score=0.0,
                method="isolation_forest",
                metadata={"error": str(e)}
            )

    def predict_batch(self, values: List[float]) -> List[AnomalyScore]:
        """Predict anomalies for batch of values."""
        if not self._is_fitted:
            return [
                AnomalyScore(
                    is_anomaly=False,
                    score=0.0,
                    method="isolation_forest",
                    metadata={"reason": "detector_not_fitted"}
                )
                for _ in values
            ]

        try:
            X = np.array([[float(v)] for v in values])
            predictions = self.model.predict(X)
            decision_scores = self.model.score_samples(X)

            results = []
            for pred, score in zip(predictions, decision_scores):
                is_anomaly = pred == -1
                normalized_score = min(1.0, max(0.0, -score))
                results.append(AnomalyScore(
                    is_anomaly=is_anomaly,
                    score=float(normalized_score),
                    method="isolation_forest",
                    metadata={
                        "decision_score": float(score),
                        "prediction": int(pred)
                    }
                ))
            return results
        except Exception as e:
            logger.error(f"Error in IsolationForestDetector.predict_batch: {e}")
            return [
                AnomalyScore(
                    is_anomaly=False,
                    score=0.0,
                    method="isolation_forest",
                    metadata={"error": str(e)}
                )
                for _ in values
            ]


class EnsembleDetector(AnomalyDetector):
    """
    Ensemble detector combining multiple anomaly detectors via voting.
    Anomaly is detected if majority of detectors vote for it.
    """

    def __init__(
        self,
        detectors: Optional[List[AnomalyDetector]] = None,
        weights: Optional[Dict[str, float]] = None,
        voting_threshold: float = 0.5
    ):
        """
        Initialize ensemble detector.

        Args:
            detectors: List of detector instances. If None, creates default ensemble.
            weights: Optional weights for weighted voting. Dict[detector_id -> weight].
            voting_threshold: Proportion of detectors that must vote anomaly (0-1).
                            Default 0.5 (majority voting).
        """
        if detectors is None:
            # Create default ensemble
            detectors = [StatisticalDetector(sigma_threshold=3.0)]
            if ML_DEPS_AVAILABLE:
                detectors.append(IsolationForestDetector(contamination=0.1))
                detectors.append(StatisticalDetector(sigma_threshold=2.5))

        self.detectors = detectors
        self.weights = weights or {str(i): 1.0 for i in range(len(detectors))}
        self.voting_threshold = voting_threshold

    def fit(self, data: List[float]) -> None:
        """Fit all detectors on data."""
        for detector in self.detectors:
            try:
                detector.fit(data)
            except Exception as e:
                logger.error(f"Error fitting detector {detector.__class__.__name__}: {e}")

    def predict(self, value: float) -> AnomalyScore:
        """
        Predict using ensemble voting.

        Returns AnomalyScore where is_anomaly is True if voting_threshold
        proportion of detectors vote anomaly.
        """
        if not self.detectors:
            return AnomalyScore(
                is_anomaly=False,
                score=0.0,
                method="ensemble",
                metadata={"reason": "no_detectors"}
            )

        results = []
        total_weight = 0.0
        anomaly_weight = 0.0

        for i, detector in enumerate(self.detectors):
            try:
                detector_id = str(i)
                weight = self.weights.get(detector_id, 1.0)
                result = detector.predict(value)

                results.append({
                    "detector": detector.__class__.__name__,
                    "is_anomaly": result.is_anomaly,
                    "score": result.score,
                    "weight": weight
                })

                total_weight += weight
                if result.is_anomaly:
                    anomaly_weight += weight

            except Exception as e:
                logger.error(
                    f"Error in detector {detector.__class__.__name__}: {e}"
                )

        if total_weight == 0:
            return AnomalyScore(
                is_anomaly=False,
                score=0.0,
                method="ensemble",
                metadata={"reason": "no_valid_detectors"}
            )

        weighted_vote = anomaly_weight / total_weight
        is_anomaly = weighted_vote >= self.voting_threshold
        # Average score across all detectors
        avg_score = sum(r["score"] * r["weight"] for r in results) / total_weight

        return AnomalyScore(
            is_anomaly=is_anomaly,
            score=float(avg_score),
            method="ensemble",
            metadata={
                "detectors": results,
                "weighted_vote": float(weighted_vote),
                "voting_threshold": self.voting_threshold
            }
        )

    def predict_batch(self, values: List[float]) -> List[AnomalyScore]:
        """Predict anomalies for batch of values."""
        return [self.predict(v) for v in values]
