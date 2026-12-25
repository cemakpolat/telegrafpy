"""Unit tests for SystemObserver."""

import time

import pytest
from extensions.agentic.observation.models import AnomalyType, PipelineSnapshot
from extensions.agentic.observation.observer import SystemObserver

_TICK = 0.05  # seconds to sleep so MockPipeline accumulates real metrics


@pytest.fixture
def observer(mock_pipeline, mock_plugin_mgr):
    # Let the pipeline tick with real elapsed time before tests begin
    time.sleep(_TICK)
    return SystemObserver(mock_pipeline, mock_plugin_mgr)


def test_snapshot_returns_pipeline_snapshot(observer):
    time.sleep(_TICK)
    snap = observer.snapshot()
    assert isinstance(snap, PipelineSnapshot)
    assert snap.throughput_per_second >= 0  # ≥0: value depends on elapsed time
    assert snap.pipeline_state == "running"


def test_snapshot_adds_to_history(observer):
    for _ in range(3):
        observer.snapshot()
    assert len(observer._history) == 3


def test_no_anomalies_before_baseline_warm_up(observer):
    # Fresh observer — only 1-4 snapshots → no baseline yet
    snap = observer.snapshot()
    incidents = observer.detect_anomalies(snap)
    # No throughput-based anomalies before 5-snapshot warm-up
    types = [i.anomaly_type for i in incidents]
    assert AnomalyType.THROUGHPUT_DROP not in types


def test_detect_throughput_drop(observer):
    # The mock pipeline reports cumulative avg throughput — detection logic is best
    # tested by setting the baseline directly and providing a crafted low-throughput snapshot.
    observer._baseline_throughput = 1000.0
    snap = observer.snapshot()
    snap.throughput_per_second = 50.0  # 95% drop — well below the 40% threshold
    incidents = observer.detect_anomalies(snap)
    types = [i.anomaly_type for i in incidents]
    assert AnomalyType.THROUGHPUT_DROP in types


def test_detect_error_rate(observer, mock_pipeline):
    time.sleep(_TICK)
    mock_pipeline.inject_error_spike(0.20)
    time.sleep(_TICK)
    snap = observer.snapshot()
    incidents = observer.detect_anomalies(snap)
    types = [i.anomaly_type for i in incidents]
    assert AnomalyType.ERROR_RATE in types


def test_detect_queue_pressure(observer, mock_pipeline):
    mock_pipeline.inject_queue_pressure(0.95)
    snap = observer.snapshot()
    incidents = observer.detect_anomalies(snap)
    types = [i.anomaly_type for i in incidents]
    assert AnomalyType.QUEUE_FULL in types


def test_detect_plugin_down(observer, mock_plugin_mgr):
    mock_plugin_mgr.inject_plugin_error("input_cpu", "simulated crash")
    snap = observer.snapshot()
    incidents = observer.detect_anomalies(snap)
    types = [i.anomaly_type for i in incidents]
    assert AnomalyType.PLUGIN_DOWN in types


def test_detect_plugin_down_names_plugin(observer, mock_plugin_mgr):
    mock_plugin_mgr.inject_plugin_error("input_disk", "disk error")
    snap = observer.snapshot()
    incidents = observer.detect_anomalies(snap)
    plugin_down = [i for i in incidents if i.anomaly_type == AnomalyType.PLUGIN_DOWN]
    assert any(i.plugin == "input_disk" for i in plugin_down)


def test_get_metric_history(observer):
    for _ in range(3):
        time.sleep(_TICK)
        observer.snapshot()
    history = observer.get_metric_history("throughput_per_second", 3)
    assert len(history) == 3
    for item in history:
        assert "ts" in item
        assert "value" in item
        assert item["value"] >= 0


def test_baseline_adapts_via_ema(observer, mock_pipeline):
    # Warm up with real elapsed time
    for _ in range(6):
        time.sleep(_TICK)
        observer.snapshot()
    initial_baseline = observer._baseline_throughput
    assert initial_baseline is not None
    # Inject sustained 5x higher throughput
    mock_pipeline._base_throughput = 5000.0
    mock_pipeline._throughput_override = None
    for _ in range(5):
        time.sleep(_TICK)
        observer.snapshot()
    # EMA alpha=0.05, so after 5 steps baseline drifts upward
    assert observer._baseline_throughput > initial_baseline
