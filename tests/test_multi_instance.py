"""Several instances of one plugin: [[section.plugin]] tables."""
import asyncio
import json
import os
import subprocess
import sys
from types import SimpleNamespace

from agent import TelegrafPyV2
from base import Metric
from plugins.aggregators.basicstats import BasicStatsAggregator

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def make_agent(tmp_path, monkeypatch, config=None):
    monkeypatch.setenv("TELEGRAFPY_LOG_FILE", str(tmp_path / "agent.log"))
    agent = TelegrafPyV2("unused.toml")
    agent.config = config or {}
    return agent


def validate(tmp_path, text):
    cfg = tmp_path / "c.toml"
    cfg.write_text(text)
    env = {**os.environ, "TELEGRAFPY_LOG_FILE": str(tmp_path / "agent.log"), "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, os.path.join(ROOT, "agent.py"), "-c", str(cfg), "--validate-config"],
                          capture_output=True, text=True, encoding="utf-8", env=env, timeout=90)


def test_instance_names_are_unique_and_alias_is_not_passed_on(tmp_path, monkeypatch):
    agent = make_agent(tmp_path, monkeypatch, {"outputs": {
        "console": {"format": "json"},
        "file": [{"path": "a"}, {"path": "b", "alias": "errors"}, {"path": "c"}, {"path": "d", "alias": "errors"}],
    }})
    specs = agent._plugin_specs("outputs")
    assert [name for _, name, _, _ in specs] == [
        "output_console", "output_file", "output_file_errors", "output_file_2", "output_file_errors_2"]
    assert [table["path"] for _, _, kind, table in specs if kind == "file"] == ["a", "b", "c", "d"]
    assert all("alias" not in table for *_, table in specs)


def test_validate_names_the_broken_instance(tmp_path):
    ok = validate(tmp_path, '[global]\n[[outputs.file]]\npath = "a"\n[[outputs.file]]\nalias = "b"\npath = "b"\n')
    assert ok.returncode == 0, ok.stdout
    assert "Outputs:     2" in ok.stdout
    bad = validate(tmp_path, '[global]\n[[processors.regex]]\n[[inputs.nope]]\n[[inputs.nope]]\n')
    assert bad.returncode == 1
    assert "[inputs.nope #2] unknown plugin type" in bad.stdout


def run_batch(agent, metrics):
    sent = []

    async def capture(batch):
        sent.extend(batch)

    async def main():
        agent.event_loop = asyncio.get_running_loop()
        agent._send_metrics_to_outputs = capture
        await asyncio.to_thread(agent._process_metrics_batch, metrics)
        await asyncio.sleep(0.05)

    asyncio.run(main())
    return [m.name for m in sent]


def test_drop_original_holds_with_two_filtered_aggregators(tmp_path, monkeypatch):
    agent = make_agent(tmp_path, monkeypatch)
    for name, drop in (("cpu", True), ("ram", False)):
        aggregator = BasicStatsAggregator(period=60, drop_original=drop)
        agent._apply_common_config(aggregator, {"namepass": [name]}, "process_metrics")
        agent.aggregator_plugins.append(aggregator)
    batch = [Metric(n, {}, {"v": 1.0}) for n in ("cpu", "ram", "disk")]
    # cpu dropped by its aggregator; ram kept by its own; disk matches neither. Each once.
    assert sorted(run_batch(agent, batch)) == ["disk", "ram"]


def test_failing_aggregator_does_not_lose_metrics(tmp_path, monkeypatch):
    agent = make_agent(tmp_path, monkeypatch)

    def boom(_):
        raise RuntimeError("bad")

    agent.aggregator_plugins = [SimpleNamespace(process_metrics=boom, drop_original=True)]
    assert run_batch(agent, [Metric("cpu", {}, {"v": 1.0})]) == ["cpu"]


def test_two_file_outputs_receive_their_own_metrics(tmp_path, monkeypatch):
    cpu_file, all_file = tmp_path / "cpu.jsonl", tmp_path / "all.jsonl"
    cfg = tmp_path / "c.toml"
    cfg.write_text(f"""
[global]
[buffer]
flush_interval = 0.2
[inputs.cpu]
interval = 1
[inputs.ram]
interval = 1
[[outputs.file]]
alias = "cpu"
path = '{cpu_file}'
namepass = ["cpu"]
[[outputs.file]]
path = '{all_file}'
""")
    monkeypatch.setenv("TELEGRAFPY_LOG_FILE", str(tmp_path / "agent.log"))

    async def main():
        agent = TelegrafPyV2(str(cfg))
        task = asyncio.create_task(agent.start())
        await asyncio.sleep(3)
        stats = set(agent.output_manager.output_stats)
        agent.shutdown_event.set()
        await task
        await agent.stop()
        return stats

    assert asyncio.run(main()) == {"output_file_cpu", "output_file"}
    names = lambda path: {json.loads(line)["name"] for line in path.read_text().splitlines()}
    assert names(cpu_file) == {"cpu"}
    assert names(all_file) == {"cpu", "ram"}
