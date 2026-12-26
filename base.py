import re
import threading
from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional, Iterable
import time
from concurrent.futures import Future
from dataclasses import dataclass
from enum import Enum

__version__ = "1.4.0"


def call_in_thread(func, *args) -> Future:
    """Run func in a daemon thread, which unlike a pool thread cannot block exit"""
    future = Future()
    future.set_running_or_notify_cancel()  # so that a caller giving up cannot cancel it

    def work():
        try:
            future.set_result(func(*args))
        except BaseException as e:
            future.set_exception(e)

    threading.Thread(target=work, name="plugin-call", daemon=True).start()
    return future


_URL_LOGIN = re.compile(r"(://)[^\s/\"']*@")
_URL_TOKEN = re.compile(r"([?&](?:[^=&?\s]{0,64}(?:token|key|secret|pass|auth|sig|credential)[^=&?\s]{0,64}|p|pwd)=)[^&\s\"']+", re.I)
# Slack, Discord, Telegram and Teams have the secret in the path
_URL_WEBHOOK = re.compile(r"(/services/T\w+/B\w+/|/api/webhooks/\d+/|/bot\d+:)[\w-]+|(?<=/IncomingWebhook/)[\w/-]+")


def hide_secrets(text: str) -> str:
    """Replace logins and tokens in URLs, for logs and error messages"""
    return _URL_WEBHOOK.sub(r"\1***", _URL_TOKEN.sub(r"\1***", _URL_LOGIN.sub(r"\1***@", text)))


class Metric:
    def __init__(self, name: str, tags: Dict[str, str], fields: Dict[str, Any], timestamp: float = None):
        """timestamp: seconds since 1970, by default now, to the microsecond. In whole seconds,
        databases would keep only the last of several values that arrive within a second."""
        self.name = name
        self.tags = tags
        self.fields = fields
        self.timestamp = timestamp or round(time.time(), 6)

    def __repr__(self):
        return f"Metric(name={self.name}, tags={self.tags}, fields={self.fields}, timestamp={self.timestamp})"


# InputPlugin defines the interface for input plugins
class InputPlugin(ABC):
    @abstractmethod
    def gather(self) -> Optional[List[Metric]]:
        """Read metrics, or raise when the source cannot be read; the agent logs and counts
        it. If only a part failed, raise ReadError with the metrics that were read. None
        means that nothing was tried yet (still connecting, not due), so it proves nothing."""


class ReadError(Exception):
    """An input could not read its source; `metrics` were read nevertheless"""

    def __init__(self, message: str, metrics: Iterable[Metric] = ()):
        super().__init__(message)
        self.metrics = list(metrics)


def read_result(metrics: List[Metric], errors: List[str]) -> List[Metric]:
    """What gather() returns after reading several things, of which some may have failed"""
    if errors:
        more = f" (and {len(errors) - 1} more errors)" if len(errors) > 1 else ""
        raise ReadError(errors[0] + more, metrics)
    return metrics


# Processor defines the interface for data processors
class Processor(ABC):
    @abstractmethod
    def process(self, metrics: List[Metric]) -> List[Metric]:
        pass


class WriteError(Exception):
    """An output could not deliver metrics. `undelivered` names the ones to send again
    if some were delivered; without it, all of them are."""

    def __init__(self, message: str, undelivered: Optional[List[Metric]] = None):
        super().__init__(message)
        self.undelivered = undelivered


# HTTP answers that refuse the data itself: sending it again cannot help
REJECTED_STATUS = frozenset({400, 413, 422})


# OutputPlugin defines the interface for output plugins
class OutputPlugin(ABC):
    @abstractmethod
    def write(self, metrics: List[Metric]):
        """Deliver metrics, or raise. The output manager then tries again and keeps the
        metrics meanwhile, so a plugin must not keep them as well. Data that the server
        refuses for good is logged and skipped instead: it would block all later data.

        A plugin that collects metrics for larger uploads keeps them in self.metric_buffer
        and has a flush() that sends them, or raises and leaves them there."""


def write_in_batches(metrics: List[Metric], size: int, send, attempts: int = 1,
                     wait: float = 1.0, factor: float = 2.0) -> int:
    """Call send(batch), which returns a count or raises, for every `size` metrics, with
    several attempts per batch. Raises WriteError naming what is left when one fails."""
    total = 0
    for start in range(0, len(metrics), size):
        batch, pause = metrics[start:start + size], wait
        for attempt in range(1, max(1, attempts) + 1):
            try:
                total += send(batch)
                break
            except Exception as e:
                if attempt >= attempts:
                    raise WriteError(str(e) or repr(e), metrics[start:]) from e
                time.sleep(pause)
                pause *= factor
    return total


# Time window for aggregation operations
@dataclass
class TimeWindow:
    start_time: int
    end_time: int
    window_size: int  # in seconds

    @property
    def duration(self) -> int:
        return self.end_time - self.start_time

    def contains(self, timestamp: int) -> bool:
        return self.start_time <= timestamp <= self.end_time


# Aggregation operation types
class AggregationOp(Enum):
    MIN = "min"
    MAX = "max"
    MEAN = "mean"
    MEDIAN = "median"
    SUM = "sum"
    COUNT = "count"
    STDDEV = "stddev"
    PERCENTILE = "percentile"
    HISTOGRAM = "histogram"
    RATE = "rate"


# Aggregator plugin interface
class AggregatorPlugin(ABC):
    """Base class for aggregator plugins that perform statistical operations on metrics"""

    def __init__(self, period: int = 60, drop_original: bool = True):
        self.period = period  # Aggregation period in seconds
        self.drop_original = drop_original  # Whether to drop original metrics
        self.metrics_buffer = {}  # Buffer metrics by time window

    @abstractmethod
    def aggregate(self, metrics: List[Metric], window: TimeWindow) -> List[Metric]:
        """Aggregate metrics within the given time window"""
        pass

    def process_metrics(self, metrics: List[Metric]) -> List[Metric]:
        """Process incoming metrics, buffering and aggregating when appropriate"""
        current_time = int(time.time())
        results = []

        # Buffer incoming metrics
        for metric in metrics:
            self.buffer_metric(metric)

        # Check if we should perform aggregation
        if self.should_aggregate(current_time):
            window = self.create_window(current_time)
            buffered_metrics = self.get_buffered_metrics(window)

            if buffered_metrics:
                aggregated = self.aggregate(buffered_metrics, window)
                results.extend(aggregated)

            # Clean up old buffers
            self.cleanup_old_buffers(current_time)

        # Return original metrics if not dropping them
        if not self.drop_original:
            results.extend(metrics)

        return results

    def should_aggregate(self, current_time: int) -> bool:
        """True once per period (elapsed time since the last flush)."""
        next_flush = getattr(self, "_next_flush", None)
        if next_flush is None:
            self._next_flush = current_time + self.period
            return False
        if current_time < next_flush:
            return False
        self._next_flush = current_time + self.period
        return True

    def flush(self) -> List[Metric]:
        """Aggregate whatever is buffered right now (used on shutdown)."""
        self._next_flush = 0
        return self.process_metrics([])

    def create_window(self, current_time: int) -> TimeWindow:
        """Create a time window for aggregation"""
        window_start = current_time - self.period
        return TimeWindow(
            start_time=window_start,
            end_time=current_time,
            window_size=self.period
        )

    def buffer_metric(self, metric: Metric) -> None:
        """Buffer a metric for future aggregation"""
        window_key = metric.timestamp // self.period
        if window_key not in self.metrics_buffer:
            self.metrics_buffer[window_key] = []
        self.metrics_buffer[window_key].append(metric)

    def get_buffered_metrics(self, window: TimeWindow) -> List[Metric]:
        """Drain everything buffered since the last flush."""
        # ponytail: flushes only when a batch arrives (plus flush() on shutdown);
        # add a timer if an idle input must still emit its window on time.
        drained = [m for key in sorted(self.metrics_buffer) for m in self.metrics_buffer[key]]
        self.metrics_buffer.clear()
        return drained

    def cleanup_old_buffers(self, current_time: int, max_age: int = 300) -> None:
        """Remove old metric buffers to prevent memory leaks"""
        cutoff_time = current_time - max_age
        old_keys = [k for k in self.metrics_buffer.keys() if k * self.period < cutoff_time]
        for key in old_keys:
            del self.metrics_buffer[key]
