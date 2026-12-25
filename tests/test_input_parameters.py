"""Each test fails if the named config parameter is ignored by its input plugin."""
import time
from collections import namedtuple
from unittest.mock import Mock, patch

import pytest

from plugins.inputs.cpu_input import CPUInputPlugin
from plugins.inputs.network_input import NetworkInputPlugin
from plugins.inputs.docker_input import DockerInputPlugin
from plugins.inputs.http_api_input import Http_apiInputPlugin
from plugins.inputs.kafka_input import KafkaInputPlugin
from plugins.inputs.websocket_input import WebSocketInputPlugin

Times = namedtuple("Times", "user system idle")
Nic = namedtuple("Nic", "bytes_sent bytes_recv packets_sent packets_recv errin errout dropin dropout")


def cpu_gather(**options):
    """Two fake counter readings: total 50% busy, cpu0 100% busy, cpu1 idle."""
    def reading(n):
        def cpu_times(percpu=False):
            cores = [Times(10.0 * n, 0.0, 0.0), Times(0.0, 0.0, 10.0 * n)]
            return cores if percpu else Times(10.0 * n, 0.0, 10.0 * n)
        return cpu_times

    with patch("plugins.inputs.cpu_input.psutil.cpu_times", reading(1)):
        plugin = CPUInputPlugin(**options)
    with patch("plugins.inputs.cpu_input.psutil.cpu_times", reading(2)):
        return {m.tags["cpu"]: m for m in plugin.gather()}


def test_cpu_defaults_keep_single_total_metric():
    metrics = cpu_gather()
    assert list(metrics) == ["cpu-total"]
    assert set(metrics["cpu-total"].fields) == {
        "usage_percent", "cpu_count", "user_time", "system_time", "idle_time"}
    assert metrics["cpu-total"].fields["usage_percent"] == 50.0


def test_cpu_percpu():
    metrics = cpu_gather(percpu=True)
    assert list(metrics) == ["cpu-total", "cpu0", "cpu1"]
    assert metrics["cpu0"].fields["usage_percent"] == 100.0
    assert metrics["cpu1"].fields["usage_percent"] == 0.0


def test_cpu_totalcpu_false():
    assert list(cpu_gather(percpu=True, totalcpu=False)) == ["cpu0", "cpu1"]


def test_cpu_collect_cpu_time_false():
    fields = cpu_gather(collect_cpu_time=False)["cpu-total"].fields
    assert not [f for f in fields if f.endswith("_time")]
    assert "usage_percent" in fields


def test_cpu_report_active():
    fields = cpu_gather(report_active=True)["cpu-total"].fields
    assert fields["usage_active"] == 50.0
    assert fields["active_time"] == 20.0
    assert "active_time" not in cpu_gather(report_active=True, collect_cpu_time=False)["cpu-total"].fields


def test_cpu_gather_does_not_block():
    plugin = CPUInputPlugin()
    start = time.monotonic()
    plugin.gather()
    assert time.monotonic() - start < 0.5


NICS = {"eth0": Nic(1, 2, 3, 4, 5, 6, 7, 8), "eth1": Nic(10, 20, 30, 40, 50, 60, 70, 80),
        "lo": Nic(9, 9, 9, 9, 0, 0, 0, 0)}


def net_gather(**options):
    def counters(pernic=False):
        return NICS if pernic else Nic(20, 31, 42, 53, 55, 66, 77, 88)
    with patch("plugins.inputs.network_input.psutil.net_io_counters", counters):
        return NetworkInputPlugin(**options).gather()


def test_network_default_is_aggregate():
    (metric,) = net_gather()
    assert "interface" not in metric.tags
    assert metric.fields["bytes_sent"] == 20


def test_network_interfaces():
    (metric,) = net_gather(interfaces=["eth0"])
    assert metric.tags["interface"] == "eth0"
    assert metric.fields["bytes_recv"] == 2
    assert [m.tags["interface"] for m in net_gather(interfaces=["eth*"])] == ["eth0", "eth1"]
    assert len(net_gather(interfaces=["*"])) == 3


def container(name):
    c = Mock(status="exited", id="0123456789abcdef")
    c.name = name
    c.image.tags = ["img:latest"]
    return c


@patch("plugins.inputs.docker_input.docker")
def test_docker_container_names(mock_docker):
    mock_docker.errors.DockerException = Exception
    client = mock_docker.from_env.return_value
    client.containers.list.return_value = [container("web"), container("web-2"), container("db")]
    client.info.return_value = {}

    plugin = DockerInputPlugin(container_names=["web"], container_state_include=["exited"])
    names = [m.tags["container_name"] for m in plugin.gather() if m.name == "docker_container_state"]
    assert names == ["web"]  # exact match: not web-2, not db


@patch("plugins.inputs.docker_input.docker")
def test_docker_timeout(mock_docker):
    mock_docker.errors.DockerException = Exception
    DockerInputPlugin(timeout=5)
    mock_docker.from_env.assert_called_once_with(timeout=5)
    DockerInputPlugin(endpoint="tcp://h:2375", timeout=7)
    mock_docker.DockerClient.assert_called_once_with(base_url="tcp://h:2375", timeout=7)


@patch("plugins.inputs.http_api_input.requests")
def test_http_api_method(mock_requests):
    mock_requests.post.return_value = Mock(
        status_code=200, headers={"content-type": "application/json"}, json=lambda: {"v": 1})
    metrics = Http_apiInputPlugin("http://x/api", method="POST").gather()
    mock_requests.post.assert_called_once()
    mock_requests.get.assert_not_called()
    assert metrics[0].fields == {"v": 1}
    with pytest.raises(ValueError):
        Http_apiInputPlugin("http://x/api", method="codes")


@patch("plugins.inputs.kafka_input.KafkaConsumer")
def test_kafka_session_and_heartbeat(mock_consumer):
    KafkaInputPlugin("localhost:9092", "t")
    assert mock_consumer.call_args.kwargs["session_timeout_ms"] == 30000
    assert mock_consumer.call_args.kwargs["heartbeat_interval_ms"] == 10000
    KafkaInputPlugin("localhost:9092", "t", session_timeout_ms=45000, heartbeat_interval_ms=3000)
    assert mock_consumer.call_args.kwargs["session_timeout_ms"] == 45000
    assert mock_consumer.call_args.kwargs["heartbeat_interval_ms"] == 3000


def test_websocket_max_message_size_alias():
    with patch.object(WebSocketInputPlugin, "_start_connection_loop"):
        assert WebSocketInputPlugin("ws://x", max_message_size=4096).max_size == 4096
        assert WebSocketInputPlugin("ws://x", max_size=2048).max_size == 2048
        assert WebSocketInputPlugin("ws://x").max_size == 2 ** 20
