"""An output whose writes take long is reported, until it is fast again, idle or disabled"""
import asyncio
import time
from types import SimpleNamespace

from base import Metric
from core.output_manager import AsyncOutputManager
from extensions.agentic.observation.models import AnomalyType, PipelineSnapshot
from extensions.agentic.observation.observer import SystemObserver
from extensions.agentic.observation.v2_adapter import V2PipelineAdapter
from extensions.agentic.tools.output_tools import build_output_tools


class Output:
    def __init__(self, name, delay):
        self.name, self.delay = name, delay

    def write(self, metrics):
        time.sleep(self.delay)


def slow(manager):
    adapter = V2PipelineAdapter(SimpleNamespace(output_manager=manager))
    snap = PipelineSnapshot(0, "running", 0, 0, 0, 0, 0.0, 0, {}, {}, {}, {}, adapter.output_write_seconds(300))
    return {i.plugin: i.severity_score for i in SystemObserver(adapter, None)._check_slow_outputs(snap)
            if i.anomaly_type is AnomalyType.SLOW_OUTPUT}


def written(*outputs, **settings):
    async def write():
        manager = AsyncOutputManager(list(outputs), retry_attempts=1, **settings)
        await manager.write_metrics([Metric("m", {}, {"v": 1})])
        return manager
    return asyncio.run(write())


def test_slow_and_hung_outputs_are_found():
    manager = written(Output("fast", 0), Output("slow", 0.3), Output("hung", 1.2), output_timeout=1.0)
    found = slow(manager)
    assert set(found) == {"slow", "hung"}
    assert 0.6 <= found["slow"] < 0.9 and found["hung"] > 0.95  # the Windows clock is coarse

    details = build_output_tools(manager)[0].handler()["output_details"]
    assert details["slow"]["avg_write_time_ms"] >= 300 and details["slow"]["success_count"] == 1
    assert details["hung"]["failure_count"] == 1 and "timed out" in details["hung"]["last_error"]


def test_only_active_enabled_outputs_count():
    manager = written(Output("o", 0))
    stats = manager.output_stats["o"]
    stats.avg_write_time = 5.9
    assert not slow(manager)                    # below a fifth of 30 s
    stats.avg_write_time = 6.1
    assert set(slow(manager)) == {"o"}
    stats.last_success_time -= 301              # nothing written for minutes: an old average
    assert not slow(manager)
    stats.last_success_time += 301
    manager.disable_output("o")
    assert not slow(manager)
