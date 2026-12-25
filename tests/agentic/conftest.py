"""Shared pytest fixtures for agentic layer unit tests."""

import os
import sys

import pytest

# Ensure project root is on sys.path
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from extensions.agentic.communication.event_bus import AgentEventBus
from extensions.agentic.memory.episodic import EpisodicMemory
from extensions.agentic.observation.models import AnomalyType, Incident, Severity
from extensions.agentic.simulation.mock_pipeline import MockPipelineOrchestrator, MockPluginManager
from extensions.agentic.tools.registry import ToolRegistry


@pytest.fixture
def tmp_db(tmp_path):
    return str(tmp_path / "test_incidents.db")


@pytest.fixture
def episodic_memory(tmp_db):
    return EpisodicMemory(tmp_db)


@pytest.fixture
def event_bus():
    return AgentEventBus()


@pytest.fixture
def mock_pipeline():
    return MockPipelineOrchestrator(base_throughput=1000.0)


@pytest.fixture
def mock_plugin_mgr():
    return MockPluginManager()


@pytest.fixture
def tool_registry():
    return ToolRegistry()


@pytest.fixture
def sample_incident():
    return Incident(
        anomaly_type=AnomalyType.THROUGHPUT_DROP,
        severity=Severity.MEDIUM,
        severity_score=0.55,
        plugin="pipeline",
        metric="throughput_per_second",
        description="Test throughput drop incident",
        context={"test": True},
    )
