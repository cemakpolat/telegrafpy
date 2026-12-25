"""Unit tests for AgentEventBus."""

import pytest
from extensions.agentic.communication.event_bus import AgentEventBus
from extensions.agentic.observation.models import AgentEvent


def _evt(event_type="test.event", payload=None, correlation_id=None):
    kwargs = dict(event_type=event_type, payload=payload or {}, source_agent="test")
    if correlation_id:
        kwargs["correlation_id"] = correlation_id
    return AgentEvent(**kwargs)


def test_subscribe_and_emit(event_bus):
    received = []
    event_bus.subscribe("test.event", received.append)
    event_bus.emit(_evt("test.event"))
    assert len(received) == 1


def test_unsubscribe(event_bus):
    received = []
    handler = received.append
    event_bus.subscribe("test.event", handler)
    event_bus.unsubscribe("test.event", handler)
    event_bus.emit(_evt("test.event"))
    assert len(received) == 0


def test_multiple_handlers(event_bus):
    calls = {"a": 0, "b": 0}
    event_bus.subscribe("multi", lambda e: calls.__setitem__("a", calls["a"] + 1))
    event_bus.subscribe("multi", lambda e: calls.__setitem__("b", calls["b"] + 1))
    event_bus.emit(_evt("multi"))
    assert calls["a"] == 1
    assert calls["b"] == 1


def test_wrong_event_type(event_bus):
    received = []
    event_bus.subscribe("foo.event", received.append)
    event_bus.emit(_evt("bar.event"))
    assert len(received) == 0


def test_subscriber_count(event_bus):
    for _ in range(3):
        event_bus.subscribe("counted", lambda e: None)
    assert event_bus.subscriber_count("counted") == 3


def test_emit_does_not_raise_on_handler_exception(event_bus):
    def bad_handler(event):
        raise RuntimeError("boom")

    event_bus.subscribe("safe.event", bad_handler)
    # Should not propagate the exception
    event_bus.emit(_evt("safe.event"))


def test_correlation_id_preserved(event_bus):
    received = []
    event_bus.subscribe("corr.event", received.append)
    event_bus.emit(_evt("corr.event", correlation_id="abc-123"))
    assert received[0].correlation_id == "abc-123"


def test_payload_preserved(event_bus):
    received = []
    event_bus.subscribe("payload.test", received.append)
    event_bus.emit(_evt("payload.test", payload={"key": "value", "num": 42}))
    assert received[0].payload == {"key": "value", "num": 42}
