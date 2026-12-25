"""Unit tests for WorkingMemory."""

import pytest
from extensions.agentic.memory.working import WorkingMemory


def test_initial_state():
    wm = WorkingMemory(incident_id="inc-001", goal="diagnose high CPU")
    assert wm.incident_id == "inc-001"
    assert wm.goal == "diagnose high CPU"
    assert wm.step_count == 0
    assert len(wm.tool_results) == 0
    assert len(wm.hypothesis_stack) == 0


def test_add_tool_result():
    wm = WorkingMemory(incident_id="inc-001", goal="test")
    wm.add_tool_result("get_status", {"plugin": "cpu"}, {"state": "error"}, 12.5)
    assert len(wm.tool_results) == 1
    tr = wm.tool_results[0]
    assert tr.tool == "get_status"
    assert tr.duration_ms == pytest.approx(12.5)


def test_to_context_string_contains_goal():
    wm = WorkingMemory(incident_id="x", goal="find the root cause")
    ctx = wm.to_context_string()
    assert "find the root cause" in ctx


def test_to_context_string_contains_step():
    wm = WorkingMemory(incident_id="x", goal="test")
    wm.step_count = 7
    ctx = wm.to_context_string()
    assert "7" in ctx


def test_to_context_string_contains_tool_result():
    wm = WorkingMemory(incident_id="x", goal="test")
    wm.add_tool_result("list_plugins", {}, ["cpu", "disk"])
    ctx = wm.to_context_string()
    assert "list_plugins" in ctx


def test_hypothesis_stack():
    wm = WorkingMemory(incident_id="x", goal="test")
    h = wm.add_hypothesis("CPU plugin crashed", confidence=0.7)
    assert len(wm.hypothesis_stack) == 1
    ctx = wm.to_context_string()
    assert "CPU plugin crashed" in ctx
    assert "70%" in ctx


def test_hypothesis_refuted_shown_in_context():
    wm = WorkingMemory(incident_id="x", goal="test")
    h = wm.add_hypothesis("Wrong hypothesis", confidence=0.5)
    h.refuted = True
    ctx = wm.to_context_string()
    assert "✗" in ctx


def test_tool_results_capped_at_max():
    wm = WorkingMemory(incident_id="x", goal="test", max_tool_results=3)
    for i in range(5):
        wm.add_tool_result(f"tool_{i}", {}, f"result_{i}")
    assert len(wm.tool_results) == 3
    # Oldest should have been pruned
    assert wm.tool_results[0].tool == "tool_2"


def test_human_context_in_output():
    wm = WorkingMemory(incident_id="x", goal="test")
    wm.human_context = "escalation ticket: INC-9999"
    ctx = wm.to_context_string()
    assert "INC-9999" in ctx
