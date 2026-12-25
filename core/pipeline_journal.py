"""What [output_manager] crash_safe keeps on disk of the metrics between inputs and outputs.

Incoming metrics are appended to a file. Every few seconds a checkpoint stores what processors
and aggregators hold in their open windows, together with the metrics still in the buffer, and
a new file is started. After a crash the agent restores the checkpoint and sends the metrics of
that file through the pipeline again: some arrive twice, none are lost."""
import hashlib
import io
import json
import logging
import os
import pickle
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from base import Metric

# Where the plugins keep metrics and earlier values
WINDOWS = ("metrics_buffer", "metric_windows", "windows", "session_state", "active_windows")
STATE = WINDOWS + ("_next_flush", "previous_values", "reset_counts", "ema_state")
SAFE_CLASSES = {("base", "Metric"), ("collections", "defaultdict"), ("collections", "deque"), ("builtins", "int"),
                ("builtins", "list"), ("builtins", "dict"), ("builtins", "float"), ("builtins", "set"),
                ("extensions.streaming.base", "StreamWindow"), ("extensions.streaming.base", "WindowType"),
                ("decimal", "Decimal"), ("datetime", "datetime"), ("numpy", "dtype"),
                ("numpy._core.multiarray", "scalar"), ("numpy.core.multiarray", "scalar")}


class _Unpickler(pickle.Unpickler):
    """Plain pickle would run any code that someone puts into the file"""

    def find_class(self, module, name):
        if (module, name) not in SAFE_CLASSES:
            raise pickle.UnpicklingError(f"unexpected content: {module}.{name}")
        return super().find_class(module, name)


def fingerprint(config: Dict[str, Any]) -> str:
    """Tells whether settings changed, without storing them: they can hold secrets"""
    return hashlib.sha256(repr(sorted(config.items())).encode()).hexdigest()


class PipelineJournal:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self._checkpoint = self.folder / "checkpoint"
        self._lock = threading.Lock()  # nothing may enter the buffer while a checkpoint is made
        self._number, self._file = 0, None
        self._next = 0.0

    def _incoming(self, number: int) -> Path:
        return self.folder / f"incoming-{number}.jsonl"

    def add(self, metrics: List[Metric], line: Callable[[Metric], str], put: Callable[[], int]) -> int:
        """Write metrics down, then put them into the buffer"""
        with self._lock:
            if self._file:
                try:
                    self._file.writelines([line(m) for m in metrics])
                    self._file.flush()  # to the system: survives a crash of the agent, not a power failure
                except (OSError, ValueError, TypeError) as e:
                    logging.error(f"Cannot save incoming metrics in {self.folder}: {e}")
            return put()

    def due(self) -> bool:
        return time.monotonic() >= self._next

    def pause(self):
        self._next = float("inf")

    def retry_later(self):
        self._next = time.monotonic() + 10

    def checkpoint(self, state: Dict[str, Tuple[str, Dict[str, Any]]], waiting: Callable[[], List[Metric]]):
        """state: {plugin: (fingerprint, attributes)}. waiting: what is in the buffer now"""
        windows = any(attributes.get(name) for _, attributes in state.values() for name in WINDOWS)
        # Large windows take a while to write, and less often means more is sent twice after a crash
        self._next = time.monotonic() + (10.0 if windows else 1.0)
        plugins = pickle.dumps(state)
        with self._lock:
            number = self._number + 1
            file = open(self._incoming(number), "w", encoding="utf-8")
            try:
                new = self._checkpoint.with_suffix(".tmp")
                new.write_bytes(pickle.dumps((number, plugins, waiting())))
                os.replace(new, self._checkpoint)  # from here on the new file counts
            except BaseException:
                file.close()
                raise
            if self._file:
                self._file.close()
            self._number, self._file = number, file
        self._remove_incoming(keep=number)

    def _remove_incoming(self, keep: Optional[int] = None):
        for path in self.folder.glob("incoming-*.jsonl"):
            if keep is None or path != self._incoming(keep):
                path.unlink(missing_ok=True)

    def load(self) -> Tuple[Dict[str, Tuple[str, Dict[str, Any]]], List[Metric]]:
        """What a crashed run left behind: the state of the plugins, and metrics to process"""
        if not self._checkpoint.exists():
            return {}, []
        state: Dict[str, Tuple[str, Dict[str, Any]]] = {}
        metrics: List[Metric] = []
        number: Optional[int] = None
        try:
            with open(self._checkpoint, "rb") as f:
                number, plugins, metrics = _Unpickler(f).load()
            state = _Unpickler(io.BytesIO(plugins)).load()
        except Exception as e:
            aside = self._checkpoint.with_suffix(f".unreadable-{int(time.time())}")
            logging.error(f"Cannot read the saved windows, keeping them in {aside}: {e}")
            os.replace(self._checkpoint, aside)
        # One file, or if the checkpoint does not say which, all there are. A crash can cut off the last line
        for path in sorted(self.folder.glob("incoming-*.jsonl")):
            if number is not None and path != self._incoming(number):
                continue
            for text in path.read_text(encoding="utf-8", errors="replace").split("\n")[:-1]:
                try:
                    metrics.append(Metric(*json.loads(text)))
                except (ValueError, TypeError) as e:
                    logging.error(f"Skipped a damaged line in {path}: {e}")
        # Start with a number that is not in use: these files are needed until the next checkpoint
        self._number = max([int(p.stem.split("-")[1]) for p in self.folder.glob("incoming-*.jsonl")] + [number or 0])
        return state, metrics

    def clear(self):
        """After a clean stop: everything is delivered, or kept by its output"""
        with self._lock:
            if self._file:
                self._file.close()
                self._file = None
            self._checkpoint.unlink(missing_ok=True)
        self._remove_incoming()
