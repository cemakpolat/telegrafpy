"""An incident lasts as long as its problem, and a lasting problem does not run up costs"""
import json
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from extensions.agentic.agents import base_agent, monitoring_agent
from extensions.agentic.agents.base_agent import AgentResult, BaseAgent
from extensions.agentic.agents.diagnosis_agent import DiagnosisAgent
from extensions.agentic.agents.monitoring_agent import MonitoringAgent
from extensions.agentic.agents.orchestrator_agent import OrchestratorAgent
from extensions.agentic.config import AgenticConfig
from extensions.agentic.observation.models import AnomalyType, Incident, PipelineSnapshot, Severity
from extensions.agentic.observation.observer import SystemObserver


class Agents:
    """Stand-ins for the three model agents, which count their runs"""
    def __init__(self):
        self.runs, self.ok = [], True

    def _run(self, what):
        self.runs.append(what)
        return AgentResult(success=self.ok, conclusion=what, error=None if self.ok else "failed")

    def diagnose(self, incident, hints=None): return self._run("diagnosis")
    def remediate(self, incident, diagnosis, steps): return self._run("fix")
    def write_post_mortem(self, incident, diagnosis, fix): return self._run("post-mortem")


@pytest.fixture
def world(episodic_memory, event_bus):
    w = SimpleNamespace(problem=True, agents=Agents(), memory=episodic_memory, bus=event_bus, resolved=[])
    down = lambda: Incident(anomaly_type=AnomalyType.PLUGIN_DOWN, severity=Severity.HIGH, severity_score=0.8,
                            plugin="redis", metric="plugin_state", description="redis is down")
    observer = SimpleNamespace(snapshot=lambda: None, detect_anomalies=lambda snap: [down()] if w.problem else [])
    w.new_monitor = lambda: MonitoringAgent(AgenticConfig(), observer, episodic_memory, event_bus,
                                            SimpleNamespace(match=lambda incident: None))
    w.monitor = w.new_monitor()
    w.orchestrator = OrchestratorAgent(AgenticConfig(), w.agents, w.agents, w.agents, episodic_memory, event_bus, None)
    event_bus.subscribe("incident.resolved", lambda e: w.resolved.append(e.payload))

    def poll(times=1):
        for _ in range(times):
            w.monitor._tick()
            while not w.orchestrator._queue.empty():
                w.orchestrator._dispatch(w.orchestrator._queue.get()[2])
    w.poll = poll
    return w


def test_lasting_problem_is_one_open_incident_handled_once(world):
    world.poll(20)
    assert world.agents.runs == ["diagnosis", "fix"]
    assert world.memory.stats() == {"total": 1, "resolved": 0, "open": 1}
    assert world.resolved == []


def test_incident_ends_with_the_problem_and_keeps_its_diagnosis(world):
    world.poll()
    world.problem = False
    world.poll(2)
    assert world.memory.stats()["open"] == 1      # could be a short gap
    world.poll()
    assert world.memory.stats() == {"total": 1, "resolved": 1, "open": 0}
    row, = world.memory.list_by_status("resolved")
    assert (row["diagnosis"], row["resolution"]) == ("diagnosis", "fix") and row["resolved_at"]
    assert world.resolved[0]["post_mortem"] == "post-mortem"
    world.poll(5)
    assert len(world.resolved) == 1


def test_diagnosis_gets_the_whole_snapshot(world):
    goals = []
    agent = DiagnosisAgent.__new__(DiagnosisAgent)
    agent.run = lambda goal, **_: goals.append(goal) or AgentResult(success=True, conclusion="ok")
    world.orchestrator.diagnosis_agent = agent
    snap = _snap(1, 100, 7)
    snap.plugin_errors = {f"input_{i}": i for i in range(50)}
    incident = Incident(plugin="p", severity_score=0.9, description="d", context=snap.to_dict())
    world.monitor.observer = SimpleNamespace(snapshot=lambda: None, detect_anomalies=lambda snap: [incident])
    world.poll()
    text = goals[0].split("Pipeline when it was detected:\n")[1].split("\n")[0]
    assert json.loads(text) == snap.to_dict()


def test_next_attempts_wait_longer_and_longer(world, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(monitoring_agent, "time", SimpleNamespace(monotonic=lambda: now[0], time=lambda: now[0]))
    starts = []
    for minute in range(24 * 60):
        before = len(world.agents.runs)
        world.poll()
        if len(world.agents.runs) > before:
            starts.append(minute)
        now[0] += 60
    assert starts[:5] == [0, 15, 45, 105, 225]
    assert starts[5] - starts[4] == 240 == starts[-1] - starts[-2]
    assert world.memory.stats()["total"] == 1


def test_problem_that_comes_back_at_once_does_not_start_the_agents_again(world):
    for _ in range(5):
        world.problem = True
        world.poll()
        world.problem = False
        world.poll(3)
    assert world.agents.runs.count("diagnosis") == 1
    assert world.memory.stats()["resolved"] == 5


def test_failed_attempt_is_escalated_and_keeps_the_earlier_diagnosis(world):
    world.poll()
    world.agents.ok = False
    world.monitor._problems["redis:plugin_down"].next_attempt = 0
    world.poll()
    row, = world.memory.list_open()
    assert (row["status"], row["diagnosis"], row["resolution"]) == ("escalated", "diagnosis", "fix")


def test_problem_gone_while_the_agents_work_stays_resolved(world):
    world.monitor._tick()                     # queued, the agents have not started
    world.problem = False
    for _ in range(3):
        world.monitor._tick()
    world.poll()
    assert world.agents.runs == []
    assert world.memory.stats()["resolved"] == 1


def test_restart_continues_the_open_incident(world):
    world.poll()
    world.monitor = world.new_monitor()
    world.monitor._restore_open_incidents()
    world.poll(3)
    assert world.memory.stats()["total"] == 1 and world.agents.runs == ["diagnosis", "fix"]
    world.problem = False
    world.poll(3)
    assert world.memory.stats()["open"] == 0


def _snap(ts, collected, errors, dropped=0):
    return PipelineSnapshot(ts, "running", ts, collected, 0, dropped, 0.0, 0, {"total": errors}, {}, {}, {})


def test_error_rate_covers_the_last_minutes_only():
    observer = SystemObserver(SimpleNamespace(max_queue_size=0), None)
    def rate_alarm(*args):
        snap = _snap(*args)
        observer._update_rates(snap, args[0])
        return [i.anomaly_type for i in observer.detect_anomalies(snap)]
    assert rate_alarm(0, 0, 3) == []                                   # just started
    assert rate_alarm(30, 0, 6) == [AnomalyType.ERROR_RATE]            # nothing but errors
    for ts in range(60, 361, 30):                                      # repaired
        last = rate_alarm(ts, ts * 10, 6)
    assert last == []
    assert rate_alarm(100_000, 1_000_000, 6) == []
    assert rate_alarm(100_030, 1_000_300, 36) == []                    # window still starts at 360
    assert rate_alarm(100_330, 1_003_300, 366) == [AnomalyType.ERROR_RATE]  # new, despite a long good past


def test_limit_of_model_calls_is_shared_by_all_agents(tool_registry, episodic_memory, event_bus, monkeypatch):
    monkeypatch.setattr(base_agent, "_recent_calls", type(base_agent._recent_calls)())
    calls = []
    answer = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="fine")])
    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: calls.append(1) or answer))
    config = AgenticConfig(max_llm_calls_per_hour=2)
    agents = [BaseAgent(config, tool_registry, episodic_memory, event_bus, None) for _ in range(3)]
    for agent in agents:
        agent._client = client
    results = [agent.run("hello") for agent in agents]
    assert [r.success for r in results] == [True, True, False] and len(calls) == 2
    assert "max_llm_calls_per_hour" in results[2].conclusion
    base_agent._recent_calls[0] -= 3600                                # an hour later
    assert agents[2].run("hello").success
    config.max_llm_calls_per_hour = 0
    assert all(agents[0].run("hello").success for _ in range(5))


def test_model_loop_keeps_its_instructions_and_names_the_stop_reason(tool_registry, episodic_memory, event_bus):
    def run(*answers):
        requests, answers = [], iter(answers)
        create = lambda **kw: requests.append({**kw, "messages": list(kw["messages"])}) or next(answers)
        agent = BaseAgent(AgenticConfig(max_react_steps=2, max_llm_calls_per_hour=0), tool_registry,
                          episodic_memory, event_bus, MagicMock())
        agent._client = SimpleNamespace(messages=SimpleNamespace(create=create))
        return agent.run("hello"), requests

    use = SimpleNamespace(stop_reason="tool_use", content=[
        SimpleNamespace(type="tool_use", id="t1", name="does_not_exist", input={})])
    end = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="fine")])
    result, (first, second) = run(use, end)
    assert result.success and result.conclusion == "fine"
    # Newer models reject a conversation whose earlier parts changed
    assert (first["system"], first["tools"]) == (second["system"], second["tools"])
    assert second["messages"][:len(first["messages"])] == first["messages"]
    assert second["messages"][-1]["content"][0]["tool_use_id"] == "t1"

    refusal = SimpleNamespace(stop_reason="refusal", content=[], stop_details=SimpleNamespace(category="cyber"))
    for answers, steps, text in [
        ([refusal], 1, "declined the request (cyber)"),
        ([SimpleNamespace(stop_reason="max_tokens", content=[])], 1, "cut off"),
        ([SimpleNamespace(stop_reason="something_new", content=[])], 1, "something_new"),
        ([use, use], 2, "Reached max steps (2)"),
    ]:
        result, _ = run(*answers)
        assert not result.success and result.steps_taken == steps
        assert text in result.conclusion and result.error == result.conclusion


def test_empty_keys_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    monkeypatch.setenv("TELEGRAFPY_API_KEY", "b")
    config = AgenticConfig.from_dict({"anthropic_api_key": "", "api_key": ""})
    assert (config.anthropic_api_key, config.api_key) == ("a", "b")
    assert AgenticConfig(anthropic_api_key="c").anthropic_api_key == "c"


def test_stop_does_not_wait_for_the_next_poll(world):
    world.monitor.start()
    time.sleep(0.2)  # now it waits for the next poll, 30 s by default
    started = time.monotonic()
    world.monitor.stop()
    assert time.monotonic() - started < 2 and not world.monitor._thread.is_alive()
