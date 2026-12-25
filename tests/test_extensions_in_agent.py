"""
Extensions wired into the agent: processors/inputs configured under
[extensions.<ext>.processors.*] / [extensions.<ext>.inputs.*] become pipeline
plugins, and the web extension serves the agent's state over HTTP.
No external network: the web server binds 127.0.0.1, AWS calls are patched.
"""

import asyncio
import copy
import json
import random
import socket
import threading
import time
import urllib.error
import urllib.request

import pytest
import toml

import agent as agent_module
from agent import TelegrafPyV2
from base import Metric
from core.plugin_manager import PluginManager
from extensions.cloud.base import CloudMetric, CloudProviderType, MetricAggregationType
from extensions.cloud.inputs.cloudwatch import CloudWatchInput
from extensions.cloud.providers.aws import AWSCloudProvider
from extensions.ml.processors import AnomalyDetectionProcessor
from extensions.streaming.processors import RealTimeAggregator, SlidingWindowAnalyzer
from extensions.web.server import WebAPIServer


@pytest.fixture(autouse=True)
def _keep_test_logging(monkeypatch):
    # The agent's logging setup replaces the root handlers and opens a log file
    monkeypatch.setattr(TelegrafPyV2, "_setup_logging", lambda self: None)


def make_agent(config):
    """An agent with plugins built from `config`, not started."""
    agent = TelegrafPyV2("unused.toml")
    agent.config = config
    agent.plugin_manager = PluginManager(enable_health_checks=False)
    agent._initialize_extensions()
    agent._initialize_input_plugins()
    agent._initialize_processor_plugins()
    return agent


def run_processors(agent, metrics):
    for processor in agent.processor_plugins:
        metrics = processor.process(metrics)
    return metrics


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def assert_not_listening(port):
    # Windows drops the SYN to a closed port instead of refusing it
    with pytest.raises((ConnectionRefusedError, TimeoutError)):
        socket.create_connection(("127.0.0.1", port), timeout=2).close()


def http_get(port, path, key=None, header="Authorization"):
    """(status, body text)"""
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
    if key:
        request.add_header(header, f"Bearer {key}" if header == "Authorization" else key)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


STREAMING = {
    "global": {},
    "extensions": {
        "streaming_enabled": True,
        "streaming": {"processors": {
            "realtime_aggregator": {
                "window_size": 30.0, "window_type": "tumbling",
                "aggregation_functions": ["mean", "count"],
                "group_by_tags": ["host"], "namepass": ["cpu*"],
            },
            "trend_analyzer": {
                "processor_type": "sliding_window_analyzer",
                "window_size": 300.0, "slide_interval": 60.0, "namepass": ["cpu"],
            },
        }},
    },
}


# ---------- generic wiring ----------

def test_streaming_processors_are_in_the_pipeline_and_emit_closed_windows():
    agent = make_agent(STREAMING)
    assert [type(p) for p in agent.processor_plugins] == [RealTimeAggregator, SlidingWindowAnalyzer]
    assert "processor_streaming_realtime_aggregator" in agent.plugin_manager.get_all_plugins()

    old = int(time.time()) - 120  # its 30s window has already closed
    batch = [Metric("cpu", {"host": "a"}, {"usage": 10.0}, old),
             Metric("cpu", {"host": "a"}, {"usage": 30.0}, old),
             Metric("disk", {"host": "a"}, {"used": 1.0}, old)]
    out = run_processors(agent, batch)

    assert batch[0] in out and batch[2] in out  # originals pass through
    realtime = [m for m in out if m.name == "realtime_cpu"]
    assert len(realtime) == 1
    assert realtime[0].fields["usage_mean"] == 20.0
    assert realtime[0].fields["usage_count"] == 2
    assert realtime[0].tags["host"] == "a"
    assert not any(m.name == "realtime_disk" for m in out)  # namepass applied


def test_streaming_open_windows_are_flushed_on_shutdown():
    agent = make_agent(STREAMING)
    out = run_processors(agent, [Metric("cpu", {"host": "a"}, {"usage": 5.0})])
    assert [m.name for m in out] == ["cpu"]  # window still open

    flushed = [m for p in agent.processor_plugins for m in p.flush()]
    assert sorted(m.name for m in flushed) == ["realtime_cpu", "trending_cpu"]
    assert all(not p.active_windows for p in agent.processor_plugins)


def test_ml_processor_trains_then_scores_metrics():
    agent = make_agent({"extensions": {"ml_enabled": True, "ml": {"processors": {
        "anomaly_detection": {"min_training_samples": 100, "contamination": 0.05,
                              "namepass": ["cp*"]},
    }}}})
    assert [type(p) for p in agent.processor_plugins] == [AnomalyDetectionProcessor]

    noise = random.Random(0)
    warmup = [Metric("cpu", {}, {"usage": noise.gauss(50.0, 2.0)}) for _ in range(100)]
    assert all("anomaly_detected" not in m.fields for m in run_processors(agent, warmup))

    normal, outlier, other = run_processors(agent, [
        Metric("cpu", {}, {"usage": 50.0}),
        Metric("cpu", {}, {"usage": 100000.0}),
        Metric("ram", {}, {"used": 1.0}),
    ])
    assert normal.fields["anomaly_detected"] == 0
    assert "anomaly_score" in normal.fields
    assert outlier.fields["anomaly_detected"] == 1
    assert outlier.tags["anomaly_severity"] != "none"
    # scored and warm-up metrics carry the same tag keys
    assert set(normal.tags) == set(outlier.tags) == set(warmup[0].tags)
    assert other.fields == {"used": 1.0} and other.tags == {}  # filtered out by namepass


def test_ml_batch_scores_match_single_scores_and_survive_bad_values():
    noise = random.Random(0)
    warmup = [noise.gauss(50.0, 2.0) for _ in range(100)]
    values = [50.0, 1e300, 51.0, float("nan"), 90.0]

    def run(batches):
        processor = AnomalyDetectionProcessor(min_training_samples=100, contamination=0.05)
        processor.process([Metric("cpu", {}, {"usage": v}) for v in warmup])
        return [m for batch in batches
                for m in processor.process([Metric("cpu", {}, {"usage": v}) for v in batch])]

    batched, single = run([values]), run([[v] for v in values])
    assert [m.fields.get("anomaly_score") for m in batched] == pytest.approx(
        [m.fields.get("anomaly_score") for m in single])
    assert [m.fields.get("anomaly_detected") for m in batched] == [0, 1, 0, None, 1]  # order kept


CLOUD = {"extensions": {"cloud_enabled": True, "cloud": {"inputs": {"cloudwatch": {
    "region": "us-east-1", "collection_interval": 300,
    "metrics": [{"namespace": "AWS/EC2", "metric_name": "CPUUtilization",
                 "dimensions": {"InstanceId": "i-1"}, "statistics": ["Average"]}],
}}}}}


def test_cloud_input_without_credentials_logs_and_returns_nothing(monkeypatch, caplog):
    monkeypatch.setattr(AWSCloudProvider, "authenticate", lambda self: False)
    agent = make_agent(CLOUD)

    assert [type(p) for p in agent.input_plugins] == [CloudWatchInput]
    plugin = agent.input_plugins[0]
    assert plugin.interval == 300

    with caplog.at_level("ERROR"):
        assert plugin.gather() == []
    assert "cannot authenticate with aws" in caplog.text


def test_cloud_input_metrics_are_gathered_and_filtered_by_the_agent(monkeypatch):
    def authenticate(self):
        self._authenticated = True
        return True

    def get_metric_data(self, metric_name, namespace, dimensions, **kwargs):
        return [CloudMetric(metric_name, namespace, dimensions, 1700000000, 12.5, "Percent",
                            MetricAggregationType.AVERAGE, CloudProviderType.AWS, region=self.region)]

    monkeypatch.setattr(AWSCloudProvider, "authenticate", authenticate)
    monkeypatch.setattr(AWSCloudProvider, "get_metric_data", get_metric_data)

    config = copy.deepcopy(CLOUD)
    cloudwatch = config["extensions"]["cloud"]["inputs"]["cloudwatch"]
    cloudwatch["interval"] = 60
    agent = make_agent(config)

    plugin = agent.input_plugins[0]
    assert plugin.interval == 60  # agent-level interval wins
    (metric,) = plugin.gather()
    assert metric.name == "cloud_cpuutilization"
    assert metric.fields["value"] == 12.5
    assert metric.tags["InstanceId"] == "i-1"

    cloudwatch["namedrop"] = ["cloud_*"]
    assert make_agent(config).input_plugins[0].gather() == []


def test_unknown_extension_plugin_is_skipped_and_reported_by_validation(tmp_path):
    config = copy.deepcopy(STREAMING)
    config["extensions"]["streaming"]["processors"]["bogus"] = {"window_size": 1.0}

    agent = make_agent(config)
    assert len(agent.processor_plugins) == 2  # the two valid ones still load

    path = tmp_path / "agent.toml"
    path.write_text(toml.dumps(config))
    validator = TelegrafPyV2(str(path))
    try:
        errors = validator.validate_config_only()
    finally:
        validator.config_manager.shutdown()
    assert errors == ["[extensions.streaming.processors.bogus] unknown plugin type"]
    assert len(validator.processor_plugins) == 2  # bound, not instantiated
    assert all(isinstance(p, type) for p in validator.processor_plugins)


def test_disabled_extension_contributes_no_plugins():
    config = copy.deepcopy(STREAMING)
    config["extensions"]["streaming_enabled"] = False
    config["extensions"]["ml_enabled"] = True  # some extension enabled, but not streaming
    assert make_agent(config).processor_plugins == []


# ---------- web API ----------

@pytest.fixture
def web_agent():
    port = free_port()
    config = copy.deepcopy(STREAMING)
    config["extensions"].update(web_enabled=True, web={
        "host": "127.0.0.1", "port": port, "api_key": "s3cret",
        "security": {"require_api_key": True, "allowed_origins": ["http://localhost:3000"]},
    })
    agent = make_agent(config)
    agent.running = True
    agent.internal_metrics.update(start_time=time.time() - 10, total_metrics_received=7,
                                  total_metrics_processed=6, total_metrics_sent=5, errors=1)
    agent.extension_manager.start_services(agent)
    yield agent, port
    if agent.extension_manager.web_server:
        agent.extension_manager.shutdown_extensions()


def test_web_endpoints_serve_agent_state(web_agent):
    agent, port = web_agent
    assert agent.extension_manager.web_server.is_running()

    status, body = http_get(port, "/health")  # liveness needs no key
    assert status == 200
    health = json.loads(body)
    assert health["status"] == "healthy"
    assert health["components"]["agent"] == {"healthy": True}
    assert health["components"]["plugins"]["running"] == 2

    status, body = http_get(port, "/status", key="s3cret")
    assert status == 200
    assert json.loads(body)["internal_metrics"]["total_metrics_received"] == 7
    assert "streaming" in json.loads(body)["extensions"]["loaded_extensions"]

    status, body = http_get(port, "/plugins", key="s3cret", header="X-API-Key")
    assert status == 200
    processors = json.loads(body)["processors"]
    assert processors["processor_streaming_realtime_aggregator"]["state"] == "running"
    assert processors["processor_streaming_trend_analyzer"]["class"] == "SlidingWindowAnalyzer"

    status, body = http_get(port, "/metrics", key="s3cret")
    assert status == 200
    lines = body.splitlines()
    assert "# TYPE telegrafpy_metrics_received_total counter" in lines
    assert "telegrafpy_metrics_received_total 7" in lines
    assert "telegrafpy_metrics_processed_total 6" in lines
    assert "telegrafpy_metrics_sent_total 5" in lines
    assert "telegrafpy_errors_total 1" in lines
    assert "telegrafpy_buffer_utilization_ratio 0" in lines
    uptime = next(l for l in lines if l.startswith("telegrafpy_uptime_seconds "))
    assert 10 <= float(uptime.split()[1]) < 60


def test_web_requires_the_api_key_outside_health(web_agent):
    _, port = web_agent
    for path in ("/status", "/plugins", "/metrics", "/api/config/summary"):
        assert http_get(port, path)[0] == 401
        assert http_get(port, path, key="wrong")[0] == 401
    assert http_get(port, "/api/config/summary", key="s3cret")[0] == 200


def test_web_server_stops_with_the_extensions(web_agent):
    agent, port = web_agent
    server = agent.extension_manager.web_server
    thread = server._server_thread

    agent.extension_manager.shutdown_extensions()

    assert not thread.is_alive()
    assert not server.is_running()
    assert agent.extension_manager.web_server is None
    assert_not_listening(port)


def test_web_port_in_use_does_not_break_the_agent(caplog):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        agent = make_agent({"extensions": {"web_enabled": True, "web": {
            "host": "127.0.0.1", "port": taken.getsockname()[1]}}})
        with caplog.at_level("ERROR"):
            agent.extension_manager.start_services(agent)
    assert agent.extension_manager.web_server is None
    assert "failed to start" in caplog.text


def test_web_config_guards():
    with pytest.raises(ValueError):  # fail closed: key required but none configured
        WebAPIServer(security={"require_api_key": True})

    limited = WebAPIServer(security={"rate_limiting": True, "max_requests_per_minute": 2})
    assert [limited._rate_limited("1.2.3.4") for _ in range(3)] == [False, False, True]
    assert limited._rate_limited("5.6.7.8") is False  # per client

    assert WebAPIServer()._rate_limited("1.2.3.4") is False  # off by default


# ---------- the whole agent ----------

def test_agent_run_with_extensions_starts_serves_and_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_module.TelegrafPyV2, "_setup_logging", lambda self: None)
    port = free_port()
    out_file = tmp_path / "metrics.jsonl"
    config = copy.deepcopy(STREAMING)
    config["extensions"].update(web_enabled=True, web={"host": "127.0.0.1", "port": port})
    config.update({
        "buffer": {"flush_interval": 0.2},
        "inputs": {"ram": {"interval": 0.2}},
        "outputs": {"file": {"path": str(out_file)}},
    })
    config["extensions"]["streaming"]["processors"]["realtime_aggregator"]["namepass"] = ["ram"]
    path = tmp_path / "agent.toml"
    path.write_text(toml.dumps(config))

    async def run():
        agent = TelegrafPyV2(str(path))
        task = asyncio.create_task(agent.start())
        try:
            await asyncio.sleep(1.5)
            loop = asyncio.get_running_loop()
            metrics = await loop.run_in_executor(None, http_get, port, "/metrics")
            plugins = await loop.run_in_executor(None, http_get, port, "/plugins")
        finally:
            agent.shutdown_event.set()
            assert await asyncio.wait_for(task, 10) is True
            await asyncio.wait_for(agent.stop(), 20)
        return agent, metrics, plugins

    agent, (status, metrics_body), (_, plugins_body) = asyncio.run(run())

    assert status == 200
    received = next(l for l in metrics_body.splitlines()
                    if l.startswith("telegrafpy_metrics_received_total "))
    assert int(received.split()[1]) > 0
    assert "input_ram" in json.loads(plugins_body)["inputs"]

    # the web thread is gone and the port released
    assert not any(t.name == "web-api" for t in threading.enumerate())
    assert_not_listening(port)

    # the streaming processor's output (flushed on stop) reached the output
    names = {json.loads(line)["name"] for line in out_file.read_text().splitlines()}
    assert {"ram", "realtime_ram"} <= names
