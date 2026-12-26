"""Extension-wide settings must reach the plugins, and a plugin's own table must win."""

import socket
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sklearn")

from base import Metric
from extensions.extension_manager import ExtensionManager
from extensions.ml.processors import AnomalyDetectionProcessor
from extensions.streaming.processors import WindowedAggregationProcessor
from extensions.web.server import WebAPIServer


def specs(ext, section, ext_config):
    manager = ExtensionManager({"extensions": {f"{ext}_enabled": True, ext: ext_config}})
    manager.load_extensions()
    return [config for _, _, _, config in manager.plugin_specs(section)]


def test_streaming_defaults_reach_processors_and_own_table_wins():
    a, b = specs("streaming", "processors", {
        "default_window_size": 30.0, "default_processing_interval": 2.0, "max_active_windows": 7,
        "processors": {"windowed_aggregation": [{"alias": "a"}, {"alias": "b", "window_size": 5.0}]}})
    assert (a["window_size"], a["processing_interval"], a["max_active_windows"]) == (30.0, 2.0, 7)
    assert b["window_size"] == 5.0


def test_cloud_aws_table_and_defaults_reach_cloudwatch():
    (config,) = specs("cloud", "inputs", {
        "default_period": 60, "default_delay": 120, "default_collection_interval": 90,
        "resource_discovery_ttl": 10, "auto_discover_resources": False,
        "aws": {"region": "eu-west-1", "profile_name": "p", "auto_discover_resources": True},
        "inputs": {"cloudwatch": {"period": 300}}})
    assert config["period"] == 300 and config["delay"] == 120
    assert config["collection_interval"] == 90 and config["resource_discovery_ttl"] == 10
    assert config["region"] == "eu-west-1" and config["profile_name"] == "p"
    assert config["auto_discover_resources"] is True


def test_processing_interval_delays_the_check_for_closed_windows():
    def emitted(interval):
        processor = WindowedAggregationProcessor(window_size=10.0, processing_interval=interval)
        processor.process([Metric("cpu", {}, {"v": 1.0}, int(time.time()))])
        out = processor.process([Metric("cpu", {}, {"v": 1.0}, int(time.time()) - 100)])
        return len(out) - 1

    assert emitted(0.0) == 1
    assert emitted(3600.0) == 0


def test_max_active_windows_emits_the_oldest_early():
    processor = WindowedAggregationProcessor(window_size=10.0, processing_interval=3600.0, max_active_windows=2)
    now = int(time.time()) + 1000  # windows that are still open
    processor.process([])
    out = processor.process([Metric("cpu", {}, {"v": float(i)}, now + 10 * i) for i in range(3)])
    aggregates = [m for m in out if m.tags.get("aggregation_type") == "windowed"]
    assert [m.fields["v_mean"] for m in aggregates] == [0.0]
    assert len(processor.active_windows) == 2


def test_web_request_timeout_answers_504():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = WebAPIServer(port=port, host="127.0.0.1", request_timeout=0.2)

    @server.app.get("/slow")
    def slow():
        time.sleep(1.5)

    assert server.start_server_background()
    try:
        started = time.monotonic()
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/slow", timeout=5)
        assert error.value.code == 504
        assert time.monotonic() - started < 1.2
    finally:
        server.stop_server()


def test_web_refuses_an_unresolved_secret_as_api_key():
    with pytest.raises(ValueError, match="not found"):
        WebAPIServer(api_key="${secret:env:TELEGRAFPY_API_KEY}")
    with pytest.raises(ValueError, match="secret for api_key was not found"):
        WebAPIServer(api_key="prefix-${secret:env:TELEGRAFPY_API_KEY}")


def test_ai_agents_refuse_a_missing_secret(monkeypatch):
    from extensions.agentic.config import AgenticConfig
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    missing = "${secret:vault:app/key}"
    for setting in ("api_key", "oncall_webhook_url"):
        with pytest.raises(ValueError, match="secret not found.*app/key"):
            AgenticConfig.from_dict({"enabled": True, setting: missing})
    assert not AgenticConfig.from_dict({"enabled": False, "api_key": missing}).enabled
    assert AgenticConfig.from_dict({"enabled": True, "anthropic_api_key": missing}).anthropic_api_key is None


def test_ml_defaults_and_models_path():
    a, b = specs("ml", "processors", {
        "models_path": "models", "auto_training": False, "training_window": 500,
        "processors": {"anomaly_detection": [{"alias": "a"}, {"model_path": "own.json", "training_enabled": True}]}})
    assert (a["training_enabled"], a["training_window"]) == (False, 500)
    assert Path(a["model_path"]) == Path("models/a.json")
    assert (b["training_enabled"], b["model_path"]) == (True, "own.json")


def test_ml_models_survive_a_restart(tmp_path):
    def processor(**kwargs):
        return AnomalyDetectionProcessor(min_training_samples=50, model_path=str(path), **kwargs)

    def score(p):
        return p.process([Metric("cpu", {}, {"usage": 90.0})])[0].fields.get("anomaly_score")

    path = tmp_path / "models" / "cpu.json"
    first = processor(training_window=60)
    first.process([Metric("cpu", {}, {"usage": 50.0 + i % 5}) for i in range(100)])
    assert [len(s.samples) for s in first._series.values()] == [60]
    expected = score(first)
    assert expected is not None
    assert score(processor(training_enabled=False)) == pytest.approx(expected)

    path.write_bytes(b"broken")
    assert score(processor()) is None  # starts over instead of failing
