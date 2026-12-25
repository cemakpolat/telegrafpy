"""The scenario runner with --no-dry-run really uses the agents."""
import pytest

from extensions.agentic.agents.base_agent import AgentResult
from extensions.agentic.agents.diagnosis_agent import DiagnosisAgent
from extensions.agentic.agents.remediation_agent import RemediationAgent
from extensions.agentic.scenarios import runner


@pytest.mark.parametrize("works", [True, False])
def test_scenario_fails_without_a_diagnosis(works, monkeypatch):
    calls = []

    def answer(self, *args):
        calls.append(self.name)
        return AgentResult(success=works, conclusion="broken disk", error=None if works else "no credit")
    monkeypatch.setattr(DiagnosisAgent, "diagnose", answer)
    monkeypatch.setattr(RemediationAgent, "remediate", answer)
    scenario = {"name": "s", "steps": [
        {"action": "inject_plugin_error", "plugin": "input_cpu"},
        {"action": "assert_incident", "anomaly_type": "PLUGIN_DOWN", "timeout_secs": 20}]}
    r = runner.ScenarioRunner(dry_run=False, poll_interval=1)
    monkeypatch.setattr(r, "_load_scenarios", lambda names: [scenario])
    result = r.run()[0]
    assert "DiagnosisAgent" in calls
    assert result.passed is works, result.failures
    assert works or "no credit" in result.failures[0]
