"""Metrics that a database cannot use are reported, by metric name"""
from types import SimpleNamespace

import pytest

from base import Metric
from extensions.agentic.observation import observer as module
from extensions.agentic.observation.models import AnomalyType, PipelineSnapshot
from extensions.agentic.observation.observer import SystemObserver

SNAP = PipelineSnapshot(0, "running", 0, 0, 0, 0, 0.0, 0, {}, {}, {}, {})
NAN = float("nan")


@pytest.fixture
def world(monkeypatch):
    w = SimpleNamespace(now=1000.0, observer=SystemObserver(SimpleNamespace(max_queue_size=0), None))
    monkeypatch.setattr(module, "time", SimpleNamespace(time=lambda: w.now, monotonic=lambda: w.now))
    w.send = lambda *fields, name="temp", room="a": w.observer.record_metrics(
        [Metric(name, {"room": room}, f, 1) for f in fields])
    w.found = lambda: w.observer._check_bad_data(SNAP)
    return w


@pytest.mark.parametrize("bad, problem", [
    ({"v": NAN}, "'v' is nan"), ({"v": float("-inf")}, "'v' is -inf"), ({}, "no values"),
    ({"v": None}, "no values"), ({"v": "error"}, "'v' is text, but was a number before")])
def test_what_is_bad(world, bad, problem):
    world.send(*[{"v": 1}] * 27)
    world.send(bad, bad)
    assert world.found() == []                          # one or two do not matter
    world.send(bad)
    incident, = world.found()                           # 3 of 30
    assert incident.anomaly_type is AnomalyType.BAD_DATA and incident.metric == "temp"
    assert "3 of 30" in incident.description and problem in incident.description and "'room': 'a'" in incident.description
    world.send({"v": 1})
    assert world.found() == []                          # below 10%


def test_what_is_not_bad(world):
    world.send(*[{"v": 1, "missing": None}, {"v": 2.5}, {"v": True}] * 5)
    world.send(*[{"state": "open"}] * 5, *[{"state": 5}] * 5)   # text that becomes a number
    world.send(*[{"v": "open"}] * 5, room="b")                  # another series may use text
    assert world.found() == []


def test_worst_first_and_forgotten_after_five_minutes(world):
    world.send(*[{"v": 1}] * 1000, name="cpu")          # many good ones do not hide the others
    world.send(*[{"v": NAN}] * 3, {"v": 1}, name="half")
    world.send(*[{"v": NAN}] * 3, name="broken")
    assert [i.metric for i in world.found()] == ["broken", "half"]
    assert all(0.6 <= i.severity_score < 0.9 for i in world.found())
    world.now += 200
    assert len(world.found()) == 2
    world.now += 160                                    # also when nothing arrives any more
    assert world.found() == []
    world.send({"v": 1})
    assert len(world.observer._quality) == 1


def test_memory_is_limited(world, monkeypatch):
    monkeypatch.setattr(module, "_MAX_SERIES", 10)
    for i in range(50):
        world.send({"v": 1}, name=f"m{i}")
    assert len(world.observer._numeric) <= 11 and len(world.observer._quality[-1][1]) == 10
