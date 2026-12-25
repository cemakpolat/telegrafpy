"""Unit tests for PlaybookStore."""

import os

import pytest
import yaml

from extensions.agentic.memory.playbooks import PlaybookStore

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
