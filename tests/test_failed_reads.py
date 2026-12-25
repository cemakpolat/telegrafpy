"""An input that cannot read its source says so, and the agent acts on it."""
import asyncio
import socket
import subprocess
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from agent import TelegrafPyV2
from base import InputPlugin, Metric, ReadError, read_result
from core.plugin_manager import PluginManager


def closed_port(kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(0.02)
    assert condition()


# ------------------------------------------------------------------ the agent

ONE = [Metric("m", {}, {"n": 1})]


def run_input(results, asynchronous=False, interval=0.01):
    """Let the agent read an input once per result. Returns (metrics that arrived, counters,
    consecutive failures as seen by auto-restart, times of the calls)"""
    left, calls, arrived = list(results), [], []

    class Source(InputPlugin):
        def gather(self):
            calls.append(time.monotonic())
            result = left.pop(0)
            if not left:
                agent.running = False
            if isinstance(result, Exception):
                raise result
            return result

    class AsyncSource(Source):
        async def gather(self):
            return Source.gather(self)

    async def main():
        plugin.interval = interval
        agent.running = True

        async def handle(metrics):
            arrived.extend(metrics or [])
        agent._handle_input_metrics = handle
        await (agent._run_async_input_plugin if asynchronous else agent._run_sync_input_plugin)(plugin)

    from concurrent.futures import ThreadPoolExecutor
    agent = TelegrafPyV2("unused.toml")
    plugin = AsyncSource() if asynchronous else Source()
    info = SimpleNamespace(instance=plugin, metrics_processed=0, error_count=0, last_error="")
    agent.plugin_manager = MagicMock(spec=PluginManager)
    agent.plugin_manager.get_all_plugins.return_value = {"source": info}
    agent._paused = lambda plugin: False
    with ThreadPoolExecutor(1) as agent._input_executor:
        asyncio.run(main())
    return arrived, info, agent._failures.get("source", 0), calls


@pytest.mark.parametrize("asynchronous", [False, True])
def test_agent_counts_failed_reads(asynchronous):
    down = ConnectionError("down")
    arrived, info, failures, _ = run_input([ONE, down, down, down], asynchronous)
    assert (len(arrived), info.metrics_processed, info.error_count, info.last_error, failures) == (1, 1, 3, "down", 3)


def test_partly_failed_read_delivers_the_rest_and_does_not_cause_a_restart():
    arrived, info, failures, _ = run_input([ReadError("one of two", ONE)] * 4)
    assert (len(arrived), info.metrics_processed, info.error_count, failures) == (4, 4, 4, 0)


def test_nothing_tried_is_neither_success_nor_failure():
    assert run_input([OSError("x"), OSError("x"), None])[2] == 2
    assert run_input([OSError("x"), OSError("x"), []])[2] == 0


def test_failing_input_keeps_its_interval():
    calls = run_input([OSError("x")] * 3, interval=0.2)[3]
    assert calls[-1] - calls[0] >= 0.38


def test_read_result():
    assert read_result(ONE, []) is ONE
    with pytest.raises(ReadError, match=r"^a \(and 2 more errors\)$") as failure:
        read_result(ONE, ["a", "b", "c"])
    assert failure.value.metrics == ONE


# ------------------------------------------------------------------ the plugins

def http_api(port):
    from plugins.inputs.http_api_input import Http_apiInputPlugin
    return Http_apiInputPlugin(f"http://127.0.0.1:{port}/")


def prometheus(port):
    from plugins.inputs.prometheus_input import PrometheusInputPlugin
    return PrometheusInputPlugin(f"http://127.0.0.1:{port}/metrics")


def database(port):
    pytest.importorskip("psycopg2")
    from plugins.inputs.database_input import DatabaseInput
    return DatabaseInput(f"postgresql://u:p@127.0.0.1:{port}/db", queries=[{"name": "a", "query": "SELECT 1"}])


def mqtt(port):
    from plugins.inputs.mqtt_input import MQTTInputPlugin
    return MQTTInputPlugin("127.0.0.1", port, "t")


def amqp(port):
    pytest.importorskip("pika")
    from plugins.inputs.amqp_input import AMQPInputPlugin
    return AMQPInputPlugin("q", "127.0.0.1", port)


def websocket(port):
    from plugins.inputs.websocket_input import WebSocketInputPlugin
    plugin = WebSocketInputPlugin(f"ws://127.0.0.1:{port}/")
    wait_for(lambda: plugin.error)
    return plugin


@pytest.mark.parametrize("create", [http_api, prometheus, database, mqtt, amqp, websocket])
def test_inputs_raise_when_the_server_is_down(create):
    plugin = create(closed_port())
    try:
        for _ in range(2):
            with pytest.raises((OSError, ReadError)):
                plugin.gather()
    finally:
        getattr(plugin, "close", lambda: None)()


def test_mqtt_reports_a_lost_connection_until_it_is_back():
    with patch("plugins.inputs.mqtt_input.mqtt.Client"):
        plugin = mqtt(1883)
    assert plugin.gather() is None  # still connecting: neither good nor bad
    plugin.on_connect(plugin.client, None, None, 0)
    assert plugin.gather() == []
    plugin.on_message(None, None, SimpleNamespace(topic="t", payload=b"1", qos=0))
    plugin.on_disconnect(None, None, 7)
    with pytest.raises(ReadError, match="connection lost") as failure:
        plugin.gather()
    assert [m.fields for m in failure.value.metrics] == [{"value": 1}]  # received before
    plugin.on_connect(plugin.client, None, None, 5)
    with pytest.raises(ReadError, match="not authori"):
        plugin.gather()
    plugin.on_connect(plugin.client, None, None, 0)
    assert plugin.gather() == []


def test_coap_timeout_raises_and_waiting_proves_nothing():
    pytest.importorskip("aiocoap")
    from plugins.inputs.coap_input import CoAPInputPlugin

    async def main():
        plugin = CoAPInputPlugin(f"coap://127.0.0.1:{closed_port(socket.SOCK_DGRAM)}/x", request_interval=60, timeout=0.3)
        with pytest.raises(ReadError, match="CoAP request to"):
            await plugin.gather()
        assert await plugin.gather() is None
        if plugin.context:
            await plugin.context.shutdown()
    asyncio.run(main())


def test_syslog_waits_for_its_port_and_not_after_close():
    from plugins.inputs.syslog_input import SyslogInputPlugin
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other:
        other.bind(("127.0.0.1", 0))
        plugin = SyslogInputPlugin("127.0.0.1", other.getsockname()[1], timeout=0.1)
        with pytest.raises(ReadError, match="cannot listen"):
            plugin.gather()
    assert plugin.gather() == []
    plugin.close()
    assert plugin.gather() == [] and plugin.sock is None


def test_database_gives_back_broken_connections():
    from plugins.inputs.database_input import DatabaseInput
    with patch.object(DatabaseInput, "_initialize_pool"):
        plugin = DatabaseInput("x", queries=[{"name": "a", "query": "SELECT 1"}])
    plugin._pool = pool = MagicMock()
    conn = pool.getconn.return_value
    conn.cursor.return_value.execute.side_effect = OSError("server closed the connection")
    conn.rollback.side_effect = OSError("connection already closed")
    with pytest.raises(ReadError, match="query a: server closed the connection"):
        plugin.gather()
    pool.putconn.assert_called_once_with(conn)
    plugin.close()
    pool.closeall.assert_called_once()


@pytest.fixture
def docker_input():
    docker = pytest.importorskip("docker")
    from plugins.inputs.docker_input import DockerInputPlugin

    def container(name, stats):
        c = MagicMock(id=name * 12, status="running")
        c.name = name
        c.image.tags = ["i"]
        c.stats.side_effect = stats
        return c

    def stats(stream=True, decode=None):
        if decode and not stream:  # as the real library does
            raise docker.errors.InvalidArgument("decode is only available in conjunction with stream=True")
        return {"cpu_stats": {}, "memory_stats": {"usage": 5}, "blkio_stats": {"io_service_bytes_recursive": None}}

    with patch("plugins.inputs.docker_input.docker.DockerClient"), patch("plugins.inputs.docker_input.docker.from_env"):
        plugin = DockerInputPlugin()
    plugin.client = MagicMock()
    plugin.client.info.return_value = {}
    plugin.client.containers.list.return_value = [container("good", stats)]
    return plugin, lambda name, error: plugin.client.containers.list.return_value.append(container(name, error))


def test_docker_reads_stats_and_reports_a_failing_container(docker_input):
    import docker
    plugin, add = docker_input
    assert {m.name for m in plugin.gather()} == {
        "docker_container_state", "docker_container_cpu", "docker_container_mem", "docker_container_net",
        "docker_container_blkio", "docker_system"}
    add("gone", docker.errors.NotFound("removed meanwhile"))
    plugin.gather()  # normal, not an error
    add("bad", docker.errors.APIError("broken"))
    with pytest.raises(ReadError, match="container bad: broken") as failure:
        plugin.gather()
    assert "docker_container_mem" in {m.name for m in failure.value.metrics}
    plugin.client.containers.list.side_effect = docker.errors.DockerException("daemon is gone")
    with pytest.raises(docker.errors.DockerException):
        plugin.gather()


def test_command_line_tools_that_fail_raise():
    from plugins.inputs.gpu_input import GPUInput
    from plugins.inputs.logs_input import LogsInput
    failed = subprocess.CompletedProcess([], 1, stdout="", stderr="no permission\n")
    with patch("subprocess.run", return_value=failed):
        for plugin in (GPUInput(), LogsInput(log_source="journald")):
            with pytest.raises(ReadError, match="failed: no permission"):
                plugin.gather()


def test_cloud_input_reports_a_metric_that_could_not_be_read():
    pytest.importorskip("boto3")
    from extensions.cloud.providers.aws import AWSCloudProvider
    provider = AWSCloudProvider(region="us-east-1")
    provider._authenticated, provider._cloudwatch = True, MagicMock()
    provider._cloudwatch.get_metric_statistics.side_effect = OSError("throttled")
    with pytest.raises(OSError, match="throttled"):
        provider.get_metric_data("CPU", "AWS/EC2", {}, 0, 1)
