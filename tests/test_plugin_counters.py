"""Each plugin's own metrics_processed and error_count."""

import asyncio
from types import SimpleNamespace

from agent import TelegrafPyV2
from base import Metric
from core.output_manager import AsyncOutputManager


class Plugin:
    """As the agent builds them: only outputs get a name attribute."""

    def __init__(self, **attributes):
        self.__dict__.update(attributes)


def test_every_plugin_type_is_counted(tmp_path):
    agent = TelegrafPyV2(str(tmp_path / "unused.toml"))

    def batch():
        return [Metric("m", {}, {"v": i}) for i in range(3)]

    def fail(*_):
        raise RuntimeError("boom")

    def once(func):
        def gather():
            agent.running = False
            return func()
        return gather

    plugins = {
        "in_ok": Plugin(gather=once(batch), interval=0),
        "in_bad": Plugin(gather=once(fail), interval=0),
        "proc_bad": Plugin(process=fail),
        "proc_ok": Plugin(process=lambda m: m[:2]),
        "agg_ok": Plugin(process_metrics=lambda m: m),
        "out_ok": Plugin(name="out_ok", write=lambda m: None),
        "out_bad": Plugin(name="out_bad", write=fail),
    }
    infos = {name: SimpleNamespace(instance=p, metrics_processed=0, error_count=0, last_error="")
             for name, p in plugins.items()}
    agent.plugin_manager = SimpleNamespace(get_all_plugins=lambda: infos)
    agent.processor_plugins = [plugins["proc_bad"], plugins["proc_ok"]]
    agent.aggregator_plugins = [plugins["agg_ok"]]
    agent._process_metrics_batch(batch())

    async def run():
        agent.metric_buffer = SimpleNamespace(backpressure_policy=None, put=lambda m: True)
        agent._input_executor = None
        for name in ("in_ok", "in_bad"):
            agent.running = True
            await agent._run_sync_input_plugin(plugins[name])
        agent.output_manager = AsyncOutputManager([plugins["out_ok"], plugins["out_bad"]], retry_attempts=1)
        await agent._send_metrics_to_outputs(batch())
        await agent.output_manager.close()
    asyncio.run(run())

    assert {n: (i.metrics_processed, i.error_count) for n, i in infos.items()} == {
        "in_ok": (3, 0), "in_bad": (0, 1), "proc_ok": (3, 0), "proc_bad": (0, 1),
        "agg_ok": (2, 0), "out_ok": (3, 0), "out_bad": (0, 1)}
    assert "boom" in infos["proc_bad"].last_error
    assert infos["out_bad"].last_error
