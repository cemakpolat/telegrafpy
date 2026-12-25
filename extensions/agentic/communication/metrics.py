"""
Agent metrics — Prometheus-compatible counters and gauges.

Tracked metrics:
  agentic_incidents_total{severity, anomaly_type}   counter
  agentic_incidents_open                            gauge
  agentic_tool_calls_total{tool, agent, success}   counter
  agentic_tool_duration_seconds{tool}               histogram (buckets)
  agentic_react_steps_total{agent}                 counter
  agentic_incidents_resolved_total                  counter
  agentic_gate_requests_total{verdict}              counter
  agentic_observer_snapshots_total                  counter

Pushgateway support:
  Call metrics.start_push(gateway_url, job, interval_secs) once at startup.
  This spawns a daemon thread that POSTs metrics to the Prometheus Pushgateway
  on the configured interval, so metrics survive telegrafpy restarts.
"""

import logging
import threading
import time
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


class Counter:
    """Thread-safe integer counter."""
    def __init__(self):
        self._value = 0
        self._lock = threading.Lock()

    def inc(self, n: int = 1) -> None:
        with self._lock:
            self._value += n

    def get(self) -> int:
        with self._lock:
            return self._value


class Gauge:
    """Thread-safe float gauge (can go up and down)."""
    def __init__(self, initial: float = 0.0):
        self._value = initial
        self._lock = threading.Lock()

    def set(self, v: float) -> None:
        with self._lock:
            self._value = v

    def inc(self, n: float = 1.0) -> None:
        with self._lock:
            self._value += n

    def dec(self, n: float = 1.0) -> None:
        with self._lock:
            self._value -= n

    def get(self) -> float:
        with self._lock:
            return self._value


class Histogram:
    """Minimal latency histogram with fixed buckets (seconds)."""
    BUCKETS = (0.1, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0, float("inf"))

    def __init__(self):
        self._counts = {b: 0 for b in self.BUCKETS}
        self._sum = 0.0
        self._total = 0
        self._lock = threading.Lock()

    def observe(self, seconds: float) -> None:
        with self._lock:
            self._sum += seconds
            self._total += 1
            for b in self.BUCKETS:
                if seconds <= b:
                    self._counts[b] += 1

    def snapshot(self) -> Dict:
        with self._lock:
            return {
                "buckets": dict(self._counts),
                "sum": self._sum,
                "count": self._total,
            }


class AgentMetrics:
    """
    Central metrics registry.  Import and use the module-level singleton `metrics`.

    All methods are thread-safe.  Call render_prometheus() to get the text output
    for the /metrics endpoint.
    """

    def __init__(self):
        # Counters with label dimensions stored as (label_tuple → Counter)
        self._incidents_total: Dict[Tuple, Counter] = defaultdict(Counter)
        self._tool_calls_total: Dict[Tuple, Counter] = defaultdict(Counter)
        self._react_steps_total: Dict[str, Counter] = defaultdict(Counter)
        self._gate_requests_total: Dict[str, Counter] = defaultdict(Counter)
        self._snapshots_total = Counter()
        self._incidents_resolved_total = Counter()

        # Gauges
        self.incidents_open = Gauge(0.0)

        # Histograms (per tool name)
        self._tool_duration: Dict[str, Histogram] = defaultdict(Histogram)

        self._start_time = time.time()
        self._lock = threading.Lock()

    # ── Record methods (called by agents/observer) ─────────────────────────────

    def record_incident_detected(self, severity: str, anomaly_type: str) -> None:
        self._incidents_total[(severity, anomaly_type)].inc()
        self.incidents_open.inc()

    def record_incident_resolved(self) -> None:
        self._incidents_resolved_total.inc()
        self.incidents_open.dec()

    def record_tool_call(self, tool: str, agent: str, success: bool, duration_secs: float) -> None:
        self._tool_calls_total[(tool, agent, str(success).lower())].inc()
        self._tool_duration[tool].observe(duration_secs)

    def record_react_step(self, agent: str) -> None:
        self._react_steps_total[agent].inc()

    def record_gate_request(self, verdict: str) -> None:
        # verdict: "approved" | "rejected" | "timeout"
        self._gate_requests_total[verdict].inc()

    def record_snapshot(self) -> None:
        self._snapshots_total.inc()

    # ── Prometheus text format ─────────────────────────────────────────────────

    def render_prometheus(self) -> str:
        lines: List[str] = []
        uptime = time.time() - self._start_time

        def _label(**kv) -> str:
            parts = [f'{k}="{v}"' for k, v in kv.items()]
            return "{" + ",".join(parts) + "}"

        # agentic_uptime_seconds
        lines += [
            "# HELP agentic_uptime_seconds Seconds since AgenticExtension started",
            "# TYPE agentic_uptime_seconds gauge",
            f"agentic_uptime_seconds {uptime:.2f}",
        ]

        # agentic_incidents_total
        lines += [
            "# HELP agentic_incidents_total Total incidents detected by MonitoringAgent",
            "# TYPE agentic_incidents_total counter",
        ]
        for (sev, atype), c in self._incidents_total.items():
            lines.append(f'agentic_incidents_total{_label(severity=sev, anomaly_type=atype)} {c.get()}')

        # agentic_incidents_open
        lines += [
            "# HELP agentic_incidents_open Currently open (unresolved) incidents",
            "# TYPE agentic_incidents_open gauge",
            f"agentic_incidents_open {max(0, self.incidents_open.get()):.0f}",
        ]

        # agentic_incidents_resolved_total
        lines += [
            "# HELP agentic_incidents_resolved_total Total incidents resolved",
            "# TYPE agentic_incidents_resolved_total counter",
            f"agentic_incidents_resolved_total {self._incidents_resolved_total.get()}",
        ]

        # agentic_tool_calls_total
        lines += [
            "# HELP agentic_tool_calls_total Total tool invocations by agent",
            "# TYPE agentic_tool_calls_total counter",
        ]
        for (tool, agent, success), c in self._tool_calls_total.items():
            lines.append(f'agentic_tool_calls_total{_label(tool=tool, agent=agent, success=success)} {c.get()}')

        # agentic_tool_duration_seconds (histogram)
        lines += [
            "# HELP agentic_tool_duration_seconds Tool execution latency",
            "# TYPE agentic_tool_duration_seconds histogram",
        ]
        for tool, hist in self._tool_duration.items():
            snap = hist.snapshot()
            cumulative = 0
            for le, count in sorted(snap["buckets"].items()):
                cumulative += count
                le_str = "+Inf" if le == float("inf") else str(le)
                lines.append(f'agentic_tool_duration_seconds_bucket{_label(tool=tool, le=le_str)} {cumulative}')
            lines.append(f'agentic_tool_duration_seconds_sum{_label(tool=tool)} {snap["sum"]:.4f}')
            lines.append(f'agentic_tool_duration_seconds_count{_label(tool=tool)} {snap["count"]}')

        # agentic_react_steps_total
        lines += [
            "# HELP agentic_react_steps_total Total ReAct loop steps taken per agent",
            "# TYPE agentic_react_steps_total counter",
        ]
        for agent, c in self._react_steps_total.items():
            lines.append(f'agentic_react_steps_total{_label(agent=agent)} {c.get()}')

        # agentic_gate_requests_total
        lines += [
            "# HELP agentic_gate_requests_total Human gate requests by verdict",
            "# TYPE agentic_gate_requests_total counter",
        ]
        for verdict, c in self._gate_requests_total.items():
            lines.append(f'agentic_gate_requests_total{_label(verdict=verdict)} {c.get()}')

        # agentic_observer_snapshots_total
        lines += [
            "# HELP agentic_observer_snapshots_total Total pipeline snapshots taken",
            "# TYPE agentic_observer_snapshots_total counter",
            f"agentic_observer_snapshots_total {self._snapshots_total.get()}",
        ]

        return "\n".join(lines) + "\n"

    def as_dict(self) -> dict:
        """Return a summary dict for the /api/status endpoint."""
        return {
            "uptime_seconds": round(time.time() - self._start_time, 1),
            "incidents_detected": sum(c.get() for c in self._incidents_total.values()),
            "incidents_open": max(0, int(self.incidents_open.get())),
            "incidents_resolved": self._incidents_resolved_total.get(),
            "tool_calls": sum(c.get() for c in self._tool_calls_total.values()),
            "react_steps": sum(c.get() for c in self._react_steps_total.values()),
            "snapshots": self._snapshots_total.get(),
        }

    # ── Prometheus Pushgateway ─────────────────────────────────────────────────

    def start_push(
        self,
        gateway_url: str,
        job: str = "telegrafpy",
        interval_secs: float = 15.0,
        instance: str = "",
    ) -> None:
        """Start a background thread that pushes metrics to a Prometheus Pushgateway.

        This keeps metrics alive across telegrafpy restarts.  Call once at startup.

        Args:
            gateway_url: Base URL of the pushgateway, e.g. "http://pushgateway:9091"
            job:         Pushgateway job label (default: "telegrafpy")
            interval_secs: How often to push (default: 15 s)
            instance:    Optional instance label (defaults to hostname)
        """
        if not gateway_url:
            return

        import socket
        inst = instance or socket.gethostname()
        self._push_stop = threading.Event()

        def _push_loop() -> None:
            while not self._push_stop.is_set():
                self._push_once(gateway_url, job, inst)
                self._push_stop.wait(interval_secs)

        t = threading.Thread(target=_push_loop, name="metrics-push", daemon=True)
        t.start()
        logger.info("Prometheus Pushgateway push started → %s (job=%s, every=%ss)", gateway_url, job, interval_secs)

    def stop_push(self) -> None:
        """Stop the Pushgateway push thread."""
        stop = getattr(self, "_push_stop", None)
        if stop:
            stop.set()

    def _push_once(self, gateway_url: str, job: str, instance: str) -> None:
        """POST current metrics to the Pushgateway."""
        try:
            import urllib.request
            body = self.render_prometheus().encode()
            url = f"{gateway_url.rstrip('/')}/metrics/job/{job}/instance/{instance}"
            req = urllib.request.Request(url, data=body, method="PUT")
            req.add_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            with urllib.request.urlopen(req, timeout=5) as resp:
                if resp.status not in (200, 202):
                    logger.warning("Pushgateway returned %s", resp.status)
        except Exception as exc:
            logger.debug("Pushgateway push failed: %s", exc)


# Module-level singleton
metrics = AgentMetrics()
