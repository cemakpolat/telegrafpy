"""Changing plugins while the agent runs: config edits, pause, restart, auto-restart."""
import asyncio
import itertools
import logging
import os
import threading
import time

import pytest

import core.plugin_manager
from agent import TelegrafPyV2
from base import AggregatorPlugin, InputPlugin, Metric, OutputPlugin, Processor


class Ticks(InputPlugin):
    """Emits 0, 1, 2, ... across all instances"""
    numbers = itertools.count()

    def __init__(self, name="tick"):
        self.metric, self.closed = name, False

    def gather(self):
        assert not self.closed, "gather() on a closed plugin"
        return [Metric(self.metric, {}, {"n": next(Ticks.numbers)})]

    def close(self):
        self.closed = True


class AsyncTicks(Ticks):
    async def gather(self):
        return Ticks.gather(self)


class Tag(Processor):
    def __init__(self, value):
        self.value = value

    def process(self, batch):
        for m in batch:
            m.tags["v"] = self.value
        return batch


class Hold(AggregatorPlugin):
    """Keeps a copy count until flushed"""

    def __init__(self, label="a"):
        self.label, self.seen = label, 0

    def aggregate(self, metrics, window):
        return []

    def process_metrics(self, batch):
        self.seen += len(batch)
        return batch

    def flush(self):
        return [Metric("held", {}, {"n": self.seen})]


class Store(OutputPlugin):
    written, open_count, max_open, broken = [], 0, 0, False

    def __init__(self, label="a", delay=0.0):
        if label == "cannot-start" or Store.broken:
            raise ConnectionError("refused")
        self.label, self.delay, self.closed = label, delay, False
        Store.open_count += 1
        Store.max_open = max(Store.max_open, Store.open_count)

    def write(self, batch):
        if self.label == "failing":
            raise ConnectionError("lost")
        time.sleep(self.delay)
        assert not self.closed, "write() on a closed plugin"
        Store.written += [(self.label, m) for m in batch]

    def close(self):
        self.closed = True
        Store.open_count -= 1


@pytest.fixture(autouse=True)
def fakes(monkeypatch, tmp_path):
    def discover(registry, *_):
        registry.register_input("ticks", Ticks)
        registry.register_input("asyncticks", AsyncTicks)
        registry.register_processor("tag", Tag)
        registry.register_aggregator("hold", Hold)
        registry.register_output("store", Store)

    monkeypatch.setattr(core.plugin_manager.PluginRegistry, "discover_plugins", discover)
    monkeypatch.setenv("TELEGRAFPY_LOG_FILE", str(tmp_path / "agent.log"))
    Ticks.numbers = itertools.count()
    Store.written, Store.open_count, Store.max_open, Store.broken = [], 0, 0, False


BASE = """
[global]
[buffer]
flush_interval = 0.02
[inputs.ticks]
interval = 0.01
"""
FULL = BASE + """
[processors.tag]
value = "one"
[aggregators.hold]
[outputs.store]
"""


def run_agent(tmp_path, config, scenario):
    """Start the agent, await scenario(agent, edit), stop the agent"""
    async def main():
        path = tmp_path / "agent.toml"
        path.write_text(config)
        agent = TelegrafPyV2(str(path))

        async def edit(text):
            path.write_text(text)
            await agent.config_manager.reload_config()

        task = asyncio.create_task(agent.start())
        try:
            while not agent.running:
                assert not task.done()
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.2)
            await asyncio.wait_for(scenario(agent, edit), 20)
        finally:
            await agent.stop()
            await task
    asyncio.run(main())


async def settles(condition):
    """Until it holds for what is written in a moment: a slow machine may still work on older metrics"""
    for _ in range(20):
        Store.written.clear()
        await asyncio.sleep(0.2)
        if condition():
            return
    raise AssertionError({(label, m.name, m.tags.get("v")) for label, m in Store.written})


def ticks():
    return [m.fields["n"] for _, m in Store.written if m.name == "tick"]


def test_changed_plugins_are_swapped_without_losing_or_skipping_metrics(tmp_path):
    async def scenario(agent, edit):
        ticks_input = agent.input_plugins[0]
        for value in ("two", "three"):
            await edit(FULL.replace('"one"', f'"{value}"').replace(
                "[aggregators.hold]", f'[aggregators.hold]\nlabel = "{value}"').replace(
                "[outputs.store]", f'[outputs.store]\nlabel = "{value}"\ndelay = 0.05'))
            await asyncio.sleep(0.3)
        assert agent.input_plugins == [ticks_input]  # unchanged: not touched
        assert [p.value for p in agent.processor_plugins] == ["three"]

    run_agent(tmp_path, FULL, scenario)
    numbers = ticks()
    assert sorted(numbers) == list(range(len(numbers))) and len(numbers) > 20
    assert {m.tags.get("v") for _, m in Store.written if m.name == "tick"} == {"one", "two", "three"}
    assert {label for label, _ in Store.written} == {"a", "two", "three"}
    held = [m.fields["n"] for _, m in Store.written if m.name == "held"]
    assert len(held) == 3 and sum(held) == len(numbers)  # each old window was flushed once
    assert Store.max_open == 1 and Store.open_count == 0  # old one closed before the new one opened


def test_plugins_can_be_added_and_removed(tmp_path):
    async def scenario(agent, edit):
        first, first_out = agent.input_plugins[0], agent.output_plugins[0]
        await edit(FULL + '[[inputs.asyncticks]]\ninterval = 0.01\nname = "extra"\n')
        await settles(lambda: any(m.name == "extra" for _, m in Store.written))

        # drop the first input, the processor and the output; add a differently named output
        await edit("[global]\n[buffer]\nflush_interval = 0.02\n[[inputs.asyncticks]]\ninterval = 0.01\n"
                   'name = "extra"\n[[outputs.store]]\nalias = "b"\nlabel = "b"\n')
        assert first.closed and first_out.closed
        assert (len(agent.input_plugins), agent.processor_plugins, agent.aggregator_plugins) == (1, [], [])
        assert list(agent.output_manager.output_stats) == ["output_store_b"]
        assert set(agent.plugin_manager.get_all_plugins()) == {"input_asyncticks", "output_store_b"}
        await settles(lambda: {(label, m.name) for label, m in Store.written} == {("b", "extra")})

    run_agent(tmp_path, FULL, scenario)


def test_invalid_config_is_rejected_as_a_whole(tmp_path):
    async def scenario(agent, edit):
        before = (agent.input_plugins[:], agent.processor_plugins[:], agent.output_plugins[:])
        for bad in ("[inputs.nosuch]\n", "[processors.tag]\n"):  # unknown type; missing required value
            await edit(BASE + '[outputs.store]\nlabel = "new"\n' + bad)
            assert (agent.input_plugins, agent.processor_plugins, agent.output_plugins) == before
        await edit(FULL + "# back to a good one\n")
        assert (agent.input_plugins, agent.processor_plugins, agent.output_plugins) == before
        await edit(FULL.replace('"one"', '"two"'))
        assert agent.processor_plugins[0].value == "two"

    run_agent(tmp_path, FULL, scenario)


def test_plugin_that_does_not_start_goes_back_to_its_old_settings(tmp_path):
    async def scenario(agent, edit):
        await edit(FULL.replace("[outputs.store]", '[outputs.store]\nlabel = "cannot-start"'))
        assert [o.label for o in agent.output_plugins] == ["a"]
        await asyncio.sleep(0.1)

    run_agent(tmp_path, FULL, scenario)
    assert sorted(ticks()) == list(range(len(ticks())))


@pytest.mark.parametrize("start", [FULL, FULL.replace("[outputs.store]", "")])  # changed output, new output
def test_log_does_not_call_a_failed_plugin_started(tmp_path, caplog, start):
    async def scenario(agent, edit):
        logging.getLogger().addHandler(caplog.handler)  # the agent replaces the handlers at startup
        await edit(FULL.replace('"one"', '"two"').replace("[outputs.store]", '[outputs.store]\nlabel = "cannot-start"'))
        assert "Plugins (re)started: ['processor_tag'], removed: none" in caplog.text
        assert "did not start with their new settings: ['output_store']" in caplog.text

    run_agent(tmp_path, start, scenario)


def test_settings_that_change_without_restarting_plugins(tmp_path):
    async def scenario(agent, edit):
        plugins = [*agent.input_plugins, *agent.output_plugins]
        await edit(FULL.replace("flush_interval = 0.02", 'flush_interval = 0.03\nbackpressure_policy = "block"')
                   + "[output_manager]\nretry_delay = 0.5\ntimeout = 7\nretry_attempts = 2\n")
        manager = agent.output_manager
        assert (manager.retry_delay, manager.output_timeout, manager.retry_attempts) == (0.5, 7, 2)
        assert agent.metric_buffer.flush_interval == 0.03
        assert agent.metric_buffer.backpressure_policy.value == "block"
        assert [*agent.input_plugins, *agent.output_plugins] == plugins

    run_agent(tmp_path, FULL + "[output_manager]\nretry_delay = 0.25\n", scenario)


def test_pause_and_resume_every_kind(tmp_path):
    async def scenario(agent, edit):
        assert agent.pause_plugin("processor_tag") and not agent.pause_plugin("processor_tag")
        await settles(lambda: Store.written and all("v" not in m.tags for _, m in Store.written))
        assert agent.resume_plugin("processor_tag")

        for name in ("input_ticks", "output_store"):
            assert agent.pause_plugin(name)
            await settles(lambda: not Store.written)
            assert agent.resume_plugin(name)
            await settles(lambda: Store.written and all(m.tags["v"] == "one" for _, m in Store.written))
        assert not agent.pause_plugin("nosuch") and not agent.resume_plugin("input_ticks")

    run_agent(tmp_path, FULL, scenario)


def test_restart_builds_a_fresh_instance_and_keeps_runtime_settings(tmp_path):
    async def scenario(agent, edit):
        old = {name: info.instance for name, info in agent.plugin_manager.get_all_plugins().items()}
        agent.plugin_manager.get_plugin_info("processor_tag").config["value"] = "changed"
        for name in old:  # from another thread, as the agentic tools do
            assert await asyncio.to_thread(agent.restart_plugin, name), name
        new = {name: info.instance for name, info in agent.plugin_manager.get_all_plugins().items()}
        assert new.keys() == old.keys() and all(new[n] is not old[n] for n in old)
        assert old["input_ticks"].closed and old["output_store"].closed
        assert not await asyncio.to_thread(agent.restart_plugin, "nosuch")
        with pytest.raises(RuntimeError):  # would deadlock
            agent.restart_plugin("input_ticks")
        await settles(lambda: Store.written and all(m.tags["v"] == "changed" for _, m in Store.written))

    run_agent(tmp_path, FULL, scenario)
    numbers = ticks()
    assert numbers and sorted(numbers) == list(range(min(numbers), min(numbers) + len(numbers)))


SUPERVISED = ("[plugin_manager]\nauto_restart_failed = {}\nhealth_check_interval = 0.1\n"
              "max_restart_attempts = 2\n")


def test_auto_restart_brings_back_an_output_that_was_down_at_startup(tmp_path):
    async def scenario(agent, edit):
        assert agent.output_plugins == []
        Store.broken = False
        await asyncio.sleep(0.4)
        assert len(agent.output_plugins) == 1 and Store.written

    Store.broken = True
    config = SUPERVISED.format("true").replace("attempts = 2", "attempts = 50")
    run_agent(tmp_path, FULL + config, scenario)


@pytest.mark.parametrize("enabled, restarts", [("true", 2), ("false", 0)])
def test_auto_restart_of_failing_plugin_is_limited(tmp_path, enabled, restarts, monkeypatch):
    created = []
    init = Store.__init__
    monkeypatch.setattr(Store, "__init__", lambda self, **kw: (created.append(1), init(self, **kw))[1])

    async def scenario(agent, edit):
        await asyncio.sleep(1.0)
        assert len(created) == 1 + restarts

    run_agent(tmp_path, FULL.replace("[outputs.store]", '[outputs.store]\nlabel = "failing"')
              + "[output_manager]\nretry_attempts = 1\ncircuit_breaker = false\n"
              + SUPERVISED.format(enabled), scenario)


def test_event_loop_stays_free_during_a_slow_reload(tmp_path):
    async def scenario(agent, edit):
        close = Store.close
        Store.close = lambda self: (time.sleep(2), close(self))[1]
        try:
            reload = asyncio.create_task(edit(FULL.replace("[outputs.store]", '[outputs.store]\nlabel = "b"')))
            longest, last = 0.0, time.monotonic()
            while not reload.done():
                await asyncio.sleep(0.01)
                agent.config_manager.get_config()
                agent.get_status()
                longest, last = max(longest, time.monotonic() - last), time.monotonic()
            await reload
        finally:
            Store.close = close
        assert longest < 1  # blocked, it would be at least 2; slow computers need some room

    run_agent(tmp_path, FULL, scenario)


def test_reload_waits_for_the_running_batch(tmp_path):
    release, entered = threading.Event(), threading.Event()

    async def scenario(agent, edit):
        old = agent.processor_plugins[0]
        process = old.process
        old.process = lambda batch: (entered.set(), release.wait(5), process(batch))[2]
        assert await asyncio.to_thread(entered.wait, 2)
        reload = asyncio.create_task(edit(FULL.replace('"one"', '"two"')))
        await asyncio.sleep(0.2)
        assert agent.processor_plugins == [old]
        release.set()
        await reload
        assert agent.processor_plugins[0].value == "two"

    run_agent(tmp_path, FULL, scenario)
    assert sorted(ticks()) == list(range(len(ticks())))


@pytest.mark.parametrize("how", ["rename", pytest.param("configmap", marks=pytest.mark.skipif(
    os.name == "nt", reason="links as in Kubernetes, which Windows cannot open"))])
def test_config_replaced_by_rename_is_noticed(tmp_path, how):
    async def scenario(agent, edit):
        changed = FULL.replace('"one"', '"two"')
        if how == "rename":  # as many editors save
            (tmp_path / "agent.toml~").write_text(changed)
            (tmp_path / "agent.toml~").replace(tmp_path / "agent.toml")
        else:  # Kubernetes: agent.toml -> ..data/agent.toml, ..data -> a versioned directory
            (tmp_path / "v2").mkdir()
            (tmp_path / "v2" / "agent.toml").write_text(changed)
            (tmp_path / "..data_tmp").symlink_to("v2")
            (tmp_path / "..data_tmp").replace(tmp_path / "..data")
        for _ in range(60):
            await asyncio.sleep(0.05)
            if agent.processor_plugins[0].value == "two":
                return
        assert False, "change not noticed"

    if how == "configmap":
        (tmp_path / "v1").mkdir()
        (tmp_path / "v1" / "agent.toml").write_text(FULL)
        (tmp_path / "..data").symlink_to("v1")
        (tmp_path / "agent.toml").symlink_to("..data/agent.toml")
    run_agent(tmp_path, FULL, scenario)


def test_inputs_release_their_connection_on_close():
    import socket
    from plugins.inputs.syslog_input import SyslogInputPlugin
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    plugin = SyslogInputPlugin(host="127.0.0.1", port=port)
    sock = plugin.sock
    plugin.close()
    assert sock.fileno() == -1 and plugin.gather() == []
    plugin.close()  # harmless twice

    from unittest.mock import MagicMock
    from plugins.inputs import amqp_input, kafka_input, redis_input
    for cls, attribute in ((kafka_input.KafkaInputPlugin, "consumer"), (redis_input.RedisInputPlugin, "client"),
                           (amqp_input.AMQPInputPlugin, "connection")):
        plugin, connection = cls.__new__(cls), MagicMock()
        setattr(plugin, attribute, connection)
        plugin.close()
        connection.close.assert_called_once()
        plugin.close()
