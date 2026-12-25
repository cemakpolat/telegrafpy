"""SystemObserver — bridges the existing pipeline to the agentic layer."""

import logging
import threading
import time
from collections import OrderedDict, deque
from typing import Any, Deque, Dict, List, Optional

from extensions.agentic.observation.models import (
    AnomalyType,
    Incident,
    PipelineSnapshot,
    Severity,
)

logger = logging.getLogger(__name__)

# Thresholds for rule-based anomaly detection
_THROUGHPUT_DROP_RATIO = 0.40   # alert if throughput falls by >40% vs baseline
_ERROR_RATE_THRESHOLD = 0.05    # alert if errors/collected > 5%
_QUEUE_FILL_RATIO = 0.85        # alert if queue > 85% full
_DROP_RATIO = 0.02              # alert if dropped/collected > 2%
_RATE_WINDOW_SECS = 300         # error and drop rates cover the last 5 minutes

# ponytail: fixed cap on remembered series, least recently updated goes first
_MAX_SERIES = 10_000

# Try to import ML components for anomaly detection
try:
    from extensions.ml import ML_AVAILABLE
    from extensions.ml.models import (
        IsolationForestDetector,
        StatisticalDetector,
        EnsembleDetector,
    )
    from extensions.ml.config import MLConfig
except ImportError:
    ML_AVAILABLE = False
    StatisticalDetector = None


class SystemObserver:
    """
    Polls PipelineOrchestrator and PluginManager periodically and produces
    PipelineSnapshot objects.  Runs both rule-based and optional ML-based
    anomaly detection on each snapshot to generate Incident objects for the
    Monitoring Agent.

    The observer itself does NOT store state in the database — it only detects
    and emits.  The Monitoring Agent decides whether to open an incident.
    """

    def __init__(
        self,
        pipeline,
        plugin_manager,
        history_len: int = 60,
        ml_config: Optional[Any] = None
    ):
        self._pipeline = pipeline
        self._plugin_manager = plugin_manager
        # Rolling history of snapshots for trend analysis
        self._history: Deque[PipelineSnapshot] = deque(maxlen=history_len)
        self._baseline_throughput: Optional[float] = None
        # Latest collected value of every series, least recently updated first
        self._latest: "OrderedDict[tuple, Dict[str, Any]]" = OrderedDict()
        self._latest_lock = threading.Lock()

        # Initialize ML anomaly detector if available and enabled
        self._ml_detector: Optional[Any] = None
        self._throughput_history: List[float] = []

        if ML_AVAILABLE and ml_config and ml_config.enabled:
            try:
                if ml_config.model == "isolation_forest":
                    self._ml_detector = IsolationForestDetector(
                        contamination=ml_config.contamination_ratio
                    )
                elif ml_config.model == "statistical":
                    self._ml_detector = StatisticalDetector(sigma_threshold=3.0)
                elif ml_config.model == "ensemble":
                    detectors = [
                        StatisticalDetector(sigma_threshold=3.0),
                        StatisticalDetector(sigma_threshold=2.5),
                    ]
                    if ML_AVAILABLE:
                        detectors.append(
                            IsolationForestDetector(contamination=0.1)
                        )
                    self._ml_detector = EnsembleDetector(detectors=detectors)
                else:
                    logger.warning(f"Unknown ML model: {ml_config.model}")

                logger.info(f"SystemObserver: ML detector initialized ({ml_config.model})")
            except Exception as e:
                logger.error(f"Failed to initialize ML detector: {e}")
                self._ml_detector = None
        elif ml_config and ml_config.enabled and not ML_AVAILABLE:
            logger.warning(
                "ML detection enabled but ML_AVAILABLE=False. "
                "Install numpy and scikit-learn to enable."
            )

    # ── Public API ─────────────────────────────────────────────────────────────

    def snapshot(self) -> PipelineSnapshot:
        """Capture a point-in-time snapshot of the full pipeline state."""
        stats = self._pipeline.get_stats()
        status = self._pipeline.get_status()
        plugins = self._plugin_manager.get_all_plugins()

        snap = PipelineSnapshot(
            timestamp=time.time(),
            pipeline_state=status.get("state", "unknown"),
            uptime_seconds=status.get("uptime_seconds", 0.0),
            metrics_collected=stats.metrics_collected,
            metrics_written=stats.metrics_written,
            metrics_dropped=stats.metrics_dropped,
            throughput_per_second=stats.metrics_per_second,
            queue_size=status.get("queue_size", 0),
            error_counts={
                "total": stats.errors_count,
                "input": stats.input_errors,
                "processor": stats.processor_errors,
                "aggregator": stats.aggregator_errors,
                "output": stats.output_errors,
            },
            plugin_states={n: p.state.value for n, p in plugins.items()},
            plugin_errors={n: p.error_count for n, p in plugins.items()},
            component_counts=status.get("components", {}),
        )
        self._history.append(snap)
        self._update_baseline(snap)
        return snap

    def detect_anomalies(self, snap: PipelineSnapshot) -> List[Incident]:
        """Apply rule-based and optional ML-based detection on a snapshot."""
        incidents: List[Incident] = []

        # Rule-based detectors
        incidents.extend(self._check_throughput_drop(snap))
        incidents.extend(self._check_error_rate(snap))
        incidents.extend(self._check_queue_pressure(snap))
        incidents.extend(self._check_metric_drops(snap))
        incidents.extend(self._check_plugin_health(snap))

        # ML-based detectors
        incidents.extend(self._check_ml_anomalies(snap))

        return incidents

    def get_metric_history(self, field: str, last_n: int = 20) -> List[Dict[str, Any]]:
        """Return a time-series list of {ts, value} for a numeric snapshot field."""
        results = []
        for s in list(self._history)[-last_n:]:
            val = getattr(s, field, None)
            if val is not None:
                results.append({"ts": s.timestamp, "value": val})
        return results

    def record_metrics(self, metrics: List[Any]) -> None:
        """Remember the newest value of each series (metric name + tags)."""
        now = time.time()
        with self._latest_lock:
            for m in metrics:
                tags = dict(m.tags or {})
                key = (m.name, frozenset((k, str(v)) for k, v in tags.items()))
                # Copied: later pipeline stages may modify the metric
                self._latest[key] = {"name": m.name, "tags": tags, "fields": dict(m.fields),
                                     "timestamp": m.timestamp, "received_at": now}
                self._latest.move_to_end(key)
            while len(self._latest) > _MAX_SERIES:
                self._latest.popitem(last=False)

    def latest_metrics(self) -> List[Dict[str, Any]]:
        """The newest value of each series, in no particular order."""
        with self._latest_lock:
            return list(self._latest.values())

    # ── Rule-based detectors ───────────────────────────────────────────────────

    def _check_throughput_drop(self, snap: PipelineSnapshot) -> List[Incident]:
        if self._baseline_throughput is None or self._baseline_throughput == 0:
            return []
        ratio = snap.throughput_per_second / self._baseline_throughput
        if ratio >= (1 - _THROUGHPUT_DROP_RATIO):
            return []
        drop_pct = (1 - ratio) * 100
        score = min(1.0, (1 - ratio))
        return [Incident(
            anomaly_type=AnomalyType.THROUGHPUT_DROP,
            severity=Severity.from_score(score),
            severity_score=score,
            plugin="pipeline",
            metric="throughput_per_second",
            description=(
                f"Throughput dropped {drop_pct:.0f}% "
                f"({snap.throughput_per_second:.0f}/s vs baseline {self._baseline_throughput:.0f}/s)"
            ),
            context=snap.to_dict(),
        )]

    def _recent_counts(self, snap: PipelineSnapshot) -> Optional[tuple]:
        """Metrics collected, errors and drops in the last minutes, None if nothing can be said.

        The counters run since the start: judged by those, an old problem would never end
        and a new one would go unnoticed.
        """
        earlier = [s for s in list(self._history) if s is not snap]
        if not earlier:
            if not snap.metrics_collected:
                return None
            return snap.metrics_collected, snap.error_counts.get("total", 0), snap.metrics_dropped
        old = [s for s in earlier if snap.timestamp - s.timestamp >= _RATE_WINDOW_SECS]
        ref = old[-1] if old else earlier[0]
        return (max(0, snap.metrics_collected - ref.metrics_collected),
                max(0, snap.error_counts.get("total", 0) - ref.error_counts.get("total", 0)),
                max(0, snap.metrics_dropped - ref.metrics_dropped))

    def _check_error_rate(self, snap: PipelineSnapshot) -> List[Incident]:
        counts = self._recent_counts(snap)
        if counts is None:
            return []
        collected, errors, _ = counts
        error_rate = errors / max(1, collected)  # nothing collected, only errors: the worst case
        if error_rate < _ERROR_RATE_THRESHOLD:
            return []
        score = min(1.0, error_rate / 0.20)
        return [Incident(
            anomaly_type=AnomalyType.ERROR_RATE,
            severity=Severity.from_score(score),
            severity_score=score,
            plugin="pipeline",
            metric="error_rate",
            description=f"Error rate {error_rate:.1%} exceeds threshold {_ERROR_RATE_THRESHOLD:.1%}",
            context=snap.to_dict(),
        )]

    def _check_queue_pressure(self, snap: PipelineSnapshot) -> List[Incident]:
        max_q = self._pipeline.max_queue_size
        if max_q == 0:
            return []
        fill = snap.queue_size / max_q
        if fill < _QUEUE_FILL_RATIO:
            return []
        score = min(1.0, fill)
        return [Incident(
            anomaly_type=AnomalyType.QUEUE_FULL,
            severity=Severity.from_score(score),
            severity_score=score,
            plugin="pipeline",
            metric="queue_fill_ratio",
            description=f"Metric queue {fill:.0%} full ({snap.queue_size}/{max_q})",
            context=snap.to_dict(),
        )]

    def _check_metric_drops(self, snap: PipelineSnapshot) -> List[Incident]:
        counts = self._recent_counts(snap)
        if counts is None:
            return []
        collected, _, dropped = counts
        drop_rate = dropped / max(1, collected)
        if drop_rate < _DROP_RATIO:
            return []
        score = min(1.0, drop_rate / 0.10)
        return [Incident(
            anomaly_type=AnomalyType.DROP,
            severity=Severity.from_score(score),
            severity_score=score,
            plugin="pipeline",
            metric="metrics_dropped",
            description=f"Dropping {drop_rate:.1%} of metrics ({dropped} dropped)",
            context=snap.to_dict(),
        )]

    def _check_plugin_health(self, snap: PipelineSnapshot) -> List[Incident]:
        incidents = []
        for name, state in snap.plugin_states.items():
            if state == "error":
                err_count = snap.plugin_errors.get(name, 0)
                score = min(1.0, 0.5 + err_count * 0.05)
                incidents.append(Incident(
                    anomaly_type=AnomalyType.PLUGIN_DOWN,
                    severity=Severity.from_score(score),
                    severity_score=score,
                    plugin=name,
                    metric="plugin_state",
                    description=f"Plugin '{name}' is in error state (errors={err_count})",
                    context=snap.to_dict(),
                ))
        return incidents

    def _check_ml_anomalies(self, snap: PipelineSnapshot) -> List[Incident]:
        """Apply ML-based anomaly detection on throughput and error metrics."""
        incidents: List[Incident] = []

        if not self._ml_detector or not ML_AVAILABLE:
            return incidents

        try:
            # Track throughput history for ML detector
            self._throughput_history.append(snap.throughput_per_second)

            # Keep sliding window
            if len(self._throughput_history) > 100:
                self._throughput_history.pop(0)

            # Train detector on sufficient history
            if len(self._throughput_history) >= 20:
                self._ml_detector.fit(self._throughput_history)

            # Check throughput anomaly
            if len(self._throughput_history) >= 20:
                anomaly_result = self._ml_detector.predict(snap.throughput_per_second)
                if anomaly_result.is_anomaly and anomaly_result.score >= 0.7:
                    incidents.append(Incident(
                        anomaly_type=AnomalyType.THROUGHPUT_DROP,
                        severity=Severity.from_score(anomaly_result.score),
                        severity_score=anomaly_result.score,
                        plugin="pipeline",
                        metric="throughput_per_second",
                        description=(
                            f"ML detector ({anomaly_result.method}) found anomaly in "
                            f"throughput (score={anomaly_result.score:.2f}): "
                            f"{snap.throughput_per_second:.0f}/s"
                        ),
                        context={
                            **snap.to_dict(),
                            "ml_metadata": anomaly_result.metadata,
                        },
                        tags=["ml-detection"],
                    ))

            # Check error rate anomaly
            if snap.metrics_collected > 0:
                error_rate = snap.error_counts.get("total", 0) / snap.metrics_collected
                # Build error rate history if not present
                if not hasattr(self, '_error_rate_history'):
                    self._error_rate_history = []

                self._error_rate_history.append(error_rate)
                if len(self._error_rate_history) > 100:
                    self._error_rate_history.pop(0)

                # Train ML detector on error rates
                if len(self._error_rate_history) >= 20:
                    error_detector = StatisticalDetector(sigma_threshold=2.5) if ML_AVAILABLE else None
                    if error_detector:
                        error_detector.fit(self._error_rate_history)
                        error_anomaly = error_detector.predict(error_rate)
                        if error_anomaly.is_anomaly and error_anomaly.score >= 0.7:
                            incidents.append(Incident(
                                anomaly_type=AnomalyType.ERROR_RATE,
                                severity=Severity.from_score(error_anomaly.score),
                                severity_score=error_anomaly.score,
                                plugin="pipeline",
                                metric="error_rate",
                                description=(
                                    f"ML detector found anomaly in error rate "
                                    f"(score={error_anomaly.score:.2f}): "
                                    f"{error_rate:.1%}"
                                ),
                                context={
                                    **snap.to_dict(),
                                    "ml_metadata": error_anomaly.metadata,
                                },
                                tags=["ml-detection"],
                            ))

        except Exception as e:
            logger.error(f"Error in ML anomaly detection: {e}")

        return incidents

    def _update_baseline(self, snap: PipelineSnapshot) -> None:
        # Use a warm-up of 5 snapshots before setting a baseline
        history = list(self._history)
        if len(history) < 5:
            return
        if self._baseline_throughput is None:
            self._baseline_throughput = sum(s.throughput_per_second for s in history) / len(history)
        else:
            # Exponential moving average — slowly adapts to sustained changes
            alpha = 0.05
            self._baseline_throughput = (
                alpha * snap.throughput_per_second + (1 - alpha) * self._baseline_throughput
            )
