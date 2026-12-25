"""
Lightweight span-based tracing — no external dependencies.
"""

import time
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional


def new_trace_id() -> str:
    return uuid.uuid4().hex


def new_span_id() -> str:
    return uuid.uuid4().hex[:8]


@dataclass
class Span:
    trace_id: str
    span_id: str
    name: str
    start_time: float
    parent_id: Optional[str] = None
    end_time: Optional[float] = None
    tags: Dict[str, str] = field(default_factory=dict)
    status: str = "ok"
    error: Optional[str] = None

    @property
    def duration_ms(self) -> float:
        if self.end_time is None:
            return (time.time() - self.start_time) * 1000
        return (self.end_time - self.start_time) * 1000

    def finish(self, error: Optional[str] = None) -> None:
        self.end_time = time.time()
        if error:
            self.status = "error"
            self.error = error

    def to_dict(self) -> dict:
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_id": self.parent_id,
            "name": self.name,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration_ms": round(self.duration_ms, 2),
            "tags": self.tags,
            "status": self.status,
            "error": self.error,
        }


class Tracer:
    """
    In-memory span store.  Keeps up to `max_traces` traces (LRU eviction).
    """

    def __init__(self, max_traces: int = 500):
        self._max_traces = max_traces
        # OrderedDict as LRU: trace_id → list of Spans
        self._traces: OrderedDict = OrderedDict()

    def start_span(
        self,
        name: str,
        trace_id: Optional[str] = None,
        parent_id: Optional[str] = None,
        tags: Optional[Dict[str, str]] = None,
    ) -> Span:
        if trace_id is None:
            trace_id = new_trace_id()

        span = Span(
            trace_id=trace_id,
            span_id=new_span_id(),
            name=name,
            start_time=time.time(),
            parent_id=parent_id,
            tags=dict(tags or {}),
        )

        if trace_id not in self._traces:
            if len(self._traces) >= self._max_traces:
                self._traces.popitem(last=False)
            self._traces[trace_id] = []
        self._traces.move_to_end(trace_id)
        self._traces[trace_id].append(span)
        return span

    def get_spans(self, trace_id: str) -> List[Span]:
        return list(self._traces.get(trace_id, []))

    def export_trace(self, trace_id: str) -> List[dict]:
        spans = self._traces.get(trace_id)
        if not spans:
            return []
        return [s.to_dict() for s in sorted(spans, key=lambda s: s.start_time)]

    @contextmanager
    def trace(
        self,
        name: str,
        trace_id: Optional[str] = None,
        tags: Optional[Dict[str, str]] = None,
    ) -> Iterator[Span]:
        span = self.start_span(name, trace_id=trace_id, tags=tags)
        try:
            yield span
        except Exception as exc:
            span.finish(error=str(exc))
            raise
        else:
            span.finish()


# Module-level singleton
tracer = Tracer()
