"""Unit tests for AgentMetrics (extensions.agentic.communication.metrics)."""

import pytest
from extensions.agentic.communication.metrics import AgentMetrics, Counter, Gauge, Histogram


# ── Primitives ─────────────────────────────────────────────────────────────────

def test_counter_inc():
    c = Counter()
    c.inc()
    c.inc(4)
    assert c.get() == 5


def test_gauge_set_inc_dec():
    g = Gauge(10.0)
    g.inc(5)
    g.dec(3)
    assert g.get() == pytest.approx(12.0)


def test_histogram_observe():
    h = Histogram()
    h.observe(0.05)
    h.observe(2.0)
    h.observe(50.0)
    snap = h.snapshot()
    assert snap["count"] == 3
    assert snap["sum"] == pytest.approx(52.05)


# ── AgentMetrics ───────────────────────────────────────────────────────────────

def _fresh():
    return AgentMetrics()


def test_record_incident_detected():
    m = _fresh()
    m.record_incident_detected("high", "THROUGHPUT_DROP")
    m.record_incident_detected("high", "THROUGHPUT_DROP")
    d = m.as_dict()
    assert d["incidents_detected"] == 2
    assert d["incidents_open"] == 2


def test_record_incident_resolved():
    m = _fresh()
    m.record_incident_detected("medium", "ERROR_RATE")
    m.record_incident_resolved()
    d = m.as_dict()
    assert d["incidents_open"] == 0
    assert d["incidents_resolved"] == 1


def test_incidents_open_floor_zero():
    m = _fresh()
    m.record_incident_resolved()
    assert m.as_dict()["incidents_open"] >= 0


def test_record_tool_call():
    m = _fresh()
    m.record_tool_call("get_pipeline_status", "TestAgent", True, 0.5)
    assert m.as_dict()["tool_calls"] == 1


def test_record_react_step():
    m = _fresh()
    for _ in range(3):
        m.record_react_step("DiagnosisAgent")
    assert m.as_dict()["react_steps"] == 3


def test_record_snapshot():
    m = _fresh()
    for _ in range(5):
        m.record_snapshot()
    assert m.as_dict()["snapshots"] == 5


def test_render_prometheus_contains_standard_metrics():
    m = _fresh()
    text = m.render_prometheus()
    assert "agentic_uptime_seconds" in text
    assert "agentic_observer_snapshots_total" in text
    assert "# HELP" in text
    assert "# TYPE" in text


def test_render_prometheus_gate_requests():
    m = _fresh()
    m.record_gate_request("approved")
    m.record_gate_request("approved")
    m.record_gate_request("rejected")
    text = m.render_prometheus()
    assert 'verdict="approved"' in text
    assert 'verdict="rejected"' in text


def test_render_prometheus_tool_histogram():
    m = _fresh()
    m.record_tool_call("restart_plugin", "RemediationAgent", True, 0.015)
    text = m.render_prometheus()
    assert "agentic_tool_duration_seconds_bucket" in text
    assert "agentic_tool_duration_seconds_sum" in text


def test_as_dict_keys():
    m = _fresh()
    d = m.as_dict()
    for key in ("uptime_seconds", "incidents_detected", "incidents_open",
                "incidents_resolved", "tool_calls", "react_steps", "snapshots"):
        assert key in d
