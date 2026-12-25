"""
High-Performance Metric Buffer System
Handles metric buffering, batching, and backpressure for scalable data processing
"""

import asyncio
import queue
import threading
import time
import logging
import statistics
from collections import defaultdict, deque
from typing import List, Optional, Callable, Dict, Any
from dataclasses import dataclass
from enum import Enum

from base import Metric


class BackpressurePolicy(Enum):
    """Backpressure handling policies"""
    DROP_OLDEST = "drop_oldest"  # Drop oldest metrics when buffer full
    DROP_NEWEST = "drop_newest"  # Drop new metrics when buffer full
    BLOCK = "block"              # Block until space available
    SAMPLE = "sample"           # Keep every Nth metric when full


@dataclass
class BufferStats:
    """Buffer performance statistics"""
    total_received: int = 0
    total_processed: int = 0
    total_dropped: int = 0
    current_size: int = 0
    max_size: int = 0
    avg_batch_size: float = 0.0
    avg_processing_time: float = 0.0
    last_flush_time: float = 0.0


class MetricBuffer:
    """High-performance metric buffer with partitioning and backpressure handling"""

    def __init__(self,
                 max_size: int = 10000,
                 batch_size: int = 100,
                 flush_interval: float = 1.0,
                 num_partitions: int = 4,
                 backpressure_policy: BackpressurePolicy = BackpressurePolicy.DROP_OLDEST,
                 enable_metrics: bool = True):

        self.max_size = max_size
        self.batch_size = batch_size
        self.flush_interval = flush_interval
        self.num_partitions = num_partitions
        self.backpressure_policy = backpressure_policy
        self.enable_metrics = enable_metrics

        # Metrics are divided by name, and every batch takes some of each part: a name
        # with very many metrics does not delay the others
        self.partitions = [
            queue.Queue()  # max_size limits all of them together, see put()
            for _ in range(num_partitions)
        ]

        # Buffer statistics
        self.stats = BufferStats(max_size=max_size)
        self._stats_lock = threading.Lock()
        self._next_warning = 0.0

        # Performance tracking
        self._batch_times = deque(maxlen=100)
        self._batch_sizes = deque(maxlen=100)

        # Shutdown coordination
        self._shutdown_event = threading.Event()
        self._wake = threading.Event()  # ends the pause of the flush thread
        self._flush_thread = None

        # Callback for batch processing
        self._batch_callback: Optional[Callable[[List[Metric]], None]] = None

        logging.info(f"MetricBuffer initialized: {num_partitions} partitions, "
                    f"max_size={max_size}, batch_size={batch_size}")

    def start(self, batch_callback: Callable[[List[Metric]], None]):
        """Start the buffer with a batch processing callback"""
        self._batch_callback = batch_callback

        # Start background flush thread
        self._flush_thread = threading.Thread(
            target=self._flush_worker,
            name="MetricBuffer-Flush",
            daemon=True
        )
        self._flush_thread.start()

        logging.info("MetricBuffer started")

    def stop(self, timeout: float = 30.0):
        """Stop the buffer and flush remaining metrics"""
        logging.info("Stopping MetricBuffer...")

        self._shutdown_event.set()
        self._wake.set()

        if self._flush_thread:
            self._flush_thread.join(timeout=timeout)

        # Final flush
        self._flush_all_partitions()

        logging.info("MetricBuffer stopped")

    def put(self, metric: Metric) -> bool:
        """Add a metric to the buffer"""
        if self._shutdown_event.is_set():
            return False

        # Choose partition based on metric name hash for load balancing
        partition_idx = hash(metric.name) % self.num_partitions
        partition = self.partitions[partition_idx]

        if self.free() <= 0 and not self._make_room(metric):
            self._dropped()
            return False

        partition.put_nowait(metric)
        self._update_stats(received=1)
        if self.free() < self.max_size / 2:
            self._wake.set()
        return True

    def free(self) -> int:
        """How many more metrics fit"""
        return self.max_size - sum(p.qsize() for p in self.partitions)

    def _make_room(self, metric: Metric) -> bool:
        """Apply the backpressure policy to a full buffer; False: the new metric is dropped"""
        policy = self.backpressure_policy
        if policy == BackpressurePolicy.BLOCK:
            deadline = time.monotonic() + 0.1  # not for ever
            while self.free() <= 0:
                if time.monotonic() > deadline:
                    return False
                time.sleep(0.005)
            return True

        # Simple sampling: keep the metrics of every 10th name when under pressure
        if policy == BackpressurePolicy.DROP_OLDEST or (
                policy == BackpressurePolicy.SAMPLE and hash(metric.name) % 10 == 0):
            try:
                max(self.partitions, key=queue.Queue.qsize).get_nowait()
                self._dropped()
            except queue.Empty:
                pass  # the flush thread was faster
            return True
        return False

    def _dropped(self):
        """Count a lost metric, and say so once a minute"""
        self._update_stats(dropped=1)
        if time.monotonic() >= self._next_warning:
            self._next_warning = time.monotonic() + 60
            logging.warning(f"Metrics are lost: the buffer is full ({self.max_size} metrics, "
                            f"{self.stats.total_dropped} lost so far). Raise [buffer] max_size, "
                            f"or find out what slows down the pipeline")

    def _flush_worker(self):
        """Background worker to flush metrics in batches"""
        while not self._shutdown_event.is_set():
            try:
                start_time = time.time()

                # Collect metrics from all partitions
                batch = self._collect_batch()

                if batch and self._batch_callback:
                    batch_start = time.time()
                    self._batch_callback(batch)
                    batch_time = time.time() - batch_start

                    # Update performance stats
                    with self._stats_lock:
                        self._batch_times.append(batch_time)
                        self._batch_sizes.append(len(batch))
                        self.stats.avg_processing_time = statistics.mean(self._batch_times)
                        self.stats.avg_batch_size = statistics.mean(self._batch_sizes)
                        self.stats.last_flush_time = time.time()

                    self._update_stats(processed=len(batch))

                # A full batch means there is a backlog: keep draining, don't sleep
                if len(batch) >= self.batch_size:
                    continue

                # Sleep for remaining flush interval
                elapsed = time.time() - start_time
                sleep_time = max(0, self.flush_interval - elapsed)

                if sleep_time > 0:
                    self._wake.wait(sleep_time)
                    if not self._shutdown_event.is_set():
                        self._wake.clear()

            except Exception as e:
                logging.error(f"Error in flush worker: {e}")
                time.sleep(0.1)  # Brief pause on error

    def _collect_batch(self) -> List[Metric]:
        """Collect up to batch_size metrics: a fair share from every partition
        first, then top up from whichever partitions still have metrics."""
        batch = []
        fair_share = max(1, self.batch_size // self.num_partitions)

        for limit in (fair_share, self.batch_size):
            for partition in self.partitions:
                for _ in range(min(limit, self.batch_size - len(batch))):
                    try:
                        batch.append(partition.get_nowait())
                    except queue.Empty:
                        break

        return batch

    def _flush_all_partitions(self):
        """Flush all remaining metrics from all partitions"""
        remaining_metrics = []

        for partition in self.partitions:
            while True:
                try:
                    metric = partition.get_nowait()
                    remaining_metrics.append(metric)
                except queue.Empty:
                    break

        if remaining_metrics and self._batch_callback:
            logging.info(f"Flushing {len(remaining_metrics)} remaining metrics")
            self._batch_callback(remaining_metrics)
            self._update_stats(processed=len(remaining_metrics))

    def _update_stats(self, received: int = 0, processed: int = 0, dropped: int = 0):
        """Update buffer statistics"""
        if not self.enable_metrics:
            return

        with self._stats_lock:
            self.stats.total_received += received
            self.stats.total_processed += processed
            self.stats.total_dropped += dropped

            # Calculate current size
            self.stats.current_size = sum(partition.qsize() for partition in self.partitions)

    def get_stats(self) -> BufferStats:
        """Get current buffer statistics"""
        with self._stats_lock:
            # Update current size
            self.stats.current_size = sum(partition.qsize() for partition in self.partitions)
            return self.stats

    def is_healthy(self) -> bool:
        """Check if buffer is healthy (not overwhelmed)"""
        stats = self.get_stats()

        # Check if buffer is too full
        if stats.current_size > self.max_size * 0.8:
            return False

        # Check drop rate
        if stats.total_received > 0:
            drop_rate = stats.total_dropped / stats.total_received
            if drop_rate > 0.1:  # More than 10% drop rate
                return False

        return True

    def get_performance_metrics(self) -> Dict[str, Any]:
        """Get detailed performance metrics"""
        stats = self.get_stats()

        return {
            "buffer_size": stats.current_size,
            "buffer_utilization": stats.current_size / self.max_size,
            "total_received": stats.total_received,
            "total_processed": stats.total_processed,
            "total_dropped": stats.total_dropped,
            "drop_rate": stats.total_dropped / max(1, stats.total_received),
            "avg_batch_size": stats.avg_batch_size,
            "avg_processing_time_ms": stats.avg_processing_time * 1000,
            "throughput_per_sec": stats.total_processed / max(1, time.time() - (stats.last_flush_time or time.time())),
            "partition_sizes": [p.qsize() for p in self.partitions],
            "is_healthy": self.is_healthy()
        }
