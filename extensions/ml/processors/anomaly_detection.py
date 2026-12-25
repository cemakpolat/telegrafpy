"""
Anomaly Detection ML Processor
Uses machine learning to detect anomalies in metric streams
"""

import logging
import math
import os
import pickle
import time
from pathlib import Path
from typing import List, Dict, Any, Optional, Union, Tuple
import numpy as np

try:
    from sklearn.ensemble import IsolationForest
    from sklearn.preprocessing import StandardScaler
    from sklearn.cluster import DBSCAN
    ML_AVAILABLE = True
except ImportError:
    ML_AVAILABLE = False

if ML_AVAILABLE:
    from ..base import MLModel, MLProcessor
    from base import Metric
    from filter import Filter
else:
    class MLModel: pass
    class MLProcessor: pass
    class Metric: pass


class AnomalyDetectionModel(MLModel):
    """
    Isolation Forest based anomaly detection model

    Features:
    - Unsupervised anomaly detection
    - Automatic feature scaling
    - Configurable contamination rate
    - Real-time anomaly scoring
    """

    def __init__(self,
                 name: str = "anomaly_detector",
                 contamination: float = 0.1,
                 n_estimators: int = 100,
                 max_samples: str = 'auto',
                 random_state: int = 42):
        """
        Initialize anomaly detection model

        Args:
            name: Model name
            contamination: Expected proportion of outliers (0.0 to 0.5)
            n_estimators: Number of trees in isolation forest
            max_samples: Number of samples to draw for each tree
            random_state: Random state for reproducibility
        """
        if not ML_AVAILABLE:
            raise ImportError("scikit-learn required for AnomalyDetectionModel")

        super().__init__(name, "1.0.0")

        self.contamination = contamination
        self.n_estimators = n_estimators
        self.max_samples = max_samples
        self.random_state = random_state

        # Initialize components
        self.isolation_forest = IsolationForest(
            contamination=contamination,
            n_estimators=n_estimators,
            max_samples=max_samples,
            random_state=random_state,
            n_jobs=-1
        )
        self.scaler = StandardScaler()

        # Feature tracking
        self.feature_names = []
        self.feature_stats = {}

        self.model_info.metadata.update({
            'contamination': contamination,
            'n_estimators': n_estimators,
            'max_samples': max_samples,
            'algorithm': 'IsolationForest'
        })

    def fit(self, X: np.ndarray, y: Optional[np.ndarray] = None) -> 'AnomalyDetectionModel':
        """Train the anomaly detection model"""
        try:
            if len(X) < 10:
                logging.warning("Insufficient samples for anomaly detection training")
                return self

            # Fit scaler and transform features
            X_scaled = self.scaler.fit_transform(X)

            # Fit isolation forest
            self.isolation_forest.fit(X_scaled)

            # Update model state
            self._is_trained = True
            self.model_info.features = [f"feature_{i}" for i in range(X.shape[1])]

            # Calculate feature statistics
            self.feature_stats = {
                'mean': np.mean(X, axis=0).tolist(),
                'std': np.std(X, axis=0).tolist(),
                'min': np.min(X, axis=0).tolist(),
                'max': np.max(X, axis=0).tolist(),
                'n_samples': len(X),
                'n_features': X.shape[1]
            }

            # Calculate model performance metrics
            scores = self.isolation_forest.decision_function(X_scaled)
            anomalies = self.isolation_forest.predict(X_scaled)

            self.update_metrics({
                'training_samples': len(X),
                'anomaly_rate': np.mean(anomalies == -1),
                'avg_anomaly_score': np.mean(scores),
                'score_std': np.std(scores)
            })

            logging.info(f"Anomaly detection model trained on {len(X)} samples")
            return self

        except Exception as e:
            logging.error(f"Error training anomaly detection model: {e}")
            return self

    def predict(self, X: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """
        Predict anomalies and return scores

        Returns:
            Tuple of (predictions, scores) where predictions are 1 for normal, -1 for anomaly
        """
        if not self._is_trained:
            raise ValueError("Model not trained")

        try:
            # Scale features
            # The forest works in float32: clip so one huge value cannot fail the batch
            X_scaled = np.clip(self.scaler.transform(X), -1e30, 1e30)

            # A negative score is what IsolationForest.predict() calls an anomaly;
            # calling predict() as well would score everything twice
            scores = self.isolation_forest.decision_function(X_scaled)
            predictions = np.where(scores < 0, -1, 1)

            return predictions, scores

        except Exception as e:
            logging.error(f"Error making anomaly predictions: {e}")
            # Return normal predictions on error
            return np.ones(len(X)), np.zeros(len(X))

    def extract_features(self, metrics: List[Metric]) -> np.ndarray:
        """Extract features from metrics for anomaly detection"""
        if not metrics:
            return np.array([])

        features_list = []

        for metric in metrics:
            # Extract numeric fields
            feature_vector = []
            for field_name, field_value in sorted(metric.fields.items()):
                try:
                    numeric_value = float(field_value)
                    feature_vector.append(numeric_value)
                except (ValueError, TypeError):
                    continue

            if feature_vector:
                features_list.append(feature_vector)

        if not features_list:
            return np.array([])

        # Ensure all feature vectors have the same length
        max_len = max(len(fv) for fv in features_list)
        padded_features = []

        for fv in features_list:
            if len(fv) < max_len:
                # Pad with zeros
                padded_fv = fv + [0.0] * (max_len - len(fv))
            else:
                padded_fv = fv[:max_len]
            padded_features.append(padded_fv)

        return np.array(padded_features)

    def get_anomaly_threshold(self) -> float:
        """Get the threshold score for anomaly classification"""
        if not self._is_trained:
            return 0.0

        # Use the contamination rate to determine threshold
        # Lower scores indicate anomalies in isolation forest
        return -0.1  # Default threshold


class AnomalyDetectionProcessor(MLProcessor):
    """
    Processor that detects anomalies in metric streams using ML

    Features:
    - Real-time anomaly detection
    - Configurable sensitivity
    - Anomaly scoring and classification
    - Historical context tracking
    - Alert generation for anomalies
    """

    def __init__(self,
                 model_path: Optional[str] = None,
                 contamination: float = 0.1,
                 sensitivity: float = 0.5,
                 min_training_samples: int = 100,
                 training_enabled: bool = True,
                 update_interval: int = 3600,
                 alert_threshold: float = -0.2,
                 feature_fields: List[str] = None,
                 namepass: List[str] = None,
                 namedrop: List[str] = None,
                 include_scores: bool = True,
                 include_context: bool = True,
                 namespace: Optional[str] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 training_window: Optional[int] = None):
        """
        Initialize anomaly detection processor

        Args:
            model_path: File the trained models are kept in across restarts. It is a
                pickle, and loading one can run code: only use a path others cannot write to
            contamination: Expected proportion of anomalies (0.0-0.5)
            sensitivity: Detection sensitivity (0.0-1.0)
            min_training_samples: Minimum samples before training
            training_enabled: Enable online learning
            update_interval: Seconds between model updates
            alert_threshold: Score threshold for alerts
            feature_fields: Specific fields to use for detection
            namepass: Only process these metric names
            namedrop: Skip these metric names
            include_scores: Include anomaly scores in output
            include_context: Include statistical context in output
            namespace: Optional namespace filter
            fielddrop: Optional field drop filter
            fieldpass: Optional field pass filter
            training_window: Most recent samples kept per series for training
                (default 2 x min_training_samples, and never below min_training_samples)
        """
        if not ML_AVAILABLE:
            raise ImportError("scikit-learn required for AnomalyDetectionProcessor")

        # Initialize model
        model = AnomalyDetectionModel(
            contamination=contamination,
            n_estimators=max(50, int(100 * sensitivity))
        )

        super().__init__(
            model=model,
            model_path=None,  # the base class handles one model; here there is one per series
            training_enabled=training_enabled,
            training_window=max(training_window or min_training_samples * 2, min_training_samples),
            update_interval=update_interval,
            feature_fields=feature_fields,
            namepass=namepass,
            namedrop=namedrop
        )

        self.contamination = contamination
        self.sensitivity = sensitivity
        self.min_training_samples = min_training_samples
        self.alert_threshold = alert_threshold
        self.include_scores = include_scores
        self.include_context = include_context
        self.namespace = namespace
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        # Same glob semantics as the agent's namepass/namedrop
        self._name_filter = Filter(namepass, namedrop)

        # One model per (metric name, numeric field names): metrics of different
        # shapes cannot share a feature space.
        # ponytail: series are not split by tags (all CPUs share one model); key on
        # selected tags too if per-host/per-core baselines are needed.
        self._series: Dict[tuple, Dict[str, Any]] = {}
        self.model_path = Path(model_path) if model_path else None
        self._load_series()

        # Anomaly tracking
        self.anomaly_count = 0
        self.total_processed = 0
        self.recent_anomalies = []  # Keep last 100 anomalies

        logging.info(f"Anomaly detection processor initialized (contamination={contamination})")

    def _load_series(self):
        if not self.model_path or not self.model_path.exists():
            return
        try:
            with open(self.model_path, 'rb') as f:
                self._series = pickle.load(f)
            logging.info(f"Loaded {len(self._series)} anomaly models from {self.model_path}")
        except Exception as e:
            logging.error(f"Cannot load anomaly models from {self.model_path}, training new ones: {e}")

    def _save_series(self):
        if not self.model_path:
            return
        try:
            self.model_path.parent.mkdir(parents=True, exist_ok=True)
            partial = self.model_path.with_name(self.model_path.name + '.tmp')
            with open(partial, 'wb') as f:
                pickle.dump(self._series, f)
            os.replace(partial, self.model_path)  # a crash never leaves half a file
        except Exception as e:
            logging.error(f"Cannot save anomaly models to {self.model_path}: {e}")

    def should_process_metric(self, metric: Metric) -> bool:
        return self._name_filter.filter_metric(metric)

    def _features(self, metric: Metric) -> Tuple[tuple, List[float]]:
        """(field names, values) of the numeric fields used as features"""
        names, values = [], []
        for field_name in (self.feature_fields or sorted(metric.fields)):
            value = metric.fields.get(field_name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            value = float(value)
            if not math.isfinite(value):
                continue
            names.append(field_name)
            values.append(value)
        return tuple(names), values

    def process(self, metrics: List[Metric]) -> List[Metric]:
        """Score each metric against the model of its series and learn from it.

        A series is scored once its model has seen `min_training_samples` samples;
        until then metrics pass through unchanged. The model is refitted on the
        most recent samples every `update_interval` seconds.

        Each series is scored in one call per batch (scoring one metric at a time is
        about 100 times slower), and refitted only after its batch has been scored."""
        processed_metrics = list(metrics)  # anything not scored passes through
        groups: Dict[tuple, Tuple[List[int], List[List[float]]]] = {}

        for index, metric in enumerate(metrics):
            try:
                names, values = self._features(metric) if self.should_process_metric(metric) else ((), [])
            except Exception as e:
                logging.error(f"Error processing metric with anomaly detection: {e}")
                continue
            if values:
                indexes, rows = groups.setdefault((metric.name, names), ([], []))
                indexes.append(index)
                rows.append(values)

        for key, (indexes, rows) in groups.items():
            try:
                series = self._series.setdefault(key, {
                    'model': None, 'samples': [], 'trained_at': 0.0})
                model = series['model']

                if model is not None:
                    predictions, scores = model.predict(np.array(rows))
                    self.prediction_count += len(rows)
                    for i, index in enumerate(indexes):
                        processed_metrics[index] = self.process_prediction(
                            metrics[index], (predictions[i:i + 1], scores[i:i + 1]), model=model)
                else:
                    # Warm-up: same tag keys as scored metrics, so outputs with a fixed
                    # label set per metric (Prometheus) keep accepting the series
                    for index in indexes:
                        metric = metrics[index]
                        metric.tags = {**metric.tags, 'anomaly_severity': 'none', 'anomaly_type': 'statistical'}
                self.processed_count += len(rows)

                if self.training_enabled:
                    self._learn(key[0], series, rows)

            except Exception as e:
                logging.error(f"Error processing metric with anomaly detection: {e}")

        return processed_metrics

    def _learn(self, name: str, series: Dict[str, Any], rows: List[List[float]]):
        """Add samples to a series and refit its model when due"""
        samples = series['samples']
        samples.extend(rows)
        del samples[:-self.training_window]

        due = series['model'] is None or (time.time() - series['trained_at']) >= self.update_interval
        if due and len(samples) >= self.min_training_samples:
            candidate = AnomalyDetectionModel(
                name=f"anomaly_{name}",
                contamination=self.contamination,
                n_estimators=self.model.n_estimators,
            ).fit(np.array(samples))
            series['trained_at'] = time.time()
            if candidate.is_trained():
                series['model'] = candidate
                self.training_count += len(samples)
                self._save_series()

    def process_prediction(self, metric: Metric, prediction: Tuple[np.ndarray, np.ndarray],
                           confidence: float = None, model=None) -> Metric:
        """Process anomaly detection prediction"""
        model = model or self.model
        try:
            predictions, scores = prediction

            if len(predictions) == 0 or len(scores) == 0:
                return metric

            is_anomaly = predictions[0] == -1
            anomaly_score = scores[0]

            # Update metric with anomaly information
            updated_fields = metric.fields.copy()
            updated_tags = metric.tags.copy()

            # Add anomaly detection results
            updated_fields['anomaly_detected'] = 1 if is_anomaly else 0

            if self.include_scores:
                updated_fields['anomaly_score'] = float(anomaly_score)
                updated_fields['anomaly_threshold'] = self.alert_threshold

            # Classify anomaly severity (both tags are always present, see process())
            updated_tags['anomaly_severity'] = 'none'
            updated_tags['anomaly_type'] = 'statistical'
            if is_anomaly:
                if anomaly_score < self.alert_threshold:
                    updated_tags['anomaly_severity'] = 'critical'
                elif anomaly_score < -0.1:
                    updated_tags['anomaly_severity'] = 'warning'
                else:
                    updated_tags['anomaly_severity'] = 'minor'

                self.anomaly_count += 1

                # Track recent anomalies
                anomaly_info = {
                    'timestamp': metric.timestamp,
                    'metric_name': metric.name,
                    'score': float(anomaly_score),
                    'fields': metric.fields
                }
                self.recent_anomalies.append(anomaly_info)
                if len(self.recent_anomalies) > 100:
                    self.recent_anomalies.pop(0)

            # Add statistical context if enabled
            if self.include_context and hasattr(model, 'feature_stats'):
                stats = model.feature_stats
                if stats:
                    updated_fields['anomaly_context_samples'] = stats.get('n_samples', 0)

                    # Add percentile ranking if we have enough context
                    if stats.get('n_samples', 0) > 50:
                        updated_fields['anomaly_percentile'] = self._calculate_percentile(anomaly_score)

            self.total_processed += 1

            # Create updated metric
            return Metric(
                name=metric.name,
                tags=updated_tags,
                fields=updated_fields,
                timestamp=metric.timestamp
            )

        except Exception as e:
            logging.error(f"Error processing anomaly detection: {e}")
            return metric

    def _calculate_percentile(self, score: float) -> float:
        """Calculate percentile ranking of anomaly score"""
        try:
            # Simple percentile calculation based on score distribution
            # In a real implementation, you'd maintain historical score distribution
            if score > 0:
                return min(95.0, 50.0 + score * 50.0)
            else:
                return max(5.0, 50.0 + score * 50.0)
        except:
            return 50.0  # Default to median

    def should_train_model(self) -> bool:
        """Check if model should be trained"""
        if not self.training_enabled:
            return False

        if len(self.training_buffer) < self.min_training_samples:
            return False

        # Check if enough time has passed since last update
        current_time = time.time()
        return (current_time - self.last_update_time) > self.update_interval

    def get_anomaly_statistics(self) -> Dict[str, Any]:
        """Get anomaly detection statistics"""
        base_stats = self.get_statistics()

        anomaly_rate = (self.anomaly_count / max(1, self.total_processed)) * 100

        anomaly_stats = {
            'anomaly_count': self.anomaly_count,
            'total_processed': self.total_processed,
            'anomaly_rate_percent': round(anomaly_rate, 2),
            'recent_anomalies_count': len(self.recent_anomalies),
            'contamination_setting': self.contamination,
            'sensitivity_setting': self.sensitivity,
            'alert_threshold': self.alert_threshold,
            'series': len(self._series),
            'model_trained': any(v['model'] is not None for v in self._series.values()),
        }

        # Merge with base ML processor stats
        return {**base_stats, **anomaly_stats}

    def get_recent_anomalies(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Get recent anomalies detected"""
        return self.recent_anomalies[-limit:] if self.recent_anomalies else []