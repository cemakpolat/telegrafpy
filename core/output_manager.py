"""
Async Output Manager
Handles parallel, fault-tolerant metric output processing
"""

import asyncio
import copy
import logging
import time
import threading
from typing import List, Dict, Any, Optional, Callable
from dataclasses import dataclass, field
from enum import Enum
from concurrent.futures import ThreadPoolExecutor, as_completed
import traceback

from base import Metric, OutputPlugin


class OutputState(Enum):
    """Output plugin states"""
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    FAILED = "failed"
    DISABLED = "disabled"


@dataclass
class OutputStats:
    """Output plugin statistics"""
    name: str
    state: OutputState
    total_metrics_sent: int = 0
    total_errors: int = 0
    last_success_time: float = 0.0
    last_error_time: float = 0.0
    last_error_message: str = ""
    avg_write_time: float = 0.0
    consecutive_errors: int = 0


class CircuitBreaker:
    """Circuit breaker for output plugin fault isolation"""

    def __init__(self,
                 failure_threshold: int = 5,
                 recovery_timeout: float = 60.0,
                 half_open_max_calls: int = 3):
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.half_open_max_calls = half_open_max_calls

        self.failure_count = 0
        self.last_failure_time = 0.0
        self.state = OutputState.HEALTHY
        self.half_open_calls = 0

    def can_execute(self) -> bool:
        """Check if execution is allowed"""
        if self.state == OutputState.HEALTHY:
            return True

        if self.state == OutputState.FAILED:
            # Check if recovery timeout has passed
            if time.time() - self.last_failure_time > self.recovery_timeout:
                self.state = OutputState.DEGRADED
                self.half_open_calls = 0
                logging.info("Circuit breaker moving to half-open state")
                return True
            return False

        if self.state == OutputState.DEGRADED:
            # Half-open: allow limited calls to test recovery
            return self.half_open_calls < self.half_open_max_calls

        return False

    def record_success(self):
        """Record successful execution"""
        if self.state == OutputState.DEGRADED:
            self.half_open_calls += 1
            if self.half_open_calls >= self.half_open_max_calls:
                # Recovered!
                self.state = OutputState.HEALTHY
                self.failure_count = 0
                logging.info("Circuit breaker recovered to healthy state")
        else:
            self.failure_count = 0

    def record_failure(self):
        """Record failed execution"""
        self.failure_count += 1
        self.last_failure_time = time.time()

        if self.state == OutputState.DEGRADED:
            # Failed during half-open, go back to failed
            self.state = OutputState.FAILED
            logging.warning("Circuit breaker failed during recovery, back to failed state")
        elif self.failure_count >= self.failure_threshold:
            # Too many failures, open circuit
            self.state = OutputState.FAILED
            logging.warning(f"Circuit breaker opened after {self.failure_count} failures")


@dataclass
class OutputSlot:
    """One output with everything that keeps it independent of the others.

    Its single-thread executor means an output is never written from two threads at
    once, and a slow or hung output only ever occupies its own thread. Batches that
    arrive while it is busy wait in `pending`, as (metrics, future), and go out merged
    in its next write, so a slow output can catch up."""
    name: str
    output: Optional[OutputPlugin]
    executor: ThreadPoolExecutor
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pending: list = field(default_factory=list)
    tasks: set = field(default_factory=set)


class AsyncOutputManager:
    """Manages async output processing with fault tolerance"""

    # Upper bound for one write made of several queued batches
    MAX_MERGED_METRICS = 5000

    def __init__(self,
                 outputs: List[OutputPlugin],
                 max_concurrent_outputs: int = 10,
                 output_timeout: float = 30.0,
                 enable_circuit_breaker: bool = True,
                 retry_attempts: int = 3,
                 retry_delay: float = 1.0):

        # Accepted for config compatibility only: concurrency is one write per output
        self.max_concurrent_outputs = max_concurrent_outputs
        self.output_timeout = output_timeout
        self.enable_circuit_breaker = enable_circuit_breaker
        self.retry_attempts = retry_attempts
        self.retry_delay = retry_delay

        # Output management
        self.output_stats: Dict[str, OutputStats] = {}
        self.circuit_breakers: Dict[str, CircuitBreaker] = {}

        self._slots: List[OutputSlot] = []
        for output in outputs:
            self.add_output(output)

        logging.info(f"AsyncOutputManager initialized with {len(outputs)} outputs")

    @property
    def outputs(self) -> List[OutputPlugin]:
        return [slot.output for slot in self._slots]

    @staticmethod
    def _new_executor(name: str) -> ThreadPoolExecutor:
        return ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"output-{name}")

    def add_output(self, output: OutputPlugin):
        """Start sending to an output"""
        name = getattr(output, 'name', f"{output.__class__.__name__}_{len(self._slots)}")
        self.output_stats[name] = OutputStats(name=name, state=OutputState.HEALTHY)
        self.circuit_breakers[name] = CircuitBreaker()
        self._slots.append(OutputSlot(name, output, self._new_executor(name)))

    async def remove_output(self, name: str):
        """Stop sending to an output, after what is already queued for it is written"""
        slot = next(s for s in self._slots if s.name == name)
        self._slots.remove(slot)
        if slot.tasks:
            await asyncio.wait(slot.tasks, timeout=self.output_timeout)
        slot.executor.shutdown(wait=False, cancel_futures=True)
        self.output_stats.pop(name, None)
        self.circuit_breakers.pop(name, None)

    async def replace_output(self, name: str, swap: Callable):
        """Exchange an output without losing data: batches that arrive while
        `await swap()` closes the old one and returns the new one wait for the new one.
        If swap() returns None the output is dropped."""
        slot = next(s for s in self._slots if s.name == name)
        async with slot.lock:  # held by a running write until it ends or times out
            slot.output = await swap()
            slot.executor.shutdown(wait=False, cancel_futures=True)
            slot.executor = self._new_executor(name)  # a hung write may own the old thread
            if slot.output is None:
                self._slots.remove(slot)
                return
        self.enable_output(name)

    async def write_metrics(self, metrics: List[Metric]) -> Dict[str, bool]:
        """Write metrics to all outputs concurrently"""
        if not metrics:
            return {}

        # Create tasks for all healthy outputs
        tasks = []
        output_names = []

        for slot in self._slots:
            name = slot.name

            if self.output_stats[name].state is OutputState.DISABLED:
                continue

            # Check circuit breaker
            if self.enable_circuit_breaker:
                circuit_breaker = self.circuit_breakers.get(name)
                if circuit_breaker and not circuit_breaker.can_execute():
                    logging.debug(f"Circuit breaker blocking output {name}")
                    continue

            # Create async task for this output
            task = asyncio.create_task(
                self._enqueue_write(slot, metrics)
            )
            slot.tasks.add(task)
            task.add_done_callback(slot.tasks.discard)
            tasks.append(task)
            output_names.append(name)

        if not tasks:
            logging.warning("No healthy outputs available")
            return {}

        # Wait for all outputs to complete
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Process results
        output_results = {}
        for name, result in zip(output_names, results):
            if isinstance(result, Exception):
                logging.error(f"Output {name} failed: {result}")
                output_results[name] = False
                self._record_output_failure(name, str(result))
            else:
                output_results[name] = result
                if result:
                    self._record_output_success(name)
                else:
                    self._record_output_failure(name, "Write returned False")

        return output_results

    async def _enqueue_write(self, slot: OutputSlot, metrics: List[Metric]) -> bool:
        """Write metrics once the output is free, together with whatever else queued up"""
        done = asyncio.get_running_loop().create_future()
        slot.pending.append((metrics, done))

        async with slot.lock:
            if not done.done():  # not already sent by an earlier waiter's merged write
                queue = slot.pending
                count, size = 1, len(queue[0][0])
                while count < len(queue) and size + len(queue[count][0]) <= self.MAX_MERGED_METRICS:
                    size += len(queue[count][0])
                    count += 1
                batches, queue[:count] = queue[:count], []

                success = False
                try:
                    merged = [m for batch, _ in batches for m in batch]
                    if slot.output is not None:  # None: a replacement failed to start
                        success = await self._write_to_output(slot.output, slot.name, merged, slot.executor)
                finally:
                    for _, future in batches:
                        if not future.done():
                            future.set_result(success)

        return done.result()

    async def _write_to_output(self, output: OutputPlugin, name: str, metrics: List[Metric],
                               executor: ThreadPoolExecutor) -> bool:
        """Write metrics to a single output with timeout and retry"""
        for attempt in range(self.retry_attempts):
            try:
                start_time = time.time()

                # Execute output write in thread pool
                loop = asyncio.get_event_loop()

                # After a timeout the hung write still occupies this output's thread;
                # a retry queued behind it is cancelled if it times out too.
                success = await asyncio.wait_for(
                    loop.run_in_executor(
                        executor,
                        self._safe_write,
                        output,
                        metrics
                    ),
                    timeout=self.output_timeout
                )

                write_time = time.time() - start_time
                self._update_write_time(name, write_time)

                if success:
                    return True
                else:
                    logging.warning(f"Output {name} write returned False (attempt {attempt + 1})")

            except asyncio.TimeoutError:
                logging.error(f"Output {name} timed out after {self.output_timeout}s (attempt {attempt + 1})")

            except Exception as e:
                logging.error(f"Output {name} error (attempt {attempt + 1}): {e}")

            # Wait before retry (except on last attempt)
            if attempt < self.retry_attempts - 1:
                await asyncio.sleep(self.retry_delay * (attempt + 1))  # Exponential backoff

        return False

    def _safe_write(self, output: OutputPlugin, metrics: List[Metric]) -> bool:
        """Safely execute output write with exception handling"""
        try:
            # Check if output has async write method
            if hasattr(output, 'async_write'):
                # This shouldn't happen in current thread pool execution
                logging.warning(f"Output {output.__class__.__name__} has async_write but called in sync context")

            # Shallow copies: outputs run in parallel on the same batch, and several
            # reassign metric.fields (fielddrop/fieldpass). That must not leak.
            output.write([copy.copy(m) for m in metrics])
            return True

        except Exception as e:
            logging.error(f"Error in output {output.__class__.__name__}: {e}")
            logging.debug(traceback.format_exc())
            return False

    def _record_output_success(self, name: str):
        """Record successful output operation"""
        stats = self.output_stats.get(name)
        if stats is None:  # removed meanwhile
            return
        stats.total_metrics_sent += 1
        stats.last_success_time = time.time()
        stats.consecutive_errors = 0

        # Update circuit breaker
        if self.enable_circuit_breaker and name in self.circuit_breakers:
            self.circuit_breakers[name].record_success()

        # Update state based on circuit breaker
        if name in self.circuit_breakers and stats.state is not OutputState.DISABLED:
            stats.state = self.circuit_breakers[name].state

    def _record_output_failure(self, name: str, error_message: str):
        """Record failed output operation"""
        stats = self.output_stats.get(name)
        if stats is None:  # removed meanwhile
            return
        stats.total_errors += 1
        stats.last_error_time = time.time()
        stats.last_error_message = error_message
        stats.consecutive_errors += 1

        # Update circuit breaker
        if self.enable_circuit_breaker and name in self.circuit_breakers:
            self.circuit_breakers[name].record_failure()

        # Update state based on circuit breaker
        if name in self.circuit_breakers and stats.state is not OutputState.DISABLED:
            stats.state = self.circuit_breakers[name].state

    def _update_write_time(self, name: str, write_time: float):
        """Update average write time for output"""
        stats = self.output_stats.get(name)
        if stats is None:  # removed meanwhile
            return

        # Simple exponential moving average
        if stats.avg_write_time == 0:
            stats.avg_write_time = write_time
        else:
            stats.avg_write_time = 0.1 * write_time + 0.9 * stats.avg_write_time

    def get_output_stats(self) -> Dict[str, OutputStats]:
        """Get statistics for all outputs"""
        return self.output_stats.copy()

    def get_healthy_outputs(self) -> List[str]:
        """Get list of healthy output names"""
        return [
            name for name, stats in self.output_stats.items()
            if stats.state == OutputState.HEALTHY
        ]

    def disable_output(self, name: str):
        """Manually disable an output"""
        if name in self.output_stats:
            self.output_stats[name].state = OutputState.DISABLED
            logging.info(f"Output {name} manually disabled")

    def enable_output(self, name: str):
        """Manually enable an output"""
        if name in self.output_stats:
            self.output_stats[name].state = OutputState.HEALTHY
            self.output_stats[name].consecutive_errors = 0
            if name in self.circuit_breakers:
                self.circuit_breakers[name].failure_count = 0
                self.circuit_breakers[name].state = OutputState.HEALTHY
            logging.info(f"Output {name} manually enabled")

    def get_performance_metrics(self) -> Dict[str, Any]:
        """Get detailed performance metrics"""
        total_metrics = sum(stats.total_metrics_sent for stats in self.output_stats.values())
        total_errors = sum(stats.total_errors for stats in self.output_stats.values())

        healthy_count = len(self.get_healthy_outputs())

        return {
            "total_outputs": len(self._slots),
            "healthy_outputs": healthy_count,
            "degraded_outputs": len([s for s in self.output_stats.values() if s.state == OutputState.DEGRADED]),
            "failed_outputs": len([s for s in self.output_stats.values() if s.state == OutputState.FAILED]),
            "total_metrics_sent": total_metrics,
            "total_errors": total_errors,
            "error_rate": total_errors / max(1, total_metrics + total_errors),
            "avg_write_time_ms": sum(s.avg_write_time for s in self.output_stats.values()) / max(1, len(self.output_stats)) * 1000,
            "output_details": {name: {
                "state": stats.state.value,
                "metrics_sent": stats.total_metrics_sent,
                "errors": stats.total_errors,
                "error_rate": stats.total_errors / max(1, stats.total_metrics_sent + stats.total_errors),
                "avg_write_time_ms": stats.avg_write_time * 1000,
                "consecutive_errors": stats.consecutive_errors,
                "last_error": stats.last_error_message
            } for name, stats in self.output_stats.items()}
        }

    async def close(self):
        """Close the output manager and cleanup resources"""
        logging.info("Closing AsyncOutputManager...")

        # Callers await in-flight writes first; whatever is left is a hung write.
        # ponytail: a write that never returns still delays interpreter exit (pool
        # threads are joined at exit); outputs need their own socket timeouts.
        for slot in self._slots:
            slot.executor.shutdown(wait=False, cancel_futures=True)

        logging.info("AsyncOutputManager closed")