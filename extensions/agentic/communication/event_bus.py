"""Asyncio-based internal pub/sub event bus for agent-to-agent communication."""

import asyncio
import logging
import threading
from collections import defaultdict
from typing import Any, Callable, Dict, List

from extensions.agentic.observation.models import AgentEvent

logger = logging.getLogger(__name__)


class AgentEventBus:
    """
    Thread-safe pub/sub bus. Agents publish events; other agents subscribe by event_type.

    Works in both sync (threading) and async (asyncio) contexts — emit() is always
    callable from a regular thread; async subscribers receive events via a queue.
    """

    def __init__(self):
        self._sync_handlers: Dict[str, List[Callable[[AgentEvent], None]]] = defaultdict(list)
        self._async_queues: Dict[str, List[asyncio.Queue]] = defaultdict(list)
        self._lock = threading.Lock()

    # ── Subscribe ──────────────────────────────────────────────────────────────

    def subscribe(self, event_type: str, handler: Callable[[AgentEvent], None]) -> None:
        """Register a synchronous handler for an event type. Called from any thread."""
        with self._lock:
            self._sync_handlers[event_type].append(handler)
        logger.debug("Subscribed sync handler to %s", event_type)

    def subscribe_async(self, event_type: str) -> asyncio.Queue:
        """Return a queue that receives events of event_type (for async consumers)."""
        q: asyncio.Queue = asyncio.Queue()
        with self._lock:
            self._async_queues[event_type].append(q)
        return q

    # ── Publish ────────────────────────────────────────────────────────────────

    def emit(self, event: AgentEvent) -> None:
        """
        Publish an event to all registered handlers.
        Synchronous handlers are called inline; async queues receive a put_nowait.
        """
        with self._lock:
            sync_handlers = list(self._sync_handlers.get(event.event_type, []))
            async_queues = list(self._async_queues.get(event.event_type, []))

        for handler in sync_handlers:
            try:
                handler(event)
            except Exception:
                logger.exception("Event handler error for %s", event.event_type)

        for q in async_queues:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                logger.warning("Async event queue full, dropping event %s", event.event_type)

    # ── Housekeeping ───────────────────────────────────────────────────────────

    def unsubscribe(self, event_type: str, handler: Callable[[AgentEvent], None]) -> None:
        with self._lock:
            handlers = self._sync_handlers.get(event_type, [])
            if handler in handlers:
                handlers.remove(handler)

    def subscriber_count(self, event_type: str) -> int:
        with self._lock:
            return len(self._sync_handlers.get(event_type, []))
