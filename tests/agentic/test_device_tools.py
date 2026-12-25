"""[[devices]]: validation, list_devices and read_device."""

import copy

import pytest

from base import Metric
from core.config_manager import ConfigValidator, unknown_settings
from extensions.agentic.main import AgenticExtension
from extensions.agentic.observation.observer import SystemObserver
from extensions.agentic.tools.device_tools import build_device_tools
from extensions.agentic.tools.registry import RiskLevel

DEVICE = {
    "name": "cold-room", "location": "A12", "metric": "mqtt", "tags": {"topic": "cold/data"}, "max_age": 60,
    "measurements": [
        {"name": "temperature", "field": "temp", "unit": "°C", "min": 2, "max": 8},
        {"name": "door", "field": "value", "tags": {"topic": "cold/door"}},
    ],
}


@pytest.fixture
def observer(mock_pipeline, mock_plugin_mgr):
    return SystemObserver(mock_pipeline, mock_plugin_mgr)


@pytest.fixture
def devices():
    return [copy.deepcopy(DEVICE)]


@pytest.fixture
def tools(observer, devices):
    return {t.name: t for t in build_device_tools(observer, lambda: devices)}


def _temperature(tools):
    return tools["read_device"].handler("cold-room")["measurements"][0]


def test_list_and_read(observer, tools, devices):
    assert {t.risk_level for t in tools.values()} == {RiskLevel.READ}
    listed = tools["list_devices"].handler()["devices"][0]
    assert listed["measurements"][0] == {"name": "temperature", "unit": "°C", "min": 2, "max": 8}

    assert _temperature(tools)["status"] == "no_data"
    observer.record_metrics([
        Metric("mqtt", {"topic": "cold/data"}, {"temp": 5.0}), Metric("mqtt", {"topic": "cold/door"}, {"value": "open"}),
        Metric("mqtt", {"topic": "other"}, {"temp": 99}), Metric("mqtt", {}, {"temp": 98})])
    temperature, door = tools["read_device"].handler("cold-room")["measurements"]
    assert (temperature["value"], temperature["status"], "note" in temperature) == (5.0, "ok", False)
    assert (door["value"], door["status"]) == ("open", "ok")

    assert tools["read_device"].handler("nope")["available"] == ["cold-room"]
    devices.clear()  # as after a config reload
    assert tools["list_devices"].handler()["count"] == 0


@pytest.mark.parametrize("value, status", [
    (2, "ok"), (8, "ok"), (1.9, "out_of_range"), (8.1, "out_of_range"),
    ("5", "not_numeric"), (float("nan"), "not_numeric"), (True, "not_numeric"),
])
def test_status(observer, tools, value, status):
    observer.record_metrics([Metric("mqtt", {"topic": "cold/data"}, {"temp": value})])
    assert _temperature(tools)["status"] == status


def test_stale_and_ambiguous(observer, tools):
    observer.record_metrics([Metric("mqtt", {"topic": "cold/data", "qos": "0"}, {"temp": 5})])
    observer.latest_metrics()[0]["received_at"] -= 61
    assert (_temperature(tools)["value"], _temperature(tools)["status"]) == (5, "stale")
    observer.record_metrics([Metric("mqtt", {"topic": "cold/data", "qos": "1"}, {"temp": 6})])
    reading = _temperature(tools)
    assert (reading["value"], reading["status"]) == (6, "ok")
    assert reading["note"].startswith("2 series match")


def _errors(devices):
    config = {"global": {}, "devices": devices}
    assert unknown_settings(config) == []
    return ConfigValidator().validate(config)[1]


def test_valid_config():
    assert _errors([DEVICE]) == []


@pytest.mark.parametrize("change, message", [
    (lambda d: d.pop("name"), "'name' is missing"),
    (lambda d: d.pop("metric"), "'metric' is missing"),
    (lambda d: d.pop("measurements"), "at least one"),
    (lambda d: d.update(measurements="temp"), "'measurements' must be"),
    (lambda d: d.update(max_age=0), "greater than 0"),
    (lambda d: d.update(tags="x"), "'tags' must be"),
    (lambda d: d["measurements"][0].update(maxx=9), "unknown setting 'maxx'"),
    (lambda d: d["measurements"][0].update(max="8"), "'max' must be a number"),
    (lambda d: d["measurements"][0].update(min=9), "'min' is greater"),
    (lambda d: d["measurements"][1].update(name="temperature"), "used twice"),
])
def test_mistakes_are_rejected(devices, change, message):
    change(devices[0])
    assert any(message in e for e in _errors(devices)), _errors(devices)


def test_wrong_shape_and_duplicate_devices():
    assert _errors({"name": "x"}) and _errors([DEVICE, DEVICE])


def test_registered_in_the_extension(monkeypatch, tmp_path, mock_pipeline, mock_plugin_mgr):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    ext = AgenticExtension({"enabled": True, "mcp_enabled": True, "episodic_db_path": str(tmp_path / "i.db"),
                            "audit_log_path": str(tmp_path / "a.jsonl")},
                           mock_pipeline, mock_plugin_mgr, get_devices=lambda: [DEVICE])
    assert ext.tool_registry.execute("list_devices", {}).data["count"] == 1
