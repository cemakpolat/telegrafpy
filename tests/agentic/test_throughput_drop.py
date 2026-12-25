"""Throughput drops are noticed at any uptime, and normal ups and downs are not reported"""
import math
import random
from types import SimpleNamespace

import pytest

from extensions.agentic.observation.models import PipelineSnapshot
from extensions.agentic.observation.observer import SystemObserver
from extensions.agentic.observation.v2_adapter import V2PipelineAdapter

POLL, HOUR, DAY = 30, 3600, 86400


class Traffic:
    """Simulated time: `per_poll(t, rnd)` metrics arrive every 30 seconds"""
    def __init__(self, per_poll):
        self.pipeline = SimpleNamespace(max_queue_size=0, setup=lambda: self.setup)
        self.observer, self.per_poll = SystemObserver(self.pipeline, None), per_poll
        self.setup, self.now, self.total, self.rnd, self.left = 1, 0, 0, random.Random(1), 0.0

    def run(self, secs, share=1.0):
        """Seconds (from now) at which a drop was reported that the agents would act on"""
        alarms, start = [], self.now
        while self.now < start + secs:
            self.now += POLL
            self.left += self.per_poll(self.now, self.rnd) * share
            self.total, self.left = self.total + int(self.left), self.left % 1
            snap = PipelineSnapshot(self.now, "running", self.now, self.total, 0, 0, 0.0, 0, {}, {}, {}, {})
            self.observer._update_rates(snap, self.now)
            if any(i.severity_score >= 0.6 for i in self.observer._check_throughput_drop(snap)):
                alarms.append(self.now - start)
        return alarms


def every(*inputs):
    """Inputs as (interval, metrics each time)"""
    return lambda t, rnd: sum(n * (t // i - (t - POLL) // i) for i, n in inputs)


def about(mean):
    return lambda t, rnd: max(0, round(rnd.gauss(mean, mean ** 0.5)))


NORMAL = {
    "every 10 s": every((10, 14)),
    "every minute": every((60, 5)),
    "500 at once every 4 min": every((240, 500)),
    "hourly batch on top": every((10, 14), (3600, 5000)),
    "only every 20 min": every((1200, 300)),
    "messages": about(300),
    "rare events": lambda t, rnd: rnd.random() < 0.2,
    "day and night": lambda t, rnd: about(150 * (1.1 + 0.9 * math.sin(2 * math.pi * t / DAY)))(t, rnd),
    "random bursts": lambda t, rnd: about(20)(t, rnd) + (2000 if rnd.random() < 0.02 else 0),
}


@pytest.mark.parametrize("name", NORMAL)
def test_normal_traffic_is_not_reported(name):
    assert Traffic(NORMAL[name]).run(3 * DAY) == []


@pytest.mark.parametrize("name", ["every 10 s", "every minute", "hourly batch on top", "messages", "day and night"])
@pytest.mark.parametrize("uptime", [HOUR, 2 * DAY])
def test_stop_is_noticed_within_minutes_and_ends_with_the_repair(name, uptime):
    traffic = Traffic(NORMAL[name])
    assert traffic.run(uptime) == []
    alarms = traffic.run(8 * HOUR, share=0)
    assert alarms[0] <= 420 and alarms[-1] == 8 * HOUR     # reported until it is repaired
    assert all(t <= 420 for t in traffic.run(HOUR))


def test_lasting_smaller_throughput_becomes_normal():
    traffic = Traffic(every((10, 10)))
    traffic.run(DAY)
    alarms = traffic.run(DAY, share=0.3)
    assert alarms[0] <= 420 and 6 * HOUR <= alarms[-1] <= 6.2 * HOUR
    assert traffic.run(DAY, share=0.3) == []
    assert traffic.run(HOUR, share=0)[0] <= 420            # and is watched from then on


def test_changed_setup_is_learned_anew():
    traffic = Traffic(every((10, 10)))
    traffic.run(DAY)
    traffic.setup = 2
    assert traffic.run(HOUR, share=0.1) == []
    assert traffic.run(HOUR, share=0) != []


def test_setup_changes_with_settings_and_pauses_but_not_with_a_restart():
    plugin = lambda: SimpleNamespace(plugin_type="cpu", config={"interval": 1}, default_interval=None, plugin=object())
    info = SimpleNamespace(state=SimpleNamespace(value="running"))
    agent = SimpleNamespace(_loaded={"input_cpu": plugin()},
                            plugin_manager=SimpleNamespace(get_all_plugins=lambda: {"input_cpu": info}))
    adapter = V2PipelineAdapter(agent)
    first = adapter.setup()
    agent._loaded = {"input_cpu": plugin()}                # restarted
    assert adapter.setup() == first
    info.state = SimpleNamespace(value="paused")
    assert adapter.setup() != first
    info.state = SimpleNamespace(value="running")
    agent._loaded["input_cpu"].config = {"interval": 10}
    assert adapter.setup() != first
