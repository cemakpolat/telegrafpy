"""
MockPipeline — lightweight fake pipeline for testing agents without real infrastructure.

Provides controllable stats so you can inject anomalies (throughput drops, error spikes,
queue pressure) and watch agents respond in real time.
"""

import random
import time
from dataclasses import dataclass, field
from enum import Enum
from types import SimpleNamespace
from typing import Any, Dict, List, Optional


# ── Minimal stand-ins for core.plugin_manager types ───────────────────────────

class PluginState(Enum):
    RUNNING = "running"
    PAUSED = "paused"
    ERROR = "error"
    STOPPED = "stopped"


@dataclass
class FakePluginInfo:
    name: str
    plugin_type: str
    class_name: str
    state: PluginState = PluginState.RUNNING
    error_count: int = 0
    last_error: str = ""
    metrics_processed: int = 0
    start_time: float = field(default_factory=time.time)
    config: Dict[str, Any] = field(default_factory=dict)
    # What reconfigure_plugin can change
    instance: Any = field(default_factory=lambda: SimpleNamespace(interval=10, timeout=5))


class MockPluginManager:
    """Mimics the PluginManager interface expected by SystemObserver and plugin_tools."""

    def __init__(self):
        self.plugins: Dict[str, FakePluginInfo] = {
            "input_cpu": FakePluginInfo("input_cpu", "input", "CpuInput"),
            "input_memory": FakePluginInfo("input_memory", "input", "MemoryInput"),
            "input_disk": FakePluginInfo("input_disk", "input", "DiskInput"),
            "output_influxdb": FakePluginInfo("output_influxdb", "output", "InfluxDBOutput"),
            "output_console": FakePluginInfo("output_console", "output", "ConsoleOutput"),
        }

    def failing_plugins(self) -> list:
        return [n for n, p in self.plugins.items() if p.state == PluginState.ERROR]

    def get_all_plugins(self) -> Dict[str, FakePluginInfo]:
        return self.plugins.copy()

    def get_plugin_info(self, name: str) -> Optional[FakePluginInfo]:
        return self.plugins.get(name)

    def get_performance_metrics(self) -> Dict[str, Any]:
        details = {
            name: {
                "type": p.plugin_type,
                "class": p.class_name,
                "state": p.state.value,
                "uptime_seconds": time.time() - p.start_time,
                "metrics_processed": p.metrics_processed,
                "error_count": p.error_count,
                "last_error": p.last_error,
                "last_health_check": time.time(),
            }
            for name, p in self.plugins.items()
        }
        running = sum(1 for p in self.plugins.values() if p.state == PluginState.RUNNING)
        errored = sum(1 for p in self.plugins.values() if p.state == PluginState.ERROR)
        return {
            "total_plugins": len(self.plugins),
            "running_plugins": running,
            "error_plugins": errored,
            "plugin_details": details,
        }

    def pause_plugin(self, name: str) -> bool:
        if name in self.plugins and self.plugins[name].state == PluginState.RUNNING:
            self.plugins[name].state = PluginState.PAUSED
            return True
        return False

    def resume_plugin(self, name: str) -> bool:
        if name in self.plugins and self.plugins[name].state == PluginState.PAUSED:
            self.plugins[name].state = PluginState.RUNNING
            return True
        return False

    def restart_plugin(self, name: str) -> bool:
        if name in self.plugins:
            self.plugins[name].state = PluginState.RUNNING
            self.plugins[name].error_count = 0
            self.plugins[name].last_error = ""
            return True
        return False

    # ── Anomaly injection ──────────────────────────────────────────────────────

    def inject_plugin_error(self, name: str, error_msg: str = "simulated error") -> None:
        if name not in self.plugins:
            self.plugins[name] = FakePluginInfo(name, "input", "SimulatedPlugin")
        self.plugins[name].state = PluginState.ERROR
        self.plugins[name].error_count += 1
        self.plugins[name].last_error = error_msg

    def heal_all(self) -> None:
        for p in self.plugins.values():
            p.state = PluginState.RUNNING
            p.error_count = 0
            p.last_error = ""


# ── MockPipelineOrchestrator ───────────────────────────────────────────────────

@dataclass
class MockStats:
    metrics_collected: int = 0
    metrics_written: int = 0
    metrics_dropped: int = 0
    errors_count: int = 0
    input_errors: int = 0
    processor_errors: int = 0
    aggregator_errors: int = 0
    output_errors: int = 0
    _start_time: float = field(default_factory=time.time)

    @property
    def start_time(self) -> float:
        return self._start_time

    @property
    def uptime_seconds(self) -> float:
        return time.time() - self._start_time

    @property
    def metrics_per_second(self) -> float:
        uptime = self.uptime_seconds
        return self.metrics_collected / uptime if uptime > 0 else 0.0


class MockPipelineOrchestrator:
    """
    Fake PipelineOrchestrator with injectable anomalies.

    Normal operation produces realistic-looking stats that slowly grow.
    Anomaly injection changes the numbers to trigger the agent's detectors.
    """

    def __init__(self, base_throughput: float = 1000.0):
        self.max_queue_size = 10_000
        self._stats = MockStats()
        self._state = "running"

        self._base_throughput = base_throughput
        self._noise_factor = 0.05           # ±5% random noise on throughput
        self._tick_interval = 1.0           # seconds between simulated ticks
        self._last_tick = time.time()

        # Anomaly overrides (None = normal)
        self._throughput_override: Optional[float] = None
        self._error_rate_override: Optional[float] = None
        self._queue_fill_override: Optional[float] = None
        self._dropped_rate_override: Optional[float] = None

        self._tick()                        # initial tick

    # ── Tick simulation ────────────────────────────────────────────────────────

    def _tick(self) -> None:
        """Advance simulated counters by one tick."""
        elapsed = time.time() - self._last_tick
        self._last_tick = time.time()

        # Throughput
        if self._throughput_override is not None:
            tput = self._throughput_override
        else:
            noise = 1.0 + random.uniform(-self._noise_factor, self._noise_factor)
            tput = self._base_throughput * noise

        collected = int(tput * elapsed)
        self._stats.metrics_collected += collected

        # Errors
        if self._error_rate_override is not None:
            errors = int(collected * self._error_rate_override)
        else:
            errors = int(collected * random.uniform(0, 0.002))  # 0-0.2% baseline
        self._stats.errors_count += errors
        self._stats.input_errors += errors

        # Written (collected - errors)
        written = max(0, collected - errors)
        self._stats.metrics_written += written

        # Drops
        if self._dropped_rate_override is not None:
            dropped = int(collected * self._dropped_rate_override)
        else:
            dropped = 0
        self._stats.metrics_dropped += dropped

    def _queue_size(self) -> int:
        if self._queue_fill_override is not None:
            return int(self.max_queue_size * self._queue_fill_override)
        return int(self.max_queue_size * random.uniform(0, 0.10))  # 0-10% baseline

    # ── PipelineOrchestrator interface ─────────────────────────────────────────

    def get_stats(self) -> MockStats:
        self._tick()
        return self._stats

    def get_status(self) -> Dict[str, Any]:
        self._tick()
        s = self._stats
        return {
            "state": self._state,
            "uptime_seconds": s.uptime_seconds,
            "metrics_collected": s.metrics_collected,
            "metrics_written": s.metrics_written,
            "metrics_dropped": s.metrics_dropped,
            "throughput_per_second": s.metrics_per_second,
            "queue_size": self._queue_size(),
            "errors": {
                "total": s.errors_count,
                "input": s.input_errors,
                "processor": s.processor_errors,
                "aggregator": s.aggregator_errors,
                "output": s.output_errors,
            },
            "components": {"inputs": 3, "processors": 1, "aggregators": 1, "outputs": 2},
        }

    # ── Anomaly injection API ──────────────────────────────────────────────────

    def inject_throughput_drop(self, factor: float = 0.3) -> None:
        """Reduce throughput to `factor` of baseline (0.3 = 70% drop)."""
        self._throughput_override = self._base_throughput * factor

    def inject_error_spike(self, rate: float = 0.15) -> None:
        """Set error rate to `rate` (0.15 = 15% of collected metrics error)."""
        self._error_rate_override = rate

    def inject_queue_pressure(self, fill_ratio: float = 0.90) -> None:
        """Fill queue to `fill_ratio` of max_queue_size."""
        self._queue_fill_override = fill_ratio

    def inject_metric_drops(self, rate: float = 0.10) -> None:
        """Drop `rate` fraction of collected metrics."""
        self._dropped_rate_override = rate

    def heal(self) -> None:
        """Remove all injected anomalies and return to normal operation."""
        self._throughput_override = None
        self._error_rate_override = None
        self._queue_fill_override = None
        self._dropped_rate_override = None
