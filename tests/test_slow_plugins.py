"""A plugin that hangs while it is created, used or closed must not hold up the others"""
import asyncio
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import agent as agent_module
from agent import TelegrafPyV2
from base import InputPlugin, Metric, OutputPlugin, Processor
from core.plugin_manager import PluginManager

gates = {}  # label -> Event: whoever has this label waits for it


def gate(label):
    if label in gates:
        gates[label].wait(30)
    if label == "broken":
        raise ConnectionError("refused")


class Count(InputPlugin):
    def __init__(self, label="a"):
        gate(label)
        self.label, self.n = label, 0

    def gather(self):
        self.n += 1
        return [Metric(self.label, {}, {"n": self.n})]


class Store(OutputPlugin):
    got, closed = {}, []

    def __init__(self, label="a", write="", close=""):
        gate(label)
        self.label, self.on_write, self.on_close = label, write, close

    def write(self, metrics):
        gate(self.on_write)
        Store.got.setdefault(self.label, []).extend((m.name, m.fields["n"]) for m in metrics)

    def close(self):
        gate(self.on_close)
        Store.closed.append(self.label)


class Pass(Processor):
    def __init__(self, label=""):
        self.label = label

    def process(self, metrics):
        gate(self.label)
        return metrics


@pytest.fixture(autouse=True)
def plugins(monkeypatch):
    def discover(registry):
        registry.register_input("count", Count)
        registry.register_output("store", Store)
        registry.register_processor("pass", Pass)
    monkeypatch.setattr("core.plugin_manager.PluginRegistry.discover_plugins", discover)
    monkeypatch.setattr(TelegrafPyV2, "_setup_logging", lambda self: None)
    monkeypatch.setattr(agent_module, "START_LIMIT", 0.3)
    Store.got, Store.closed = {}, []
    gates.clear()
    gates["hang"] = threading.Event()
    yield
    for event in list(gates.values()):
        event.set()


def config(*tables, stop=1.0, extra=""):
    text = f"[global]\ninterval = 0.05\nshutdown_timeout = {stop}\n[buffer]\nflush_interval = 0.05\n{extra}\n"
    return text + "\n".join(tables)


def inp(label, alias):
    return f'[[inputs.count]]\nalias = "{alias}"\nlabel = "{label}"'


def out(label, alias, **more):
    return f'[[outputs.store]]\nalias = "{alias}"\nlabel = "{label}"\n' + "".join(
        f'{k} = "{v}"\n' for k, v in more.items())


async def until(condition, seconds=8):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "did not happen in time"
        await asyncio.sleep(0.02)


def run(tmp_path, text, scenario):
    """Returns how long the agent took to stop"""
    path = tmp_path / "agent.toml"
    path.write_text(text)

    async def main():
        agent = TelegrafPyV2(str(path))
        task = asyncio.create_task(agent.start())
        try:
            await until(lambda: agent.running)
            await scenario(agent, path)
        finally:
            start = time.monotonic()
            await agent.stop()
            await task
        return time.monotonic() - start
    return asyncio.run(main())


def test_agent_starts_without_slow_plugins_and_adds_them_later(tmp_path):
    async def scenario(agent, path):
        await until(lambda: len(Store.got.get("a", [])) >= 3)
        assert set(agent.failing_plugins()) == {"input_count_slow", "output_store_slow"}
        assert await agent._restart_plugin("output_store_slow") is False  # not a second attempt
        gates["hang"].set()
        await until(lambda: any(name == "hang" for name, _ in Store.got.get("hang", [])))
        assert agent.failing_plugins() == []
        assert len(agent.input_plugins) == len(agent.output_plugins) == 2

    run(tmp_path, config(inp("a", "ok"), inp("hang", "slow"), out("a", "ok"), out("hang", "slow")), scenario)
    assert sorted(Store.got["hang"]) == sorted(Store.got["a"])  # also the metrics from before it was ready
    assert ("a", 1) in Store.got["hang"]


def test_changes_while_a_plugin_hangs(tmp_path):
    async def scenario(agent, path):
        gates["hang2"] = threading.Event()
        base = inp("a", "ok"), out("a", "ok")
        path.write_text(config(*base, out("hang", "x"), out("hang2", "gone")))
        await until(lambda: set(agent._late) == {"output_store_x", "output_store_gone"})
        n = len(Store.got["a"])
        await until(lambda: len(Store.got["a"]) > n + 2)  # the others go on

        path.write_text(config(*base, out("new", "x")))  # one gets other settings, the other is removed
        await until(lambda: "output_store_gone" not in agent._loaded)
        assert agent._loaded["output_store_x"].config["label"] == "new"
        assert "new" not in Store.got
        for event in list(gates.values()):
            event.set()
        await until(lambda: Store.got.get("new") and not agent._late)
        assert "hang" not in Store.got and "hang2" not in Store.got
        await until(lambda: {"hang", "hang2"} <= set(Store.closed))
        assert set(agent.plugin_manager.get_all_plugins()) == {"input_count_ok", "output_store_ok", "output_store_x"}

    run(tmp_path, config(inp("a", "ok"), out("a", "ok")), scenario)


def test_late_failure_goes_back_to_the_old_settings(tmp_path, monkeypatch):
    start = Store.__init__

    def slow_failure(self, label="a", **kw):
        start(self, label, **kw)
        if label == "hang":
            raise ConnectionError("timed out")
    monkeypatch.setattr(Store, "__init__", slow_failure)

    async def scenario(agent, path):
        await until(lambda: Store.got.get("old"))
        path.write_text(config(inp("a", "ok"), out("hang", "x")))
        await until(lambda: "output_store_x" in agent._late)
        seen = len(Store.got["old"])
        gates["hang"].set()
        await until(lambda: len(Store.got["old"]) > seen)
        assert agent.failing_plugins() == []

    run(tmp_path, config(inp("a", "ok"), out("old", "x")), scenario)
    numbers = [n for _, n in Store.got["old"]]
    assert numbers == list(range(1, len(numbers) + 1))  # none lost in between


def test_hanging_outputs_do_not_delay_the_stop(tmp_path):
    folder = (tmp_path / "undelivered").as_posix()

    async def scenario(agent, path):
        await until(lambda: len(Store.got.get("a", [])) >= 3)

    seconds = run(tmp_path, config(
        inp("a", "ok"), out("a", "ok"), out("w", "write", write="hang"), out("c", "close", close="hang"),
        out("hang", "late"), extra=f'[output_manager]\nundelivered_path = "{folder}"'), scenario)
    assert seconds < 4, seconds
    total = len(Store.got["a"])
    assert len(Store.got["c"]) == total
    for name in ("output_store_write", "output_store_late"):  # saved for the next start, each one once
        lines = (tmp_path / "undelivered" / f"{name}.jsonl").read_text().splitlines()
        assert sorted(json.loads(line)[2]["n"] for line in lines) == list(range(1, total + 1))


def test_hanging_processor_does_not_delay_the_stop(tmp_path):
    async def scenario(agent, path):
        await asyncio.sleep(0.3)

    seconds = run(tmp_path, config(inp("a", "ok"), out("a", "ok"), '[processors.pass]\nlabel = "hang"'), scenario)
    assert seconds < 4, seconds


def test_program_ends_although_a_write_hangs(tmp_path):
    (tmp_path / "c.toml").write_text(
        "[global]\ninterval = 0.1\nshutdown_timeout = 0.5\n[inputs.ram]\n[outputs.stuck]\n")
    program = '''
import signal, sys, threading, time
import agent
from base import OutputPlugin
class Stuck(OutputPlugin):
    def write(self, metrics):
        threading.Timer(0.2, signal.raise_signal, [signal.SIGINT]).start()
        time.sleep(60)
start = agent.PluginManager.start
def patched(manager):
    start(manager)
    manager.registry.register_output("stuck", Stuck)
agent.PluginManager.start = patched
sys.argv = ["agent.py", "--config", sys.argv[1]]
agent.cli()
'''
    result = subprocess.run([sys.executable, "-c", program, str(tmp_path / "c.toml")], timeout=40,
                            cwd=Path(__file__).resolve().parent.parent, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-2000:]
    assert "TelegrafPy V2 stopped" in result.stderr + result.stdout
