"""
Machine Learning Base Classes for TelegrafPy
Provides interfaces for ML-powered metric processing
"""

import logging
import time
import pickle
import json
from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional, Union, Tuple
from pathlib import Path
from dataclasses import dataclass

try:
    import numpy as np
    from sklearn.base import BaseEstimator
    ML_DEPS_AVAILABLE = True
except ImportError:
    ML_DEPS_AVAILABLE = False

# Import base classes only if available
if ML_DEPS_AVAILABLE:
    from base import Processor, Metric
else:
    # Placeholder for when ML dependencies aren't available
    class Processor:
        pass
    class Metric:
        pass


@dataclass
class MLModelInfo:
    """Information about an ML model"""
    name: str
    version: str
    model_type: str
    features: List[str]
    target: Optional[str]
    created_at: float
    metrics: Dict[str, float]
    metadata: Dict[str, Any]


class MLModel(ABC):
    """
    Abstract base class for ML models used in TelegrafPy

    Provides a consistent interface for different types of ML models
    """

    def __init__(self, name: str, version: str = "1.0.0"):
        self.name = name
        self.version = version
        self.model_info = MLModelInfo(
            name=name,
            version=version,
            model_type=self.__class__.__name__,
            features=[],
            target=None,
            created_at=time.time(),
            metrics={},
            metadata={}
        )
        self._model = None
        self._is_trained = False

    @abstractmethod
    def fit(self, X: np.ndarray, y: Optional[np.ndarray] = None) -> 'MLModel':
        """Train the model"""
        pass

    @abstractmethod
    def predict(self, X: np.ndarray) -> Union[np.ndarray, Tuple[np.ndarray, np.ndarray]]:
        """Make predictions"""
        pass

    @abstractmethod
    def extract_features(self, metrics: List[Metric]) -> np.ndarray:
        """Extract features from metrics for model input"""
        pass

    def is_trained(self) -> bool:
        """Check if model is trained and ready for predictions"""
        return self._is_trained

    def save(self, path: Union[str, Path]) -> bool:
        """Save model to disk"""
        try:
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)

            # Save model and metadata
            model_data = {
                'model': self._model,
                'info': self.model_info,
                'class_name': self.__class__.__name__
            }

            with open(path, 'wb') as f:
                pickle.dump(model_data, f)

            logging.info(f"ML model saved to {path}")
            return True

        except Exception as e:
            logging.error(f"Failed to save ML model: {e}")
            return False

    def load(self, path: Union[str, Path]) -> bool:
        """Load model from disk"""
        try:
            path = Path(path)
            if not path.exists():
                logging.error(f"Model file not found: {path}")
                return False

            with open(path, 'rb') as f:
                model_data = pickle.load(f)

            self._model = model_data['model']
            self.model_info = model_data['info']
            self._is_trained = True

            logging.info(f"ML model loaded from {path}")
            return True

        except Exception as e:
            logging.error(f"Failed to load ML model: {e}")
            return False

    def get_info(self) -> MLModelInfo:
        """Get model information"""
        return self.model_info

    def update_metrics(self, metrics: Dict[str, float]):
        """Update model performance metrics"""
        self.model_info.metrics.update(metrics)

    def set_metadata(self, key: str, value: Any):
        """Set model metadata"""
        self.model_info.metadata[key] = value


class MLProcessor(Processor):
    """
    Base class for ML-powered processors

    Integrates ML models into the TelegrafPy processing pipeline
    """

    def __init__(self,
                 model: Optional[MLModel] = None,
                 model_path: Optional[str] = None,
                 training_enabled: bool = False,
                 training_window: int = 1000,
                 prediction_threshold: float = 0.5,
                 update_interval: int = 3600,
                 feature_fields: List[str] = None,
                 namepass: List[str] = None,
                 namedrop: List[str] = None):
        """
        Initialize ML processor

        Args:
            model: Pre-initialized ML model
            model_path: Path to saved model file
            training_enabled: Whether to train/update model online
            training_window: Number of samples for training window
            prediction_threshold: Threshold for binary classification
            update_interval: Seconds between model updates
            feature_fields: Metric fields to use as features
            namepass: Only process metrics matching these names
            namedrop: Skip metrics matching these names
        """
        if not ML_DEPS_AVAILABLE:
            raise ImportError("ML dependencies (numpy, scikit-learn) required for MLProcessor")

        self.model = model
        self.model_path = Path(model_path) if model_path else None
        self.training_enabled = training_enabled
        self.training_window = training_window
        self.prediction_threshold = prediction_threshold
        self.update_interval = update_interval
        self.feature_fields = feature_fields or []
        self.namepass = set(namepass) if namepass else None
        self.namedrop = set(namedrop) if namedrop else None

        # Training data buffer
        self.training_buffer: List[Metric] = []
        self.last_update_time = time.time()

        # Statistics
        self.processed_count = 0
        self.prediction_count = 0
        self.training_count = 0

        # Load model if path provided
        if self.model_path and self.model_path.exists():
            if self.model:
                self.model.load(self.model_path)
            else:
                logging.warning("Model path provided but no model instance to load into")

        logging.info(f"ML Processor initialized: {self.__class__.__name__}")

    def should_process_metric(self, metric: Metric) -> bool:
        """Check if metric should be processed"""
        if self.namepass and metric.name not in self.namepass:
            return False
        if self.namedrop and metric.name in self.namedrop:
            return False
        return True

    def extract_features_from_metric(self, metric: Metric) -> Optional[np.ndarray]:
        """Extract features from a single metric"""
        if not self.feature_fields:
            # Use all numeric fields as features
            numeric_fields = []
            for field_name, field_value in metric.fields.items():
                try:
                    numeric_value = float(field_value)
                    numeric_fields.append(numeric_value)
                except (ValueError, TypeError):
                    continue
            return np.array(numeric_fields) if numeric_fields else None

        # Use specified fields
        features = []
        for field_name in self.feature_fields:
            if field_name in metric.fields:
                try:
                    features.append(float(metric.fields[field_name]))
                except (ValueError, TypeError):
                    features.append(0.0)  # Default value for non-numeric
            else:
                features.append(0.0)  # Default value for missing field

        return np.array(features) if features else None

    @abstractmethod
    def process_prediction(self, metric: Metric, prediction: Any, confidence: float = None) -> Metric:
        """Process ML prediction and update metric"""
        pass

    def update_model_if_needed(self):
        """Update model if training is enabled and enough time has passed"""
        if not self.training_enabled or not self.model:
            return

        current_time = time.time()
        if (current_time - self.last_update_time) < self.update_interval:
            return

        if len(self.training_buffer) < 10:  # Minimum samples for training
            return

        try:
            # Prepare training data
            X = self.model.extract_features(self.training_buffer)

            if X is not None and len(X) > 0:
                # Train model (unsupervised for most cases)
                self.model.fit(X)
                self.training_count += len(X)

                # Save updated model
                if self.model_path:
                    self.model.save(self.model_path)

                # Clear buffer and update timestamp
                self.training_buffer.clear()
                self.last_update_time = current_time

                logging.info(f"ML model updated with {len(X)} samples")

        except Exception as e:
            logging.error(f"Error updating ML model: {e}")

    def process(self, metrics: List[Metric]) -> List[Metric]:
        """Process metrics through ML model"""
        if not self.model or not self.model.is_trained():
            return metrics  # Pass through if no trained model

        processed_metrics = []

        for metric in metrics:
            try:
                if not self.should_process_metric(metric):
                    processed_metrics.append(metric)
                    continue

                # Extract features
                features = self.extract_features_from_metric(metric)
                if features is None:
                    processed_metrics.append(metric)
                    continue

                # Make prediction
                prediction = self.model.predict(features.reshape(1, -1))
                self.prediction_count += 1

                # Process prediction and update metric
                updated_metric = self.process_prediction(metric, prediction)
                processed_metrics.append(updated_metric)

                # Add to training buffer if training enabled
                if self.training_enabled:
                    self.training_buffer.append(metric)
                    if len(self.training_buffer) > self.training_window:
                        self.training_buffer.pop(0)

                self.processed_count += 1

            except Exception as e:
                logging.error(f"Error processing metric with ML model: {e}")
                processed_metrics.append(metric)  # Pass through on error

        # Update model if needed
        self.update_model_if_needed()

        return processed_metrics

    def get_statistics(self) -> Dict[str, Any]:
        """Get ML processor statistics"""
        return {
            'processed_count': self.processed_count,
            'prediction_count': self.prediction_count,
            'training_count': self.training_count,
            'training_buffer_size': len(self.training_buffer),
            'model_trained': self.model.is_trained() if self.model else False,
            'last_update_time': self.last_update_time,
            'model_info': self.model.get_info() if self.model else None
        }