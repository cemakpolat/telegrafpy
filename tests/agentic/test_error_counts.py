"""Errors are counted for the part of the pipeline where they happened"""
import asyncio

from agent import TelegrafPyV2
from base import Metric
from extensions.agentic.observation.v2_adapter import V2PipelineAdapter


def test_errors_of_each_kind(tmp_path):
    """A real agent, whose output fails twice and whose processor fails once"""
    config = tmp_path / "c.toml"
    config.write_text(f'''
[global]
[output_manager]
retry_attempts = 1
[inputs.ram]
[processors.add_tag]
key = "a"
value = "b"
[outputs.file]
path = '{tmp_path / "m.jsonl"}'
''')

    async def run():
        agent = TelegrafPyV2(str(config))
        assert agent.load_config() and agent.initialize_components()
        output, processor = agent.output_plugins[0], agent.processor_plugins[0]

        def fail(*_):
            raise OSError("boom")
        output.write = fail
        await agent._send_metrics_to_outputs([Metric("m", {}, {"v": 1})])
        await agent._send_metrics_to_outputs([Metric("m", {}, {"v": 1})])
        agent._record_plugin(processor, error="boom")
        adapter = V2PipelineAdapter(agent)
        result = adapter.get_status()["errors"], adapter.get_stats()
        await agent.stop()
        return result

    errors, stats = asyncio.run(run())
    assert errors == {"total": 3, "input": 0, "processor": 1, "aggregator": 0, "output": 2}
    assert (stats.errors_count, stats.input_errors, stats.processor_errors, stats.output_errors) == (3, 0, 1, 2)
