"""Plugins must run in parallel without affecting each other."""
import asyncio
import threading
import time

from base import Metric, OutputPlugin
from core.buffer import MetricBuffer, BackpressurePolicy
from core.output_manager import AsyncOutputManager


def metrics(n, name="m"):
    return [Metric(name, {}, {"a": i, "b": i}) for i in range(n)]


class Recorder(OutputPlugin):
    def __init__(self, delay=0.0):
        self.delay, self.batches = delay, []
        self.active = self.max_active = 0
        self._lock = threading.Lock()

    def write(self, batch):
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        time.sleep(self.delay)
        self.batches.append(batch)
        with self._lock:
            self.active -= 1


class DropsFieldB(Recorder):
    def write(self, batch):
        for m in batch:
            m.fields = {k: v for k, v in m.fields.items() if k != "b"}
        super().write(batch)


def test_hung_output_does_not_delay_healthy_output():
    async def run():
        hung, fast = Recorder(delay=3.0), Recorder()
        mgr = AsyncOutputManager([hung, fast], output_timeout=0.3, retry_attempts=1)
        start = time.monotonic()
        tasks = [asyncio.create_task(mgr.write_metrics(metrics(1))) for _ in range(30)]
        while sum(map(len, fast.batches)) < 30 and time.monotonic() - start < 2.0:
            await asyncio.sleep(0.01)
        elapsed = time.monotonic() - start
        await asyncio.gather(*tasks)
        return sum(map(len, fast.batches)), elapsed

    delivered, elapsed = asyncio.run(run())
    assert delivered == 30 and elapsed < 1.0, (delivered, elapsed)


def test_one_output_is_never_written_concurrently():
    async def run():
        out = Recorder(delay=0.05)
        mgr = AsyncOutputManager([out], output_timeout=5.0)
        await asyncio.gather(*(mgr.write_metrics(metrics(1)) for _ in range(8)))
        await mgr.close()
        return out

    out = asyncio.run(run())
    assert sum(map(len, out.batches)) == 8 and out.max_active == 1


def test_output_cannot_change_what_other_outputs_see():
    async def run():
        mutator, other = DropsFieldB(), Recorder(delay=0.05)
        mgr = AsyncOutputManager([mutator, other])
        await mgr.write_metrics(metrics(5))
        await mgr.close()
        return other

    other = asyncio.run(run())
    assert all("b" in m.fields for m in other.batches[0])


def test_drop_oldest_does_not_duplicate():
    buf = MetricBuffer(max_size=4, num_partitions=1, backpressure_policy=BackpressurePolicy.DROP_OLDEST)
    for m in metrics(10):
        assert buf.put(m)
    queued = [buf.partitions[0].get_nowait().fields["a"] for _ in range(buf.partitions[0].qsize())]
    assert queued == [6, 7, 8, 9]
    assert buf.get_stats().total_dropped == 6


def test_buffer_drains_backlog_without_waiting_for_flush_interval():
    got = []
    buf = MetricBuffer(max_size=4000, batch_size=100, flush_interval=1.0, num_partitions=4)
    for m in metrics(1000):  # one metric name -> one partition
        buf.put(m)
    buf.start(got.extend)
    time.sleep(0.5)
    drained = len(got)
    buf.stop()
    assert drained == 1000, drained


def test_originals_emitted_once_with_several_aggregators():
    from agent import TelegrafPyV2

    class KeepsOriginals:
        def process_metrics(self, batch):
            return [Metric("agg", {}, {"n": len(batch)})] + batch

    agent = TelegrafPyV2.__new__(TelegrafPyV2)
    agent._pipeline_lock = threading.Lock()
    agent.processor_plugins, agent.aggregator_plugins = [], [KeepsOriginals(), KeepsOriginals()]
    agent.internal_metrics = {"total_metrics_processed": 0, "errors": 0}
    agent.event_loop = None  # nothing is sent; only the count is checked
    agent.agentic = None
    agent._process_metrics_batch(metrics(3))
    assert agent.internal_metrics["total_metrics_processed"] == 5  # 3 originals + 2 aggregates


def test_last_of_two_quick_config_writes_wins(tmp_path):
    from types import SimpleNamespace
    from core.config_manager import ConfigFileWatcher

    async def run():
        reads = []

        async def reload(path):
            reads.append(content[0])

        watcher = ConfigFileWatcher(SimpleNamespace(loop=asyncio.get_running_loop(), handle_file_change=reload))
        event = SimpleNamespace(is_directory=False, src_path="c.toml")
        for text in ("half written", "final"):
            content = [text]
            watcher.on_modified(event)
            await asyncio.sleep(0.1)
        await asyncio.sleep(0.8)
        return reads

    assert asyncio.run(run()) == ["final"]


def test_config_file_change_reaches_event_loop_from_watcher_thread(tmp_path):
    from core.config_manager import ConfigManager

    async def run():
        path = tmp_path / "c.toml"
        path.write_text('[global]\nlog_level = "INFO"\n')
        mgr = ConfigManager(str(path))
        assert mgr.load_initial_config()
        seen = asyncio.Event()
        mgr.register_change_handler(lambda event: seen.set())
        mgr.enable_hot_reload()
        try:
            await asyncio.sleep(1.2)  # past the watcher's 1s debounce of the create event
            path.write_text('[global]\nlog_level = "DEBUG"\n')
            await asyncio.wait_for(seen.wait(), timeout=5.0)
        finally:
            mgr.shutdown()

    asyncio.run(run())


def test_agent_keeps_flowing_with_hung_and_failing_plugins(tmp_path, monkeypatch):
    """Whole agent: hung input, crashing input/processor/aggregator, slow output."""
    monkeypatch.setenv("TELEGRAFPY_LOG_FILE", str(tmp_path / "agent.log"))
    from agent import TelegrafPyV2

    release = threading.Event()

    class Input:
        interval = 0.05

        def __init__(self, fn):
            self.gather = fn

    class Bad:
        drop_original = False

        def process(self, batch):
            raise RuntimeError("bad processor")

        def process_metrics(self, batch):
            raise RuntimeError("bad aggregator")

    def crash():
        raise RuntimeError("bad input")

    async def run():
        path = tmp_path / "c.toml"
        path.write_text("[global]\n[buffer]\nflush_interval = 0.05\n")
        agent = TelegrafPyV2(str(path))
        fast, slow = Recorder(), Recorder(delay=0.1)
        original = agent.initialize_components

        def initialize():
            agent.output_plugins = [slow, fast]
            assert original()
            # more hung inputs than the default executor has threads
            agent.input_plugins = [Input(release.wait) for _ in range(40)]
            agent.input_plugins += [Input(crash), Input(lambda: metrics(1))]
            agent.processor_plugins = [Bad()]
            agent.aggregator_plugins = [Bad()]
            return True

        agent.initialize_components = initialize
        task = asyncio.create_task(agent.start())
        while not agent.running:  # start-up takes seconds on a busy machine
            assert not task.done()
            await asyncio.sleep(0.01)
        await asyncio.sleep(1.5)
        delivered = sum(map(len, fast.batches))  # metrics: batches may be merged
        release.set()
        await agent.stop()
        await task
        return delivered, agent.internal_metrics, slow, fast

    delivered, counters, slow, fast = asyncio.run(run())
    assert delivered >= 10, delivered
    # Shutdown lost nothing: both outputs got every batch
    assert sum(map(len, slow.batches)) == sum(map(len, fast.batches)) == counters["total_metrics_received"]


def test_slow_output_catches_up_by_merging_queued_batches():
    async def run():
        out = Recorder(delay=0.2)  # 20 batches one by one would take 4s
        mgr = AsyncOutputManager([out], output_timeout=1.0, retry_attempts=1)
        start = time.monotonic()
        results = await asyncio.gather(*(mgr.write_metrics(metrics(5)) for _ in range(20)))
        elapsed = time.monotonic() - start
        await mgr.close()
        return out, results, elapsed

    out, results, elapsed = asyncio.run(run())
    assert all(all(r.values()) and r for r in results)
    assert sum(map(len, out.batches)) == 100 and out.max_active == 1
    assert elapsed < 1.0, elapsed


def test_merged_write_is_capped(monkeypatch):
    monkeypatch.setattr(AsyncOutputManager, "MAX_MERGED_METRICS", 10, raising=False)

    async def run():
        out = Recorder(delay=0.02)
        mgr = AsyncOutputManager([out])
        await asyncio.gather(*(mgr.write_metrics([Metric("m", {}, {"n": i})] * 4) for i in range(6)))
        await mgr.close()
        return out

    out = asyncio.run(run())
    assert max(map(len, out.batches)) <= 10
    assert [m.fields["n"] for b in out.batches for m in b] == [i for i in range(6) for _ in range(4)]


def test_disabled_output_gets_nothing_until_enabled():
    async def run():
        a, b = Recorder(delay=0.05), Recorder()
        a.name, b.name = "a", "b"
        mgr = AsyncOutputManager([a, b])
        in_flight = asyncio.create_task(mgr.write_metrics(metrics(1)))
        await asyncio.sleep(0.01)
        mgr.disable_output("a")
        await in_flight  # finishing a write must not re-enable the output
        assert await mgr.write_metrics(metrics(1)) == {"b": True}
        mgr.enable_output("a")
        assert await mgr.write_metrics(metrics(1)) == {"a": True, "b": True}
        await mgr.close()
        assert (len(a.batches), len(b.batches)) == (2, 3)

    asyncio.run(run())


def _limited(plugin, **config):
    from agent import TelegrafPyV2
    agent = TelegrafPyV2.__new__(TelegrafPyV2)
    agent._pipeline_lock = threading.Lock()
    agent.config = {}
    agent._apply_common_config(plugin, config, "process")
    agent.processor_plugins, agent.aggregator_plugins, agent.agentic = [plugin], [], None
    agent.internal_metrics = {"total_metrics_processed": 0, "errors": 0}
    agent.event_loop, agent._pending_sends = None, set()
    return agent


class StuckOnce:
    """Hangs on the first batch, then edits it in place; later batches are quick."""

    def __init__(self):
        self.release, self.finished, self.calls = threading.Event(), threading.Event(), 0

    def process(self, batch):
        self.calls += 1
        if self.calls == 1:
            self.release.wait(10)
        for m in batch:
            m.tags["seen"] = "yes"
        self.finished.set()
        return batch

    def flush(self):
        return []


def test_process_timeout_skips_stuck_processor_then_recovers():
    plugin = StuckOnce()
    agent = _limited(plugin, process_timeout=0.2)
    first, second, third = metrics(2), metrics(2), metrics(2)

    start = time.monotonic()
    agent._process_metrics_batch(first)
    assert 0.15 < time.monotonic() - start < 1.0
    start = time.monotonic()
    agent._process_metrics_batch(second)  # still stuck: skipped without waiting or a second call
    assert time.monotonic() - start < 0.1 and plugin.calls == 1
    assert agent.internal_metrics == {"total_metrics_processed": 4, "errors": 2}
    try:
        plugin.flush()  # shutdown must not run flush() next to a stuck process()
        assert False, "flush ran while process() was stuck"
    except RuntimeError:
        pass

    plugin.release.set()
    assert plugin.finished.wait(2)
    time.sleep(0.05)
    assert all("seen" not in m.tags for m in first)  # late edits do not reach released metrics
    assert all(m.tags["seen"] == "yes" for m in plugin.process(third))
    assert plugin.flush() == []


def test_process_timeout_keeps_errors_and_filters():
    class Fails:
        def process(self, batch):
            raise ValueError("boom")

    plugin = Fails()
    _limited(plugin, process_timeout=1)
    try:
        plugin.process(metrics(1))
        assert False
    except ValueError as e:
        assert str(e) == "boom"

    plugin = StuckOnce()
    plugin.calls = 1
    _limited(plugin, process_timeout=1, namepass=["a"])
    out = plugin.process(metrics(1, "a") + metrics(1, "b"))
    assert [(m.name, "seen" in m.tags) for m in out] == [("a", True), ("b", False)]


def test_process_timeout_is_off_by_default_and_validated():
    from core.plugin_manager import PluginManager
    from plugins.processors.add_tag import Add_tagProcessor

    threads = []

    class Where:
        def process(self, batch):
            threads.append(threading.current_thread())
            return batch

    plugin = Where()
    _limited(plugin)
    plugin.process([])
    assert threads == [threading.current_thread()]

    manager = PluginManager(enable_health_checks=False)
    config = {"key": "k", "value": "v"}
    assert "process_timeout" not in manager.bind_config(Add_tagProcessor, {**config, "process_timeout": 2})
    for bad in (0, -1, "5s", True):
        try:
            manager.bind_config(Add_tagProcessor, {**config, "process_timeout": bad})
        except ValueError:
            continue
        assert False, bad
