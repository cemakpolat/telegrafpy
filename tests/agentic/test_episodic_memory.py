"""Unit tests for EpisodicMemory."""

import pytest
from extensions.agentic.memory.episodic import EpisodicMemory
from extensions.agentic.observation.models import AnomalyType, Incident, IncidentStatus, Severity


def _make_incident(**kwargs):
    defaults = dict(
        anomaly_type=AnomalyType.THROUGHPUT_DROP,
        severity=Severity.MEDIUM,
        severity_score=0.55,
        plugin="pipeline",
        metric="throughput_per_second",
        description="test incident",
    )
    defaults.update(kwargs)
    return Incident(**defaults)


def test_save_and_get(episodic_memory, sample_incident):
    episodic_memory.save(sample_incident)
    result = episodic_memory.get(sample_incident.id)
    assert result is not None
    assert result["id"] == sample_incident.id
    assert result["anomaly_type"] == AnomalyType.THROUGHPUT_DROP.value
    assert result["plugin"] == "pipeline"


def test_list_open_returns_open_incidents(episodic_memory, sample_incident):
    episodic_memory.save(sample_incident)
    open_list = episodic_memory.list_open()
    ids = [i["id"] for i in open_list]
    assert sample_incident.id in ids


def test_update_status_to_resolved(episodic_memory, sample_incident):
    episodic_memory.save(sample_incident)
    episodic_memory.update_status(sample_incident.id, IncidentStatus.RESOLVED)
    open_list = episodic_memory.list_open()
    ids = [i["id"] for i in open_list]
    assert sample_incident.id not in ids


def test_find_similar(episodic_memory, sample_incident):
    episodic_memory.save(sample_incident)
    episodic_memory.update_status(sample_incident.id, IncidentStatus.RESOLVED)
    # DB stores enum.value (lowercase); query must match
    similar = episodic_memory.find_similar("pipeline", AnomalyType.THROUGHPUT_DROP.value)
    assert len(similar) >= 1
    assert similar[0]["id"] == sample_incident.id


def test_stats(episodic_memory):
    inc1 = _make_incident()
    inc2 = _make_incident()
    episodic_memory.save(inc1)
    episodic_memory.save(inc2)
    episodic_memory.update_status(inc1.id, IncidentStatus.RESOLVED)
    stats = episodic_memory.stats()
    assert stats["total"] == 2
    assert stats["resolved"] == 1
    assert stats["open"] == 1


def test_get_nonexistent_returns_none(episodic_memory):
    assert episodic_memory.get("no-such-id-xyz") is None


def test_save_replaces_duplicate(episodic_memory, sample_incident):
    episodic_memory.save(sample_incident)
    episodic_memory.save(sample_incident)
    stats = episodic_memory.stats()
    assert stats["total"] == 1


def test_resolved_at_set_on_resolve(episodic_memory, sample_incident):
    episodic_memory.save(sample_incident)
    episodic_memory.update_status(
        sample_incident.id, IncidentStatus.RESOLVED, diagnosis="test", resolution="fixed"
    )
    row = episodic_memory.get(sample_incident.id)
    assert row["resolved_at"] is not None
    assert row["diagnosis"] == "test"


def test_context_deserialised(episodic_memory):
    inc = _make_incident(context={"key": "value", "num": 42})
    episodic_memory.save(inc)
    row = episodic_memory.get(inc.id)
    assert row["context"]["key"] == "value"
    assert row["context"]["num"] == 42
