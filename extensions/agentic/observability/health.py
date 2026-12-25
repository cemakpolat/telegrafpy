"""
Health checker — used by GET /health to report liveness/readiness.
"""

from base import __version__
import time
from typing import Any, Dict


class HealthChecker:
    """Inspect AgenticExtension internals and return a structured health report."""

    def __init__(self, agentic_ext):
        self._ext = agentic_ext
        self._start_time = time.time()

    def check(self) -> Dict[str, Any]:
        checks = {}
        any_error = False
        any_degraded = False

        # The pipeline itself: inputs that cannot read, outputs that cannot deliver.
        # Only the number, because this needs no API key; the log has the names
        try:
            failing = len(self._ext.observer._plugin_manager.failing_plugins())
            checks["plugins"] = {"status": "failing" if failing else "ok", "failing": failing}
            any_degraded = failing > 0
        except Exception as exc:
            checks["plugins"] = {"status": "error", "detail": str(exc)}
            any_degraded = True

        # Episodic memory
        try:
            self._ext.episodic_memory.stats()
            checks["episodic_memory"] = {"status": "ok"}
        except Exception as exc:
            checks["episodic_memory"] = {"status": "error", "detail": str(exc)}
            any_error = True

        # Monitoring agent
        thread = getattr(self._ext.monitoring_agent, "_thread", None)
        running = thread is not None and thread.is_alive()
        checks["monitoring_agent"] = {"status": "ok" if running else "stopped"}
        if not running:
            any_degraded = True

        # Orchestrator
        orch_running = getattr(self._ext.orchestrator, "_running", False)
        checks["orchestrator"] = {"status": "ok" if orch_running else "stopped"}
        if not orch_running:
            any_degraded = True

        # Observer snapshot freshness
        history = list(getattr(self._ext.observer, "_history", []))
        if not history:
            checks["observer"] = {"status": "warn", "detail": "no snapshots yet"}
            any_degraded = True
        else:
            last_snap = history[-1]
            age = time.time() - last_snap.timestamp
            if age > 120:
                checks["observer"] = {
                    "status": "warn",
                    "detail": f"last snapshot {age:.0f}s ago",
                    "last_snapshot_age_secs": round(age, 1),
                }
                any_degraded = True
            else:
                checks["observer"] = {
                    "status": "ok",
                    "last_snapshot_age_secs": round(age, 1),
                }

        # Tool registry
        try:
            count = len(self._ext.tool_registry.list_names())
            checks["tool_registry"] = {"status": "ok", "count": count}
        except Exception as exc:
            checks["tool_registry"] = {"status": "error", "detail": str(exc)}
            any_degraded = True

        # Open incident count
        try:
            open_incidents = len(self._ext.episodic_memory.list_open())
        except Exception:
            open_incidents = -1

        if any_error:
            overall = "unhealthy"
        elif any_degraded:
            overall = "degraded"
        else:
            overall = "healthy"

        return {
            "status": overall,
            "checks": checks,
            "open_incidents": open_incidents,
            "uptime_seconds": round(time.time() - self._start_time, 1),
            "version": __version__,
        }
