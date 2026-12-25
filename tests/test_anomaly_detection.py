"""Clear spikes are found and normal values are left alone, for signals like our inputs send."""
import math
import random

import pytest

pytest.importorskip("sklearn")  # the ML extension is off without it
from base import Metric
from extensions.ml.processors import AnomalyDetectionProcessor

SAMPLES = 1200


def counter(noise, rate):
    total = 0.0
    for _ in range(SAMPLES):
        total += max(noise.gauss(rate, rate * 0.1), 0)
        yield total


def signals():
    r = random.Random(1)
    return {
        "steps": ([{"v": 10.0 + i % 5} for i in range(SAMPLES)], {"v": 1000.0}),
        "noise": ([{"v": r.gauss(50, 5)} for _ in range(SAMPLES)], {"v": 100.0}),
        "outage": ([{"v": r.gauss(200, 20)} for _ in range(SAMPLES)], {"v": 0.0}),
        "constant": ([{"v": 12} for _ in range(SAMPLES)], {"v": 6}),
        "slow wave": ([{"v": 40 + 15 * math.sin(i / 100) + r.gauss(0, 2)} for i in range(SAMPLES)], {"v": 99.0}),
        "bursts": ([{"v": r.uniform(500, 1000) if r.random() < 0.15 else r.uniform(0, 20)} for _ in range(SAMPLES)],
                   {"v": 20000.0}),
        "cpu with running totals": (
            [{"usage_percent": r.gauss(20, 4), "cpu_count": 12, "user_time": a, "idle_time": b}
             for a, b in zip(counter(r, 5), counter(r, 50))], {"usage_percent": 99.0}),
        "running total jumps": ([{"bytes": a} for a in counter(r, 1000)], "jump"),
    }


@pytest.mark.parametrize("settings", [{}, {"contamination": 0.05, "sensitivity": 0.8}])
@pytest.mark.parametrize("name", signals())
@pytest.mark.parametrize("interval", [1, 10])
def test_finds_spikes_without_false_alarms(name, settings, interval):
    rows, spike = signals()[name]
    processor = AnomalyDetectionProcessor(update_interval=0, **settings)  # learns after every sample

    def judge(i, fields):
        # Whole seconds, sometimes one more: that is what a real agent produces
        return processor.process([Metric("m", {}, fields, 1700000000 + int(i * interval * 1.01))])[0]

    false_alarms = sum(judge(i, row).fields.get("anomaly_detected", 0) for i, row in enumerate(rows[:-1]))
    assert false_alarms <= 0.01 * SAMPLES
    last = {"bytes": rows[-1]["bytes"] + 50000} if spike == "jump" else {**rows[-1], **spike}
    found = judge(SAMPLES - 1, last)
    assert found.fields["anomaly_detected"] == 1 and found.fields["anomaly_score"] < -0.2
    assert found.tags["anomaly_severity"] == "critical"
    assert found.fields["anomaly_field"] == next(iter(spike if isinstance(spike, dict) else last))


def test_every_tag_combination_has_its_own_range():
    processor = AnomalyDetectionProcessor(min_training_samples=20)
    processor.process([Metric("disk", {"path": p}, {"used": v + i % 3}) for i in range(20) for p, v in (("/", 10), ("/data", 90))])
    small, big = processor.process([Metric("disk", {"path": p}, {"used": 90.0}) for p in ("/", "/data")])
    assert (small.fields["anomaly_detected"], big.fields["anomaly_detected"]) == (1, 0)


def test_restarted_counter_and_agent_are_no_anomaly(tmp_path):
    path = str(tmp_path / "learned.json")

    def send(processor, *values, start=0):
        return [m.fields.get("anomaly_detected") for m in processor.process(
            [Metric("net", {}, {"bytes": v}, 1700000000 + start + 10 * i) for i, v in enumerate(values)])]

    first = AnomalyDetectionProcessor(min_training_samples=50, model_path=path)
    send(first, *(1000 * i for i in range(60)))
    assert send(first, 60000, 0, 1000, 2000, start=600) == [0, 0, 0, 0]  # the counter started again at 0
    first.close()
    second = AnomalyDetectionProcessor(min_training_samples=50, model_path=path)
    assert send(second, 900000, 901000, 990000, start=9000) == [0, 0, 1]


def test_lasting_change_becomes_normal_and_series_are_limited(monkeypatch):
    processor = AnomalyDetectionProcessor(min_training_samples=50, update_interval=0)
    processor.process([Metric("m", {}, {"v": 10.0 + i % 3}) for i in range(100)])
    flags = [processor.process([Metric("m", {}, {"v": 50.0 + i % 3})])[0].fields["anomaly_detected"] for i in range(100)]
    assert flags[0] == 1 and flags[-1] == 0

    monkeypatch.setattr(AnomalyDetectionProcessor, "MAX_SERIES", 3)
    processor.process([Metric("m", {"id": str(i)}, {"v": 1}) for i in range(10)])
    assert [dict(key[1])["id"] for key in processor._series] == ["7", "8", "9"]


@pytest.mark.parametrize("settings", [{"contamination": 0.6}, {"sensitivity": 1.5}])
def test_impossible_settings_are_refused(settings):
    with pytest.raises(ValueError, match="must be between"):
        AnomalyDetectionProcessor(**settings)
