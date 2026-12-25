"""
V2Adapter — bridges TelegrafPyV2's stats model to the PipelineSnapshot model
expected by SystemObserver.

TelegrafPyV2 uses MetricBuffer + AsyncOutputManager (not PipelineOrchestrator),
so SystemObserver cannot be used directly. This adapter translates between the two.
"""

import logging
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List

from extensions.agentic.observation.models import PipelineSnapshot


class V2PipelineAdapter:
    """
    Wraps a TelegrafPyV2 instance and presents the same interface that
    SystemObserver expects from a PipelineOrchestrator + PluginManager pair.

    SystemObserver calls:
      pipeline.get_stats()   → PipelineStats-like object
      pipeline.get_status()  → dict
      pipeline.max_queue_size → int
      plugin_manager.get_all_plugins() → Dict[str, PluginInfo]
      plugin_manager.get_performance_metrics() → dict
    """

    def __init__(self, agent: Any):
        """
        Args:
            agent: A TelegrafPyV2 instance.
        """
        self._agent = agent
        self.max_queue_size = 10_000   # default; overridden from buffer config if available

    def setup(self) -> tuple:
        """What decides how many metrics to expect: the plugins' settings and which are paused."""
        loaded = getattr(self._agent, "_loaded", {})
        manager = self._agent.plugin_manager
        return (
            {name: (p.plugin_type, p.config, p.default_interval) for name, p in list(loaded.items())},
            {name for name, info in (manager.get_all_plugins() if manager else {}).items()
             if info.state.value == "paused"},
        )

    @property
    def output_timeout(self) -> float:
        manager = self._agent.output_manager
        return manager.output_timeout if manager else 0.0

    def output_write_seconds(self, active_secs: float) -> Dict[str, float]:
        """Average write time of the enabled outputs that tried to write in the last `active_secs`."""
        manager = self._agent.output_manager
        since = time.time() - active_secs
        return {name: s.avg_write_time for name, s in (manager.get_output_stats() if manager else {}).items()
                if s.state.value != "disabled" and max(s.last_success_time, s.last_error_time) >= since}

    def disk_used(self) -> Dict[str, float]:
        """How full the disks are that the agent writes to: file outputs, undelivered metrics, log."""
        manager = self._agent.output_manager
        folders = {Path(o.file_path).parent for o in (manager.outputs if manager else ())
                   if getattr(o, "file_path", None)}
        if manager and manager.undelivered_path:
            folders.add(manager.undelivered_path)
        folders |= {Path(h.baseFilename).parent for h in logging.getLogger().handlers
                    if isinstance(h, logging.FileHandler)}
        used = {}
        for folder in folders:
            try:
                disk = shutil.disk_usage(folder)
            except OSError:  # not there (yet)
                continue
            if disk.total:
                # Not disk.used: on a Mac that is only one of the volumes that share the disk
                used[str(folder.absolute())] = 1 - disk.free / disk.total
        return used

    @staticmethod
    def _errors(status: Dict[str, Any]) -> Dict[str, int]:
        """`total` also has metrics dropped by a full buffer. Those of inputs, processors and
        aggregators start again at 0 when the plugin is restarted, the others do not."""
        errors = {"total": status.get("internal_metrics", {}).get("errors", 0),
                  "input": 0, "processor": 0, "aggregator": 0,
                  "output": status.get("outputs", {}).get("total_errors", 0)}
        for plugin in status.get("plugins", {}).get("plugin_details", {}).values():
            if plugin["type"] in ("input", "processor", "aggregator"):
                errors[plugin["type"]] += plugin["error_count"]
        return errors

    # ── Pipeline-like interface ────────────────────────────────────────────────

    def get_stats(self) -> "_FakeStats":
        status = self._agent.get_status()
        m = status.get("internal_metrics", {})
        buf = status.get("buffer", {})
        errors = self._errors(status)
        return _FakeStats(
            metrics_collected=m.get("total_metrics_received", 0),
            metrics_written=m.get("total_metrics_sent", 0),
            metrics_dropped=buf.get("total_dropped", 0),
            errors_count=errors["total"],
            input_errors=errors["input"],
            processor_errors=errors["processor"],
            aggregator_errors=errors["aggregator"],
            output_errors=errors["output"],
            start_time=m.get("start_time", time.time()),
        )

    def get_status(self) -> Dict[str, Any]:
        status = self._agent.get_status()
        m = status.get("internal_metrics", {})
        buf = status.get("buffer", {})

        uptime = time.time() - m.get("start_time", time.time())
        throughput = m.get("total_metrics_received", 0) / max(1.0, uptime)

        return {
            "state": "running" if status.get("running") else "stopped",
            "uptime_seconds": uptime,
            "metrics_collected": m.get("total_metrics_received", 0),
            "metrics_written": m.get("total_metrics_sent", 0),
            "metrics_dropped": buf.get("total_dropped", 0),
            "throughput_per_second": throughput,
            "queue_size": buf.get("total_buffered", 0),
            "errors": self._errors(status),
            "components": {
                "inputs": len(self._agent.input_plugins),
                "processors": len(self._agent.processor_plugins),
                "aggregators": len(self._agent.aggregator_plugins),
                "outputs": len(self._agent.output_plugins),
            },
        }


class V2PluginManagerAdapter:
    """Wraps TelegrafPyV2's PluginManager with the interface SystemObserver needs."""

    def __init__(self, agent: Any):
        self._agent = agent

    def get_all_plugins(self) -> Dict[str, Any]:
        if self._agent.plugin_manager:
            return self._agent.plugin_manager.get_all_plugins()
        return {}

    def get_performance_metrics(self) -> Dict[str, Any]:
        if self._agent.plugin_manager:
            return self._agent.plugin_manager.get_performance_metrics()
        return {"total_plugins": 0, "running_plugins": 0, "error_plugins": 0, "plugin_details": {}}

    def failing_plugins(self) -> List[str]:
        return self._agent.failing_plugins()

    # These act on the running pipeline, so they belong to the agent
    def pause_plugin(self, name: str) -> bool:
        return self._agent.pause_plugin(name)

    def resume_plugin(self, name: str) -> bool:
        return self._agent.resume_plugin(name)

    def restart_plugin(self, name: str) -> bool:
        return self._agent.restart_plugin(name)

    def get_plugin_info(self, name: str):
        if self._agent.plugin_manager:
            return self._agent.plugin_manager.get_plugin_info(name)
        return None


class _FakeStats:
    """Minimal duck-type of PipelineStats for the V2 adapter."""

    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)
        self.start_time = kwargs.get("start_time", time.time())

    @property
    def uptime_seconds(self) -> float:
        return time.time() - self.start_time

    @property
    def metrics_per_second(self) -> float:
        uptime = self.uptime_seconds
        return self.metrics_collected / uptime if uptime > 0 else 0.0
