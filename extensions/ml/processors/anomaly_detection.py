"""
Anomaly Detection ML Processor
Learns the normal range of every series and flags values far outside of it
"""

import json
import logging
import math
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from base import Metric, Processor
from filter import Filter


class Series:
    """The recent samples of one series and the normal range of each of its fields.

    Fields that only ever grow, such as bytes sent or CPU time, are judged by their
    growth per second: their total is always higher than anything seen before."""

    def __init__(self, samples: List[List[float]] = ()):
        self.samples = [list(s) for s in samples]  # [timestamp, value, value, ...]
        self.ranges: List[Tuple[bool, float, float]] = []  # per field: grows, middle, half width
        self.learned_at = 0.0
        self.last: Optional[List[float]] = None  # previous sample, to get the growth from

    def learn(self, contamination: float):
        """The normal range is where the samples lie, without the `contamination` share of
        the most extreme ones"""
        data = np.array(self.samples)
        seconds = np.maximum(np.diff(data[:, 0]), 1.0)
        self.ranges = []
        for values in data[:, 1:].T:
            steps = np.diff(values)
            # Few steps down: a counter starts at 0 again when its source restarts
            grows = np.sum(steps < 0) <= max(1, 0.01 * len(steps)) and np.mean(steps > 0) > 0.5
            if grows:
                values = (steps / seconds)[steps >= 0]
            low, high = np.quantile(values, [contamination / 2, 1 - contamination / 2])
            middle = (low + high) / 2
            # A constant has no width: allow 1% around it
            self.ranges.append((bool(grows), float(middle), float(max((high - low) / 2, abs(middle) * 0.01, 1e-9))))
        self.learned_at = time.time()

    def deviation(self, sample: List[float]) -> Tuple[float, int]:
        """(distance from the middle in half widths, index of the field), for the field
        that is furthest out: up to 1 is inside the normal range"""
        worst, field = 0.0, 0
        for i, (grows, middle, half) in enumerate(self.ranges):
            value = sample[i + 1]
            if grows:
                if self.last is None or value < self.last[i + 1]:
                    continue  # first sample after a start, or the counter was reset
                step, seconds = value - self.last[i + 1], sample[0] - self.last[0]
                # Timestamps are whole seconds, so the real time between them is up to
                # one second more or less: take what fits the normal growth best
                value = min(max(middle, step / max(seconds + 1, 1.0)), step / max(seconds - 1, 0.5))
            distance = min(abs(value - middle) / half, 1e12)
            if distance > worst:
                worst, field = distance, i
        return worst, field


class AnomalyDetectionProcessor(Processor):
    """
    Flags values that are far outside the normal range of their series.

    Every combination of metric name, tags and numeric fields is a series of its own. Each
    field is judged by itself, so fields that are normal alone but do not fit together
    are not noticed.
    """

    # The least recently seen series beyond this are forgotten (tags with ever new values)
    MAX_SERIES = 10000

    def __init__(self,
                 model_path: Optional[str] = None,
                 contamination: float = 0.1,
                 sensitivity: float = 0.5,
                 min_training_samples: int = 100,
                 training_enabled: bool = True,
                 update_interval: int = 60,
                 alert_threshold: float = -0.2,
                 feature_fields: List[str] = None,
                 namepass: List[str] = None,
                 namedrop: List[str] = None,
                 include_scores: bool = True,
                 include_context: bool = True,
                 training_window: Optional[int] = None):
        """
        Initialize anomaly detection processor

        Args:
            model_path: JSON file that keeps what was learned across restarts
            contamination: Share of samples that may be unusual already while learning
                (0.0-0.5). They do not count as normal
            sensitivity: 0.0-1.0. A value is an anomaly when its distance from the middle of
                the normal range is over 5 - 4 x sensitivity times half the width of the range
            min_training_samples: Samples a series needs before it is judged
            training_enabled: Keep learning from incoming metrics
            update_interval: Seconds between updates of the normal range
            alert_threshold: Scores below this are tagged "critical"
            feature_fields: Specific fields to judge (default: all numeric fields)
            namepass: Only process these metric names
            namedrop: Skip these metric names
            include_scores: Include anomaly_score and anomaly_threshold in the output
            include_context: Include anomaly_context_samples and, for anomalies, anomaly_field
            training_window: Most recent samples kept per series
                (default 2 x min_training_samples, and never below min_training_samples)
        """
        if not 0 <= contamination <= 0.5:
            raise ValueError(f"contamination must be between 0.0 and 0.5, got {contamination}")
        if not 0 <= sensitivity <= 1:
            raise ValueError(f"sensitivity must be between 0.0 and 1.0, got {sensitivity}")

        self.contamination = contamination
        self.limit = 5 - 4 * sensitivity
        self.min_training_samples = max(min_training_samples, 2)
        self.training_enabled = training_enabled
        self.training_window = max(training_window or min_training_samples * 2, self.min_training_samples)
        self.update_interval = update_interval
        self.alert_threshold = alert_threshold
        self.feature_fields = feature_fields or []
        self.include_scores = include_scores
        self.include_context = include_context

        # Same glob semantics as the agent's namepass/namedrop
        self._name_filter = Filter(namepass, namedrop)

        self._series: Dict[tuple, Series] = {}
        self.model_path = Path(model_path) if model_path else None
        self._saved_at = 0.0
        self._load()

        logging.info(f"Anomaly detection processor initialized (sensitivity={sensitivity})")

    def _load(self):
        if not self.model_path or not self.model_path.exists():
            return
        try:
            loaded = {}
            for name, tags, fields, samples in json.loads(self.model_path.read_text(encoding="utf-8")):
                series = Series(samples)
                if len(samples) >= self.min_training_samples:
                    series.learn(self.contamination)
                loaded[(name, tuple(map(tuple, tags)), tuple(fields))] = series
            self._series = loaded
            logging.info(f"Loaded {len(loaded)} anomaly series from {self.model_path}")
        except Exception as e:
            logging.error(f"Cannot load anomaly series from {self.model_path}, learning again: {e}")

    def _save(self):
        if not self.model_path:
            return
        self._saved_at = time.time()
        try:
            self.model_path.parent.mkdir(parents=True, exist_ok=True)
            partial = self.model_path.with_name(self.model_path.name + '.tmp')
            with open(partial, 'w', encoding="utf-8") as f:
                json.dump([[*key, series.samples] for key, series in self._series.items()], f, default=str)
            os.replace(partial, self.model_path)  # a crash never leaves half a file
        except Exception as e:
            logging.error(f"Cannot save anomaly series to {self.model_path}: {e}")

    def close(self):
        if self.training_enabled:
            self._save()

    def _features(self, metric: Metric) -> Tuple[tuple, List[float]]:
        """(field names, values) of the numeric fields that are judged"""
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
        """Judge each metric by the normal range of its series, then learn from the batch.

        Until a series has `min_training_samples` samples its metrics only get the tags."""
        processed = []
        seen: Dict[tuple, List[List[float]]] = {}
        for metric in metrics:
            try:
                names, values = self._features(metric) if self._name_filter.filter_metric(metric) else ((), [])
                if values:
                    key = (metric.name, tuple(sorted(metric.tags.items())), names)
                    series = self._series.pop(key, None) or Series()
                    self._series[key] = series  # last in the dict: most recently seen
                    sample = [float(metric.timestamp), *values]
                    metric = self._judge(metric, series, names, sample)
                    series.last = sample
                    seen.setdefault(key, []).append(sample)
            except Exception as e:
                logging.error(f"Error processing metric with anomaly detection: {e}")
            processed.append(metric)

        if self.training_enabled and seen:
            self._learn(seen)
        while len(self._series) > self.MAX_SERIES:
            del self._series[next(iter(self._series))]
        return processed

    def _learn(self, seen: Dict[tuple, List[List[float]]]):
        """Add the samples to their series and update the normal ranges that are due"""
        first = False
        for key, samples in seen.items():
            series = self._series[key]
            series.samples.extend(samples)
            del series.samples[:-self.training_window]
            if len(series.samples) >= self.min_training_samples and (
                    not series.ranges or time.time() - series.learned_at >= self.update_interval):
                first = first or not series.ranges
                series.learn(self.contamination)
        if time.time() - self._saved_at >= max(self.update_interval, 60) and (first or self._saved_at):
            self._save()

    def _judge(self, metric: Metric, series: Series, names: tuple, sample: List[float]) -> Metric:
        """A copy of the metric with the result. The tag keys are always the same, so
        outputs with a fixed label set per metric (Prometheus) keep accepting the series."""
        fields, severity = dict(metric.fields), 'none'
        if series.ranges:
            distance, field = series.deviation(sample)
            # 0 at the limit, towards 1 in the middle of the range and -1 far outside
            score = (self.limit - distance) / (self.limit + distance)
            fields['anomaly_detected'] = 1 if score < 0 else 0
            if self.include_scores:
                fields['anomaly_score'] = score
                fields['anomaly_threshold'] = self.alert_threshold
            if self.include_context:
                fields['anomaly_context_samples'] = len(series.samples)
            if score < 0:
                severity = 'critical' if score < self.alert_threshold else 'warning' if score < -0.1 else 'minor'
                if self.include_context:
                    fields['anomaly_field'] = names[field]
        return Metric(metric.name, {**metric.tags, 'anomaly_severity': severity, 'anomaly_type': 'statistical'},
                      fields, metric.timestamp)
