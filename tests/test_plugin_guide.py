"""The plugin guide keeps its promises: its samples run, and a plugin's own health check counts"""
import asyncio
import re
import threading
from pathlib import Path

from agent import TelegrafPyV2
from base import InputPlugin, Metric
from core.plugin_manager import HealthChecker, PluginManager
from extensions.agentic.observation.observer import SystemObserver
from extensions.agentic.observation.v2_adapter import V2PipelineAdapter, V2PluginManagerAdapter

ROOT = Path(__file__).resolve().parent.parent


def test_samples_of_the_guide_run():
    guide = (ROOT / "docs/PLUGIN_DEVELOPMENT.md").read_text(encoding="utf-8")
    samples = {}
    for path, code in re.findall(r"```python\n# (plugins/\S+)\n(.*?)```", guide, re.S):
        samples[path] = {"__name__": "sample"}
        exec(code, samples[path])
    assert len(samples) == 5

    metrics = samples["plugins/inputs/my_service_input.py"]["MyServiceInput"]().gather()
    metrics = samples["plugins/processors/add_region_processor.py"]["AddRegionProcessor"]("eu").process(metrics)
    total = samples["plugins/aggregators/sum_aggregator.py"]["SumAggregator"](period=60)
    assert total.process_metrics(metrics) == total.process_metrics(metrics) == []  # still collecting
    result, = total.flush()
    assert (result.name, result.fields) == ("my_service_sum", {"latency_ms": 24.8})
    assert result.tags["region"] == "eu"


class SickInput(InputPlugin):
    healthy = False

    def gather(self):
        return [Metric("sick", {}, {"n": 1})]

    def is_healthy(self):
        return self.healthy


def test_failed_health_checks_count(tmp_path, monkeypatch):
    discover = PluginManager.start

    def start(manager):
        discover(manager)
        manager.registry.register_input("sick", SickInput)
    monkeypatch.setattr(PluginManager, "start", start)
    config = tmp_path / "c.toml"
    config.write_text(f'''[global]
interval = 60
[inputs.sick]
[outputs.file]
path = "{tmp_path.as_posix()}/out"
[plugin_manager]
health_check_interval = 3600
''')

    async def main():
        agent = TelegrafPyV2(str(config))
        assert agent.load_config() and agent.initialize_components()
        try:
            checker, plugin = agent.plugin_manager.health_checker, agent.input_plugins[0]
            observer = SystemObserver(V2PipelineAdapter(agent), V2PluginManagerAdapter(agent))

            def down():
                return [i.plugin for i in observer.detect_anomalies(observer.snapshot())
                        if i.anomaly_type.name == "PLUGIN_DOWN"]
            checker.unregister_plugin("input_sick")  # start at 0, whatever the thread did so far
            checker.register_plugin("input_sick", plugin.is_healthy)
            checker.check_all()
            checker.check_all()
            assert agent.failing_plugins() == down() == []
            checker.check_all()
            assert agent.failing_plugins() == down() == ["input_sick"]

            # Reads still work, but that must not reset the number of restarts
            agent._restarts["input_sick"] = 1
            agent._record_plugin(plugin, 1)
            assert agent._restarts == {"input_sick": 1}
            agent.pause_plugin("input_sick")
            assert down() == []  # paused on purpose
            agent.resume_plugin("input_sick")

            plugin.healthy = True
            checker.check_all()
            agent._record_plugin(plugin, 1)
            assert agent.failing_plugins() == down() == [] and agent._restarts == {}
        finally:
            await agent.stop()
    asyncio.run(main())


def test_the_same_network_input_everywhere(monkeypatch):
    glob = Path.glob
    for backwards in (False, True):
        monkeypatch.setattr(Path, "glob", lambda path, pattern: iter(sorted(glob(path, pattern), reverse=backwards)))
        manager = PluginManager(enable_health_checks=False)
        manager.registry.discover_plugins()
        assert manager.registry.get_input_class("network").__name__ == "NetworkInputPlugin"


def test_a_hanging_health_check_does_not_stop_the_others():
    checker, release, calls = HealthChecker(), threading.Event(), []
    checker.timeout = 0.3
    checker.register_plugin("hangs", lambda: calls.append(1) or release.wait(20))
    checker.register_plugin("ok", lambda: True)
    checker.register_plugin("bad", lambda: False)
    rounds = threading.Thread(target=lambda: [checker.check_all() for _ in range(3)], daemon=True)
    try:
        rounds.start()
        rounds.join(10)
        assert checker.failures == {"hangs": 3, "ok": 0, "bad": 3}
        assert calls == [1]  # not started again while it hangs

        old = checker._checks["hangs"]
        checker.register_plugin("hangs", lambda: True)  # restarted: the old check no longer counts
        checker.check_all()
        assert checker.passed("hangs")
    finally:
        release.set()
    old.join(5)
    assert checker.passed("hangs")
