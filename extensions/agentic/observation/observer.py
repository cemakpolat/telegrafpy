"""SystemObserver — bridges the existing pipeline to the agentic layer."""

import logging
import math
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
_THROUGHPUT_WINDOW_SECS = 300   # throughput covers the last 5 minutes
_LEARN_WINDOWS = 6              # windows to watch before judging throughput
_NORMAL_MEMORY_SECS = 24 * 3600 # the baseline is the lowest throughput of this time
_NEW_NORMAL_SECS = 6 * 3600     # a lower throughput is the new normal after this, unless it is 0
_ERROR_RATE_THRESHOLD = 0.05    # alert if errors/collected > 5%
_QUEUE_FILL_RATIO = 0.85        # alert if queue > 85% full
_DROP_RATIO = 0.02              # alert if dropped/collected > 2%
_RATE_WINDOW_SECS = 300         # error and drop rates cover the last 5 minutes
_SLOW_OUTPUT_RATIO = 0.20       # alert if a write takes >20% of the output timeout on average
# ponytail: a share, whatever the size; add a limit in GB if large disks raise false alarms
_DISK_USED_RATIO = 0.85         # alert if a disk the agent writes to is >85% full
_BAD_DATA_RATIO = 0.10          # alert if >=10% of the metrics with one name are bad
# ponytail: a source that reports less than 3 times in 5 minutes is never judged
_BAD_DATA_MIN = 3               # but not for one or two of them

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
        self.throughput_window_secs: float = _THROUGHPUT_WINDOW_SECS
        # Snapshots come from the monitoring loop and from API requests
        self._rates_lock = threading.Lock()
        self._counts: Deque[tuple] = deque()     # (time, collected, errors, dropped)
        self._recent: Optional[tuple] = None     # collected, errors, dropped in the last minutes
        self._setup: Any = None
        self._setup_since = 0.0
        self._normal: Deque[list] = deque()      # [time, lowest rate around then]
        self._normal_since: Optional[float] = None
        self._low_since: Optional[float] = None
        self._baseline_throughput: Optional[float] = None
        # Latest collected value of every series, least recently updated first
        self._latest: "OrderedDict[tuple, Dict[str, Any]]" = OrderedDict()
        self._latest_lock = threading.Lock()
        self._numeric: Dict[tuple, set] = {}     # series → fields that have been numbers
        # (minute, {metric name: [all, bad, what is wrong with the last bad one]})
        self._quality: Deque[tuple] = deque()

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
        states = {n: p.state.value for n, p in plugins.items()}
        # The agent's plugins stay "running" when they fail; some could not even be created
        states.update({n: "error" for n in getattr(self._plugin_manager, "failing_plugins", list)()
                       if states.get(n) != "paused"})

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
            plugin_states=states,
            plugin_errors={n: p.error_count for n, p in plugins.items()},
            component_counts=status.get("components", {}),
            output_write_seconds=getattr(self._pipeline, "output_write_seconds", lambda secs: {})(_RATE_WINDOW_SECS),
            disk_used=getattr(self._pipeline, "disk_used", dict)(),
        )
        with self._rates_lock:
            self._update_rates(snap, time.monotonic())
        self._history.append(snap)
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
        incidents.extend(self._check_slow_outputs(snap))
        incidents.extend(self._check_disk_pressure(snap))
        incidents.extend(self._check_bad_data(snap))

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
        minute = int(time.monotonic() // 60)
        with self._latest_lock:
            if not self._quality or self._quality[-1][0] != minute:
                self._quality.append((minute, {}))
            while minute - self._quality[0][0] >= _RATE_WINDOW_SECS / 60:
                self._quality.popleft()
            quality = self._quality[-1][1]
            for m in metrics:
                tags = dict(m.tags or {})
                key = (m.name, frozenset((k, str(v)) for k, v in tags.items()))
                if m.name in quality or len(quality) < _MAX_SERIES:
                    counts = quality.setdefault(m.name, [0, 0, ""])
                    counts[0] += 1
                    problem = self._problem(m.fields, self._numeric.setdefault(key, set()))
                    if problem:
                        counts[1] += 1
                        counts[2] = f"{problem}, tags {tags}"
                # Copied: later pipeline stages may modify the metric
                self._latest[key] = {"name": m.name, "tags": tags, "fields": dict(m.fields),
                                     "timestamp": m.timestamp, "received_at": now}
                self._latest.move_to_end(key)
            while len(self._latest) > _MAX_SERIES:
                oldest, _ = self._latest.popitem(last=False)
                self._numeric.pop(oldest, None)

    @staticmethod
    def _problem(fields: Dict[str, Any], numeric: set) -> str:
        """What makes a metric useless for a database, or "". A single empty field is normal: many
        sources lack some values. `numeric`: the fields of this series that have been numbers."""
        problem = ""
        for name, value in fields.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if math.isfinite(value):
                    numeric.add(name)
                else:
                    problem = f"field '{name}' is {value}"
            elif isinstance(value, str) and name in numeric:
                problem = f"field '{name}' is text, but was a number before"
        if all(value is None for value in fields.values()):
            problem = "no values"
        return problem

    def latest_metrics(self) -> List[Dict[str, Any]]:
        """The newest value of each series, in no particular order."""
        with self._latest_lock:
            return list(self._latest.values())

    # ── Rule-based detectors ───────────────────────────────────────────────────

    def _check_throughput_drop(self, snap: PipelineSnapshot) -> List[Incident]:
        baseline = self._baseline_throughput  # another thread may change it
        if not baseline:
            return []
        ratio = snap.throughput_per_second / baseline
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
                f"({snap.throughput_per_second:.1f}/s vs baseline {baseline:.1f}/s)"
            ),
            context=snap.to_dict(),
        )]

    def _check_error_rate(self, snap: PipelineSnapshot) -> List[Incident]:
        if self._recent is None:
            return []
        collected, errors, _ = self._recent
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
        if self._recent is None:
            return []
        collected, _, dropped = self._recent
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

    def _check_slow_outputs(self, snap: PipelineSnapshot) -> List[Incident]:
        """Judged by the timeout: writes that reach it fail, and their metrics start to pile up"""
        incidents = []
        timeout = getattr(self._pipeline, "output_timeout", 0.0)
        for name, seconds in snap.output_write_seconds.items():
            if not timeout or seconds < _SLOW_OUTPUT_RATIO * timeout:
                continue
            score = min(1.0, 0.5 + 0.5 * seconds / timeout)  # 0.6 at the threshold, 1 at the timeout
            incidents.append(Incident(
                anomaly_type=AnomalyType.SLOW_OUTPUT,
                severity=Severity.from_score(score),
                severity_score=score,
                plugin=name,
                metric="output_write_seconds",
                description=f"Output '{name}' is slow: a write takes {seconds:.1f}s on average (timeout {timeout:g}s)",
                context=snap.to_dict(),
            ))
        return incidents

    def _check_disk_pressure(self, snap: PipelineSnapshot) -> List[Incident]:
        """One incident for the fullest disk: the folders are often on the same one"""
        folder, used = max(snap.disk_used.items(), key=lambda item: item[1], default=("", 0.0))
        if used < _DISK_USED_RATIO:
            return []
        return [Incident(
            anomaly_type=AnomalyType.DISK_PRESSURE,
            severity=Severity.from_score(used),
            severity_score=used,
            plugin="pipeline",
            metric="disk_used",
            description=f"The disk with {folder} is {used:.0%} full",
            context=snap.to_dict(),
        )]

    def _check_bad_data(self, snap: PipelineSnapshot) -> List[Incident]:
        """By metric name, or one broken sensor would go unnoticed among many good metrics.
        Worst first: the monitoring agent opens one incident, for the first that is not silenced."""
        since = time.monotonic() // 60 - _RATE_WINDOW_SECS / 60
        total: Dict[str, list] = {}
        with self._latest_lock:
            for minute, quality in self._quality:
                if minute <= since:
                    continue
                for name, (count, bad, problem) in quality.items():
                    sums = total.setdefault(name, [0, 0, ""])
                    sums[0] += count
                    sums[1] += bad
                    sums[2] = problem or sums[2]
        incidents = []
        for name, (count, bad, problem) in total.items():
            if bad < _BAD_DATA_MIN or bad / count < _BAD_DATA_RATIO:
                continue
            score = 0.6 + 0.25 * bad / count
            incidents.append(Incident(
                anomaly_type=AnomalyType.BAD_DATA,
                severity=Severity.from_score(score),
                severity_score=score,
                plugin="pipeline",
                metric=name,
                description=f"{bad} of {count} recent '{name}' metrics are bad, for example: {problem}",
                context=snap.to_dict(),
            ))
        return sorted(incidents, key=lambda i: -i.severity_score)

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

    def _update_rates(self, snap: PipelineSnapshot, now: float) -> None:
        """Work out the recent rates, and the throughput below which something is wrong.

        The counters run since the start: judged by those, an old problem would never end
        and a new one would go unnoticed. `now` is monotonic, so that neither a corrected
        clock nor a suspended computer looks like a drop.

        Normal throughput is the lowest rate of the last day, not the mean: sources that
        report in batches or only now and then have quiet minutes every day.
        ponytail: a drop at a busy hour to a level that is usual at night goes unnoticed;
        a normal range per hour of the day would find it, but needs days to learn.
        """
        window = self.throughput_window_secs
        counts = (now, snap.metrics_collected, snap.error_counts.get("total", 0), snap.metrics_dropped)

        # Another configuration or a paused plugin: what was normal no longer counts
        setup = getattr(self._pipeline, "setup", lambda: None)()
        if setup != self._setup or not self._counts:
            self._setup, self._setup_since = setup, now
            self._forget_normal()
            self._counts.append(counts)
        elif now - self._counts[-1][0] >= window / 30:
            self._counts.append(counts)
        while len(self._counts) > 1 and now - self._counts[1][0] >= max(window, _RATE_WINDOW_SECS):
            self._counts.popleft()

        def since(secs: float, start: float = float("-inf")) -> tuple:
            """The counters `secs` ago, or as far back as is known"""
            known = [c for c in self._counts if c[0] >= start]
            old = [c for c in known if now - c[0] >= secs]
            return old[-1] if old else known[0]

        ref = since(_RATE_WINDOW_SECS)
        if ref[0] < now:
            self._recent = tuple(max(0, new - old) for new, old in zip(counts[1:], ref[1:]))
        else:  # first snapshot: only the totals are known
            self._recent = counts[1:] if snap.metrics_collected else None

        ref = since(window, self._setup_since)
        if ref[0] == now:
            return
        rate = max(0, snap.metrics_collected - ref[1]) / (now - ref[0])
        snap.throughput_per_second = rate
        if now - ref[0] >= window:
            self._update_baseline(rate, now)

    def _forget_normal(self) -> None:
        self._normal.clear()
        self._normal_since = self._low_since = self._baseline_throughput = None

    def _update_baseline(self, rate: float, now: float) -> None:
        window = self.throughput_window_secs
        if self._normal_since is None:
            self._normal_since = now
        while self._normal and now - self._normal[0][0] > _NORMAL_MEMORY_SECS:
            self._normal.popleft()
        # The latest values may already belong to a drop that is still building up
        settled = [low for ts, low in self._normal if now - ts >= window]
        learned = settled and now - self._normal_since >= _LEARN_WINDOWS * window
        self._baseline_throughput = min(settled) if learned else None

        if learned and rate < (1 - _THROUGHPUT_DROP_RATIO) * self._baseline_throughput:
            while self._normal and now - self._normal[-1][0] < window:
                self._normal.pop()
            self._low_since = self._low_since or now
            if rate > 0 and now - self._low_since > _NEW_NORMAL_SECS:
                logger.info("Throughput has been lower for hours: taking %.1f/s as normal", rate)
                self._forget_normal()
            return
        self._low_since = None
        if self._normal and now - self._normal[-1][0] < window / 5:
            self._normal[-1][1] = min(self._normal[-1][1], rate)
        else:
            self._normal.append([now, rate])
