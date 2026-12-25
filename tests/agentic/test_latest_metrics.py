"""get_latest_metrics: the newest value per series, taken after processors."""

from types import SimpleNamespace

import pytest

from agent import TelegrafPyV2
from base import Metric
from extensions.agentic.observation import observer as observer_module
from extensions.agentic.observation.observer import SystemObserver
from extensions.agentic.security.sanitizer import sanitizer
from extensions.agentic.tools.metric_tools import build_metric_tools


@pytest.fixture
def observer(mock_pipeline, mock_plugin_mgr):
    return SystemObserver(mock_pipeline, mock_plugin_mgr)


@pytest.fixture
def latest(observer):
    return next(t for t in build_metric_tools(observer, None) if t.name == "get_latest_metrics").handler


def test_keeps_newest_value_per_series_and_filters(observer, latest):
    observer.record_metrics([
        Metric("temp", {"room": "a"}, {"value": 20.0}, 1),
        Metric("temp", {"room": "b"}, {"value": 30.0}, 1),
        Metric("cpu_usage", {}, {"percent": 5}, 1),
    ])
    observer.record_metrics([Metric("temp", {"room": "a"}, {"value": 21.0}, 2)])

    assert latest()["matched"] == 3
    room_a = latest(name="temp", tags={"room": "a"})["metrics"]
    assert [(m["fields"], m["timestamp"]) for m in room_a] == [({"value": 21.0}, 2)]
    assert room_a[0]["age_secs"] < 5
    assert latest(name="cpu*")["matched"] == 1
    limited = latest(limit=1)
    assert (limited["matched"], limited["returned"]) == (3, 1)
    assert latest(name="nope")["available_names"] == ["cpu_usage", "temp"]


def test_series_are_capped_dropping_the_stalest(observer, latest, monkeypatch):
    monkeypatch.setattr(observer_module, "_MAX_SERIES", 2)
    for name in ("a", "b", "a", "c"):
        observer.record_metrics([Metric(name, {}, {"v": 1})])
    assert [m["name"] for m in latest()["metrics"]] == ["a", "c"]


def test_pipeline_records_after_processors(observer, latest, tmp_path):
    agent = TelegrafPyV2(str(tmp_path / "unused.toml"))
    agent.agentic = SimpleNamespace(observer=observer)

    def process(metrics):
        return [Metric(m.name, m.tags, {"value": m.fields["value"] * 2}) for m in metrics if m.name != "private"]
    agent.processor_plugins = [SimpleNamespace(process=process)]
    # drop_original aggregators return nothing until their window closes
    agent.aggregator_plugins = [SimpleNamespace(process_metrics=lambda metrics: [])]

    agent._process_metrics_batch([Metric("temp", {}, {"value": 10}), Metric("private", {}, {"value": 1})])
    assert [(m["name"], m["fields"]) for m in latest()["metrics"]] == [("temp", {"value": 20})]


def test_numeric_readings_survive_sanitizing_but_secrets_do_not():
    data = {"keyspace_hits": 12, "api_key": "abc"}
    assert sanitizer.sanitize(data, keep_numbers=True) == {"keyspace_hits": 12, "api_key": "[REDACTED]"}
    assert sanitizer.sanitize(data)["keyspace_hits"] == "[REDACTED]"


def test_recording_failure_does_not_cost_the_batch(tmp_path):
    class Broken:
        def record_metrics(self, metrics):
            raise RuntimeError("boom")

    agent = TelegrafPyV2(str(tmp_path / "unused.toml"))
    agent.agentic = SimpleNamespace(observer=Broken())
    agent._process_metrics_batch([Metric("temp", {}, {"value": 1})])
    assert agent.internal_metrics["total_metrics_processed"] == 1
