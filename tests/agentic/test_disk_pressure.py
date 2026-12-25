"""A disk that the agent writes to is reported when it is nearly full"""
import logging
import shutil
from collections import namedtuple
from types import SimpleNamespace

from extensions.agentic.observation.models import AnomalyType, PipelineSnapshot
from extensions.agentic.observation.observer import SystemObserver
from extensions.agentic.observation.v2_adapter import V2PipelineAdapter

Usage = namedtuple("Usage", "total used free")


def test_fullest_disk_the_agent_writes_to(tmp_path, monkeypatch):
    out, waiting, log = (tmp_path / name for name in ("out", "waiting", "log"))
    log.mkdir()
    free = {str(out): 50, str(waiting): 16, str(log): 60}

    def disk_usage(folder):
        if str(folder) == str(tmp_path / "gone"):
            raise FileNotFoundError(folder)
        return Usage(100, 1, free.get(str(folder), 100))  # used: as on a Mac, one volume of several
    monkeypatch.setattr(shutil, "disk_usage", disk_usage)
    outputs = [SimpleNamespace(file_path=str(out / "m.jsonl")), SimpleNamespace(file_path=str(tmp_path / "gone" / "m")),
               SimpleNamespace(name="influxdb")]
    adapter = V2PipelineAdapter(SimpleNamespace(
        output_manager=SimpleNamespace(outputs=outputs, undelivered_path=waiting)))
    observer = SystemObserver(adapter, None)

    def incidents():
        return observer._check_disk_pressure(
            PipelineSnapshot(0, "running", 0, 0, 0, 0, 0.0, 0, {}, {}, {}, {}, disk_used=adapter.disk_used()))

    handler = logging.FileHandler(log / "telegrafpy.log")
    logging.getLogger().addHandler(handler)
    try:
        assert incidents() == []                    # 84%
        free[str(waiting)] = 14
        free[str(log)] = 5
        found, = incidents()                        # two are nearly full: the fullest one
        assert found.anomaly_type is AnomalyType.DISK_PRESSURE and found.severity.value == "critical"
        assert str(log) in found.description and "95%" in found.description
    finally:
        logging.getLogger().removeHandler(handler)
        handler.close()
    assert "86%" in incidents()[0].description      # the log is elsewhere now


def test_no_output_manager_yet():
    V2PipelineAdapter(SimpleNamespace(output_manager=None)).disk_used()
