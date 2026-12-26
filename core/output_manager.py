"""
Async Output Manager
Handles parallel, fault-tolerant metric output processing
"""

import asyncio
import copy
import json
import logging
import os
import time
import threading
from typing import List, Dict, Any, Optional, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from pathlib import Path
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor, as_completed
import traceback

from base import Metric, OutputPlugin, WriteError, hide_secrets

# Raised by code that cannot handle the data, not by a server that is away: metrics
# that fail this way are dropped, because keeping them would block everything after them
DATA_ERRORS = (ValueError, TypeError, KeyError, AttributeError, IndexError)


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
    metrics_delivered: int = 0
    metrics_dropped: int = 0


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
    in its next write, so a slow output can catch up. Metrics that could not be
    delivered wait in `backlog` and go out first once the output works again."""
    name: str
    output: Optional[OutputPlugin]
    executor: ThreadPoolExecutor
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pending: list = field(default_factory=list)
    backlog: list = field(default_factory=list)
    sending: list = field(default_factory=list)  # taken from the backlog by the running write
    saved: bool = False  # there is a file with undelivered metrics
    saved_at: float = float("-inf")  # time.monotonic() of the last attempt to save
    in_file: int = 0  # metrics in that file, with crash_safe also delivered ones
    tasks: set = field(default_factory=set)


class AsyncOutputManager:
    """Manages async output processing with fault tolerance"""

    # Upper bound for one write made of several queued batches
    MAX_MERGED_METRICS = 5000
    # Seconds between two saves to undelivered_path while an output is down
    SAVE_INTERVAL = 10.0

    def __init__(self,
                 outputs: List[OutputPlugin],
                 output_timeout: float = 30.0,
                 enable_circuit_breaker: bool = True,
                 retry_attempts: int = 3,
                 retry_delay: float = 1.0,
                 metric_buffer_limit: int = 10000,
                 undelivered_path: Optional[str] = None,
                 crash_safe: bool = False):

        self.output_timeout = output_timeout
        self.enable_circuit_breaker = enable_circuit_breaker
        self.retry_attempts = retry_attempts
        self.retry_delay = retry_delay
        self.metric_buffer_limit = metric_buffer_limit  # undelivered metrics kept per output

        # Folder that keeps undelivered metrics while the agent is stopped, or None
        self.undelivered_path = Path(undelivered_path) if undelivered_path else None
        if self.undelivered_path:
            try:
                self.undelivered_path.mkdir(parents=True, exist_ok=True)
                if not os.access(self.undelivered_path, os.W_OK):
                    raise PermissionError("not writable")
            except OSError as e:  # say so now, not when the metrics are about to get lost
                logging.error(f"[output_manager] undelivered_path {undelivered_path} cannot be used: {e}")

        # Write every metric to that folder before it is sent, not only undelivered ones
        self.crash_safe = crash_safe and bool(self.undelivered_path)
        if crash_safe and not self.undelivered_path:
            logging.error("[output_manager] crash_safe has no effect without undelivered_path")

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

    def has_output(self, name: str) -> bool:
        return any(slot.name == name for slot in self._slots)

    def add_output(self, output: Optional[OutputPlugin], name: str = None):
        """Start sending to an output. None: it is still starting; metrics wait for it
        until replace_output() brings it."""
        name = name or getattr(output, 'name', f"{output.__class__.__name__}_{len(self._slots)}")
        self.output_stats[name] = OutputStats(name=name, state=OutputState.HEALTHY)
        self.circuit_breakers[name] = CircuitBreaker()
        slot = OutputSlot(name, output, self._new_executor(name))
        self._slots.append(slot)
        self._load(slot)

    async def remove_output(self, name: str):
        """Stop sending to an output, after what is already queued for it is written"""
        slot = next(s for s in self._slots if s.name == name)
        self._slots.remove(slot)
        if slot.tasks:
            await asyncio.wait(slot.tasks, timeout=self.output_timeout)
        await self._flush_output(slot)
        slot.executor.shutdown(wait=False, cancel_futures=True)
        if not self._save(slot):
            logging.error(f"Output {name} removed with {len(slot.backlog)} undelivered metrics")
        self.output_stats.pop(name, None)
        self.circuit_breakers.pop(name, None)

    async def replace_output(self, name: str, swap: Callable, still_starting: Callable = lambda: False):
        """Exchange an output without losing data: batches that arrive while
        `await swap()` closes the old one and returns the new one wait for the new one.
        If swap() returns None the output is dropped, unless it is still starting."""
        slot = next(s for s in self._slots if s.name == name)
        async with slot.lock:  # held by a running write until it ends or times out
            await self._flush_output(slot)
            slot.output = await swap()
            slot.executor.shutdown(wait=False, cancel_futures=True)
            slot.executor = self._new_executor(name)  # a hung write may own the old thread
            if slot.output is None:
                if not still_starting():
                    self._slots.remove(slot)
                    self._save(slot)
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

            if slot.output is None:  # still starting
                self._journal(slot, metrics)
                self._keep(slot, metrics)
                continue

            # Check circuit breaker
            if self.enable_circuit_breaker:
                circuit_breaker = self.circuit_breakers.get(name)
                if circuit_breaker and not circuit_breaker.can_execute():
                    logging.debug(f"Circuit breaker blocking output {name}")
                    self._journal(slot, metrics)
                    self._keep(slot, metrics)
                    continue

            # Before the first await: the pipeline relies on it, see agent._save_pipeline()
            self._journal(slot, metrics)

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
            if isinstance(result, asyncio.CancelledError):  # by close(), which logs it
                output_results[name] = False
            elif isinstance(result, Exception):
                logging.error(f"Output {name} failed: {result}")
                output_results[name] = False
                self._record_output_failure(name, str(result))
            else:
                output_results[name] = not result
                if result:
                    self._record_output_failure(name, result)
                else:
                    self._record_output_success(name)

        return output_results

    async def _enqueue_write(self, slot: OutputSlot, metrics: List[Metric]) -> str:
        """Write metrics once the output is free, together with whatever else is waiting.
        Returns "" when they were delivered, else the error."""
        done = asyncio.get_running_loop().create_future()
        slot.pending.append((metrics, done))

        async with slot.lock:
            if not done.done():  # not already sent by an earlier waiter's merged write
                batches, slot.pending = slot.pending, []
                error = "write was interrupted"
                try:
                    slot.backlog.extend(m for batch, _ in batches for m in batch)
                    error = await self._send_backlog(slot, self.retry_attempts)
                finally:
                    for _, future in batches:
                        if not future.done():
                            future.set_result(error)

        return done.result()

    async def _send_backlog(self, slot: OutputSlot, attempts: int) -> str:
        """Write what is waiting, oldest first, until done or until a write fails.
        Returns the last error, or ""."""
        if slot.output is None:  # a replacement failed to start
            return "output is not running"
        failure = ""
        while slot.backlog:
            chunk = slot.backlog[:self.MAX_MERGED_METRICS]
            del slot.backlog[:len(chunk)]
            slot.sending = left = chunk
            try:
                left, error = await self._write_to_output(slot, chunk, attempts)
            finally:  # also when cancelled: nothing gets lost
                slot.backlog[:0] = left
                slot.sending = []
            failure = error or failure
            if left:
                self._keep(slot, [])
                break
        if slot.saved and not slot.backlog:  # everything arrived: remove the file
            if self.crash_safe and getattr(slot.output, "metric_buffer", None):
                self._shrink_file(slot)  # not yet: the output still collects for a larger upload
            else:
                self._save(slot)
        return failure

    async def _flush_output(self, slot: OutputSlot):
        """Before an output is closed: let it send what it has collected for a larger
        upload, and take over what it cannot send"""
        if not getattr(slot.output, "metric_buffer", None) or not hasattr(slot.output, "flush"):
            return
        error = "earlier metrics are still waiting"
        if not slot.backlog:
            try:
                await asyncio.wait_for(asyncio.get_running_loop().run_in_executor(slot.executor, slot.output.flush),
                                       min(self.output_timeout, 10.0))
                return
            except asyncio.TimeoutError:
                error = "timed out"
            except Exception as e:
                error = str(e) or repr(e)
        self._take_collected(slot, error)

    def _take_collected(self, slot: OutputSlot, error: str):
        """Take over what an output has collected for a larger upload but cannot send"""
        if not getattr(slot.output, "metric_buffer", None) or not hasattr(slot.output, "flush"):
            return
        collected, slot.output.metric_buffer = slot.output.metric_buffer, []
        logging.error(f"Output {slot.name} could not send {len(collected)} collected metrics: {error}")
        slot.backlog[:0] = collected  # they are older than what waits
        self._keep(slot, [])

    def _file(self, slot: OutputSlot) -> Path:
        return self.undelivered_path / f"{quote(slot.name, safe='')}.jsonl"

    def _load(self, slot: OutputSlot):
        """Continue with what an earlier run could not deliver. The file stays until all of
        it has arrived: after a crash some metrics are sent twice, but none are lost."""
        if not self.undelivered_path or not self._file(slot).exists():
            return
        try:
            # A crash can cut off the last line; what follows the last line break is dropped
            *lines, cut_off = self._file(slot).read_text(encoding="utf-8").split("\n")
            metrics = [Metric(*json.loads(line)) for line in lines]
        except (OSError, ValueError, TypeError) as e:
            aside = self._file(slot).with_suffix(f".unreadable-{int(time.time())}")
            logging.error(f"Output {slot.name}: cannot read the saved metrics, keeping them in {aside}: {e}")
            try:
                os.replace(self._file(slot), aside)  # or the next save would overwrite them
            except OSError as e:
                logging.error(f"Output {slot.name}: cannot rename {self._file(slot)}: {e}")
            return
        slot.saved, slot.saved_at, slot.in_file = True, time.monotonic(), len(metrics)
        logging.info(f"Output {slot.name}: {len(metrics)} undelivered metrics loaded, they are sent first")
        self._keep(slot, metrics)
        if cut_off:
            logging.warning(f"Output {slot.name}: the last saved metric was incomplete, skipped")
            self._save(slot)

    def _journal(self, slot: OutputSlot, metrics: List[Metric]):
        """With crash_safe: add metrics to the output's file before they are sent"""
        # ponytail: no fsync, so this survives a crash of the agent, but a power failure can
        # lose the last seconds; sync from a thread if that ever matters
        if not self.crash_safe:
            return
        try:
            with open(self._file(slot), "a", encoding="utf-8") as f:
                f.writelines(self._line(m) for m in metrics)
            slot.saved = True
            slot.in_file += len(metrics)
        except (OSError, ValueError, TypeError) as e:
            logging.error(f"Output {slot.name}: cannot save metrics to {self._file(slot)}: {e}")

    def _shrink_file(self, slot: OutputSlot):
        """With crash_safe everything is in the file already, but also what was delivered
        since: write it anew only when that is most of it"""
        waiting = len(slot.backlog) + len(getattr(slot.output, "metric_buffer", None) or [])
        if slot.in_file > 2 * waiting + self.MAX_MERGED_METRICS:
            self._save(slot)

    def _save(self, slot: OutputSlot) -> bool:
        """Put everything that waits for an output into its file, or remove the file if
        nothing does. Returns False if metrics are waiting and could not be saved."""
        waiting = slot.sending + slot.backlog + [m for batch, _ in slot.pending for m in batch]
        if self.crash_safe:  # also what the output collects for a larger upload
            waiting = list(getattr(slot.output, "metric_buffer", None) or []) + waiting
        if not self.undelivered_path:
            return not waiting
        path, slot.saved_at = self._file(slot), time.monotonic()
        try:
            if waiting:
                new = path.with_suffix(".tmp")  # never leave half a file behind
                with open(new, "w", encoding="utf-8") as f:
                    f.writelines(self._line(m) for m in waiting)
                os.replace(new, path)
            elif slot.saved:
                path.unlink(missing_ok=True)
            slot.saved, slot.in_file = bool(waiting), len(waiting)
            return True
        except (OSError, ValueError, TypeError) as e:
            logging.error(f"Output {slot.name}: cannot save undelivered metrics to {path}: {e}")
            return not waiting

    def _line(self, m: Metric) -> str:
        return json.dumps([m.name, m.tags, m.fields, m.timestamp], default=self._plain) + "\n"

    @staticmethod
    def _plain(value):
        """Field values that JSON does not know; numbers must stay numbers"""
        if isinstance(value, Decimal):
            return float(value)
        return value.item() if hasattr(value, "item") else str(value)  # item(): NumPy

    def save_undelivered(self):
        """Called as soon as the agent stops: the last attempts can take longer than
        Docker or Kubernetes wait before they kill it"""
        if self.undelivered_path:
            for slot in self._slots:
                self._save(slot)

    def _keep(self, slot: OutputSlot, metrics: List[Metric]):
        """Keep metrics for an output that is down, dropping the oldest beyond the limit"""
        slot.backlog.extend(metrics)
        excess = len(slot.backlog) - self.metric_buffer_limit
        stats = self.output_stats.get(slot.name)
        if excess > 0:
            del slot.backlog[:excess]
            if stats:
                if not stats.metrics_dropped:
                    logging.error(f"Output {slot.name} is down and {self.metric_buffer_limit} metrics are waiting: "
                                  f"dropping the oldest from now on")
                stats.metrics_dropped += excess
        # ponytail: writes the whole file on the event loop (10000 metrics: some 50 ms);
        # append to it from a thread if someone needs a much larger metric_buffer_limit
        if self.crash_safe:
            self._shrink_file(slot)
        elif self.undelivered_path and slot.backlog and time.monotonic() - slot.saved_at >= self.SAVE_INTERVAL:
            self._save(slot)

    async def _write_to_output(self, slot: OutputSlot, metrics: List[Metric], attempts: int):
        """Write with timeout and retry. Returns (metrics to send again later, error)"""
        name, stats = slot.name, self.output_stats.get(slot.name)
        attempts = max(1, attempts)
        error, bad_data = "", False
        for attempt in range(1, attempts + 1):
            start_time = time.time()
            try:
                # After a timeout the hung write still occupies this output's thread;
                # a retry queued behind it is cancelled if it times out too.
                await asyncio.wait_for(
                    asyncio.get_running_loop().run_in_executor(
                        slot.executor, self._write_copies, slot.output, metrics),
                    timeout=self.output_timeout)
                self._update_write_time(name, time.time() - start_time)
                if stats:
                    stats.metrics_delivered += len(metrics)
                return [], ""

            except asyncio.TimeoutError as e:
                self._update_write_time(name, time.time() - start_time)  # or a hung output looks fast
                error, bad_data = str(e) or f"timed out after {self.output_timeout}s", False
            except Exception as e:
                logging.debug(traceback.format_exc())
                error = str(e) or repr(e)
                bad_data = isinstance(e.__cause__ if isinstance(e, WriteError) else e, DATA_ERRORS)
                if isinstance(e, WriteError) and e.undelivered is not None:
                    if stats:
                        stats.metrics_delivered += max(0, len(metrics) - len(e.undelivered))
                    metrics = e.undelivered  # do not send the others twice

            logging.error(f"Output {name} failed (attempt {attempt}/{attempts}): {error}")
            if attempt < attempts:
                await asyncio.sleep(self.retry_delay * attempt)

        if bad_data:
            logging.error(f"Output {name} cannot handle {len(metrics)} metrics, dropping them: {error}")
            if stats:
                stats.metrics_dropped += len(metrics)
            return [], error
        return metrics, error

    @staticmethod
    def _write_copies(output: OutputPlugin, metrics: List[Metric]):
        """Shallow copies: outputs run in parallel on the same batch, and several
        reassign metric.fields (fielddrop/fieldpass). That must not leak."""
        output.write([copy.copy(m) for m in metrics])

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
        stats.last_error_message = hide_secrets(error_message)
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
        waiting = {slot.name: len(slot.backlog) for slot in self._slots}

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
                "last_error": stats.last_error_message,
                "metrics_delivered": stats.metrics_delivered,
                "metrics_waiting": waiting.get(name, 0),
                "metrics_dropped": stats.metrics_dropped
            } for name, stats in self.output_stats.items()}
        }

    async def close(self, timeout: float = 30.0):
        """Deliver what is on its way or waiting, for `timeout` seconds at most, and save the
        rest. Each output has the whole time: one that hangs takes none from the others."""
        logging.info("Closing AsyncOutputManager...")

        async def finish(slot):
            if slot.tasks:
                await asyncio.wait(slot.tasks)
            try:
                await asyncio.wait_for(self._send_backlog(slot, attempts=1), min(self.output_timeout, 10.0))
            except asyncio.TimeoutError:
                pass
            await self._flush_output(slot)

        async def last_try(slot):
            try:
                await asyncio.wait_for(finish(slot), timeout)
            except asyncio.TimeoutError:
                logging.warning(f"Output {slot.name} did not finish within {timeout:.0f}s")
                running = list(slot.tasks)
                for task in running:
                    task.cancel()  # puts its metrics back into the backlog
                await asyncio.gather(*running, return_exceptions=True)
                slot.backlog.extend(m for batch, _ in slot.pending for m in batch)
                slot.pending = []
                self._take_collected(slot, "timed out")
            if not self._save(slot):
                logging.error(f"Output {slot.name}: {len(slot.backlog)} metrics lost, not delivered before shutdown")
            elif slot.backlog:
                logging.warning(f"Output {slot.name}: {len(slot.backlog)} undelivered metrics saved for the next start")

        await asyncio.gather(*(last_try(s) for s in self._slots))

        # Whatever still runs is a hung write; see agent.cli() for how the program ends then
        for slot in self._slots:
            slot.executor.shutdown(wait=False, cancel_futures=True)

        logging.info("AsyncOutputManager closed")