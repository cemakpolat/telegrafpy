"""Values within one second all arrive, mistakes in the configuration are reported, and the
logging settings work"""
import logging
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

from agent import TelegrafPyV2
from base import Metric, __version__
from core.config_manager import ConfigValidator, unknown_settings

ROOT = Path(__file__).parent.parent
BASE = "[global]\n[inputs.cpu]\n[outputs.console]\n"


# ------------------------------------------------------------------ exact times

def test_values_within_a_second_have_their_own_time():
    times = []
    for _ in range(20):
        times.append(Metric("m", {}, {"v": 1}).timestamp)
        time.sleep(0.0005)
    assert len(set(times)) == 20 and abs(times[0] - time.time()) < 5


def test_influxdb_gets_microseconds():
    from plugins.outputs import influxdb_output
    with mock.patch.object(influxdb_output, "InfluxDBClient") as client:
        out = influxdb_output.InfluxdbOutputPlugin("h", 1, "db")
        out.write([Metric("m", {}, {"v": 1}, 1700000000.000001), Metric("m", {}, {"v": 2}, 1700000000)])
    points, settings = client.return_value.write_points.call_args
    assert [p["time"] for p in points[0]] == [1700000000000001000, 1700000000000000000]
    assert settings["time_precision"] == "n"  # InfluxDB 2.x ignores "u" and stores 1970


def test_redis_keys_do_not_overwrite_each_other():
    from plugins.outputs.redis_output import RedisOutputPlugin
    out = RedisOutputPlugin.__new__(RedisOutputPlugin)
    out.key_prefix, out.ttl, out._last_key, out.client = "t:", 0, 0, mock.MagicMock()
    for i in range(50):
        out._write_to_key(Metric("m", {}, {"v": i}))
    keys = [c.args[0] for c in out.client.pipeline.return_value.set.call_args_list]
    assert len(set(keys)) == 50


def test_windows_are_the_same_for_times_with_decimals():
    from plugins.aggregators.windowing_aggregator import WindowingAggregator
    window = WindowingAggregator.__new__(WindowingAggregator)
    window.window_size_secs, window.slide_secs = 10, 5
    assert window.get_tumbling_window_id(1234.56) == window.get_tumbling_window_id(1234) == "tumbling_1230"
    assert window.get_sliding_window_ids(1234.56) == window.get_sliding_window_ids(1234)


# ------------------------------------------------------------------ configuration

@pytest.mark.parametrize("config, message", [
    ({"input": {"cpu": {}}}, "[input] is unknown and ignored, did you mean 'inputs'?"),
    ({"buffer": {"max_sizee": 5}}, "[buffer] max_sizee is unknown and ignored, did you mean 'max_size'?"),
    ({"agentic": {"poll_interval": 5}}, "did you mean 'poll_interval_secs'?"),
    ({"extensions": {"mll_enabled": True}}, "did you mean 'ml_enabled'?"),
])
def test_unknown_settings_are_named(config, message):
    found, = unknown_settings(config)
    assert message in found


@pytest.mark.parametrize("section, message", [
    ({"global": {"interval": "5s"}}, "[global] interval must be a number"),
    ({"global": {"interval": 0}}, "[global] interval must be greater than 0"),
    ({"global": {"log_level": "LOUD"}}, "[global] log_level must be one of"),
    ({"buffer": {"max_size": "big"}}, "[buffer] max_size must be a number"),
    ({"output_manager": {"circuit_breaker": "false"}}, "[output_manager] circuit_breaker must be true or false"),
])
def test_wrong_values_are_refused(section, message):
    valid, errors = ConfigValidator().validate({"global": {}, **section})
    assert not valid and len(errors) == 1 and message in errors[0]


@pytest.mark.parametrize("text, message", [
    (BASE.replace("cpu]", 'cpu]\ninterval = "fast"'), "above 0, got 'fast'"),
    (BASE.replace("cpu]", "cpu]\ninterval = 0"), "above 0, got 0"),
    (BASE.replace("cpu]", "cpu]\nintervall = 5"), "unknown settings: intervall"),
    (BASE + "[input.cpu]\n", "[input] is unknown"),
])
def test_validate_config_fails_for_mistakes(text, message, tmp_path):
    (tmp_path / "c.toml").write_text(text)
    done = subprocess.run([sys.executable, str(ROOT / "agent.py"), "--config", "c.toml", "--validate-config"],
                          cwd=tmp_path, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 1 and message in done.stdout


def test_version():
    done = subprocess.run([sys.executable, str(ROOT / "agent.py"), "--version"], capture_output=True, text=True)
    assert done.stdout.strip() == f"TelegrafPy {__version__}"


# ------------------------------------------------------------------ logging

@pytest.fixture
def load(tmp_path, monkeypatch):
    from agent import TelegrafPyV2
    root = logging.getLogger()
    before, level = root.handlers[:], root.level
    monkeypatch.chdir(tmp_path)
    for name in ("TELEGRAFPY_LOG_FILE", "TELEGRAFPY_LOG_LEVEL"):
        monkeypatch.delenv(name, raising=False)

    def run(settings, debug=False):
        (tmp_path / "c.toml").write_text(settings)
        agent = TelegrafPyV2("c.toml", debug=debug)
        assert agent.load_config()
        agent.config_manager.shutdown()
        return logging.getLevelName(root.level)
    yield run
    root.handlers[:] = before
    root.setLevel(level)


def test_logging_settings_apply_at_the_start(load, tmp_path, monkeypatch):
    assert load('[global]\nlog_level = "ERROR"\n') == "ERROR"
    assert load('[global]\nlog_level = "ERROR"\n[logging]\nlevel = "debug"\nlog_file = "x/own.log"\n') == "DEBUG"
    assert (tmp_path / "x/own.log").read_text()
    assert load("[global]\ndebug = true\n") == "DEBUG"
    assert load('[global]\nlog_level = "ERROR"\n', debug=True) == "DEBUG"
    monkeypatch.setenv("TELEGRAFPY_LOG_LEVEL", "WARNING")
    assert load('[global]\nlog_level = "ERROR"\n') == "WARNING"


def test_own_log_file_leaves_no_default_one(load, tmp_path):
    load('[global]\n[logging]\nlog_file = "own.log"\n')
    assert (tmp_path / "own.log").exists() and not (tmp_path / "telegrafpy.log").exists()
    assert len(logging.getLogger().handlers) == 2


@pytest.mark.parametrize("global_interval, expected", [("interval = 2", [2, 2, 7]), ("", [5, 30, 7])])
def test_global_interval_applies_unless_the_input_sets_its_own(tmp_path, global_interval, expected):
    config = tmp_path / "c.toml"
    config.write_text(f"[global]\n{global_interval}\n[inputs.cpu]\n[inputs.disk]\n[[inputs.ram]]\ninterval = 7\n")
    agent = TelegrafPyV2(str(config))
    assert agent.load_config() and agent.initialize_components()
    assert [p.interval for p in agent.input_plugins] == expected
    cloud = type("Cloud", (), {"collection_interval": 300, "interval": 300, "gather": lambda self: []})()
    agent._apply_common_config(cloud, {}, "gather")
    assert cloud.interval == 300
