"""Unit tests for PlaybookStore."""

import os
from types import SimpleNamespace

import pytest
import yaml

from extensions.agentic.agents.base_agent import AgentResult
from extensions.agentic.agents.diagnosis_agent import DiagnosisAgent
from extensions.agentic.agents.orchestrator_agent import OrchestratorAgent
from extensions.agentic.agents.remediation_agent import RemediationAgent
from extensions.agentic.config import AgenticConfig
from extensions.agentic.memory.playbooks import PlaybookStore
from extensions.agentic.observation.models import AnomalyType, Incident

_PLAYBOOKS_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..", "extensions", "agentic", "playbooks"
)


@pytest.fixture
def store():
    return PlaybookStore(_PLAYBOOKS_DIR)


@pytest.fixture
def empty_store(tmp_path):
    return PlaybookStore(str(tmp_path))


@pytest.fixture
def custom_store(tmp_path):
    """A store with a single test playbook."""
    pb = {
        "name": "test_playbook",
        "match": {"anomaly_type": "THROUGHPUT_DROP"},
        "steps": [{"tool": "get_pipeline_status", "args": {}}],
    }
    (tmp_path / "test.yaml").write_text(yaml.dump(pb))
    return PlaybookStore(str(tmp_path))


def test_load_real_playbooks(store):
    all_pbs = store.get_all()
    assert len(all_pbs) > 0


def test_get_all_returns_list(store):
    result = store.get_all()
    assert isinstance(result, list)


def test_match_throughput_drop(store):
    # Playbooks store lowercase enum values (AnomalyType.THROUGHPUT_DROP.value = "throughput_drop")
    incident = {
        "anomaly_type": "throughput_drop",
        "metric": "throughput_per_second",
        "severity_score": 0.8,
    }
    result = store.match(incident)
    assert result is not None
    assert result.get("name") is not None


def test_match_error_rate(store):
    incident = {
        "anomaly_type": "error_rate",
        "metric": "error_rate",
        "severity_score": 0.7,
    }
    result = store.match(incident)
    assert result is not None


def test_no_match_unknown_anomaly(store):
    incident = {
        "anomaly_type": "totally_unknown_anomaly",
        "metric": "foo",
        "severity_score": 0.5,
    }
    result = store.match(incident)
    assert result is None


def test_empty_store_returns_no_match(empty_store):
    assert empty_store.get_all() == []
    assert empty_store.match({"anomaly_type": "THROUGHPUT_DROP", "severity_score": 0.5}) is None


def test_custom_playbook_match(custom_store):
    incident = {"anomaly_type": "THROUGHPUT_DROP", "severity_score": 0.5}
    result = custom_store.match(incident)
    assert result is not None
    assert result["name"] == "test_playbook"


def test_reload_picks_up_new_file(tmp_path):
    store = PlaybookStore(str(tmp_path))
    assert store.get_all() == []

    pb = {"name": "new_pb", "match": {"anomaly_type": "QUEUE_FULL"}, "steps": []}
    (tmp_path / "new.yaml").write_text(yaml.dump(pb))
    store.reload()

    assert len(store.get_all()) == 1


def _goals(playbook, incident, episodic_memory, event_bus):
    """What the diagnosis and the remediation agent are asked when this playbook matched"""
    goals = []

    def agent(cls):
        a = cls.__new__(cls)
        a.run = lambda goal, **_: goals.append(goal) or AgentResult(success=True, conclusion="ok")
        return a
    episodic_memory.save(incident)
    OrchestratorAgent(AgenticConfig(), agent(DiagnosisAgent), agent(RemediationAgent), SimpleNamespace(),
                      episodic_memory, event_bus, None)._handle_incident(incident.to_dict(), playbook)
    return goals


@pytest.mark.parametrize("kind, name, hint, step", [
    ("plugin_down", "plugin_down", "How long has it been down?",
     "For inputs: if paused >5 min, disable and reroute"),     # YAML reads this step as a dict
    ("queue_full", "queue_pressure", "Is a specific output slow?", "Temporarily increase buffer size"),
    ("error_rate", "high_error_rate", "Which plugin is failing?", "Isolate the failing plugin"),
    ("bad_data", "bad_data", "Which input is producing bad data?", "As last resort: pause input"),
    ("disk_pressure", "disk_pressure", "Are output files growing unbounded?", "Enable log rotation"),
    ("slow_output", "slow_output", "Which output is slow?", "Restart the slow output plugin"),
    ("throughput_drop", "throughput_drop", "Is the buffer full?", "Restart the suspect input plugin"),
])
def test_bundled_playbook_reaches_both_agents(store, episodic_memory, event_bus, kind, name, hint, step):
    incident = Incident(anomaly_type=AnomalyType(kind), severity_score=0.9, plugin="p", description="d")
    playbook = store.match(incident.to_dict())
    assert playbook["name"] == name
    diagnose, remediate = _goals(playbook, incident, episodic_memory, event_bus)
    assert hint in diagnose and step in remediate


def test_tool_steps_and_no_playbook(episodic_memory, event_bus):
    tool = {"steps": [{"tool": "restart_plugin", "args": {"plugin": "p"}}]}
    assert "restart_plugin({'plugin': 'p'})" in _goals(tool, Incident(), episodic_memory, event_bus)[1]
    assert not any("laybook" in g for g in _goals(None, Incident(), episodic_memory, event_bus))
