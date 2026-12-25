"""Append-only JSONL audit log — every agent action is recorded here."""

import json
import logging
import os
import threading
import time
from typing import Any, Dict, Optional

from extensions.agentic.security.sanitizer import sanitizer

logger = logging.getLogger(__name__)


class AuditLog:
    """
    Thread-safe append-only log of every tool invocation made by any agent.

    Each line is a JSON object:
    {
        "ts": 1718000000.0,
        "agent": "DiagnosisAgent",
        "tool": "query_metrics",
        "args": {...},
        "result": {...},
        "duration_ms": 42.1,
        "incident_id": "abc-123"   # optional correlation
    }
    """

    def __init__(self, path: str):
        self._path = path
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(path) if os.path.dirname(path) else ".", exist_ok=True)

    def record(
        self,
        agent: str,
        tool: str,
        args: Dict[str, Any],
        result: Any,
        duration_ms: float = 0.0,
        incident_id: Optional[str] = None,
        dry_run: bool = False,
    ) -> None:
        entry = {
            "ts": time.time(),
            "agent": agent,
            "tool": tool,
            "args": sanitizer.sanitize(args),
            "result": sanitizer.sanitize(self._safe_serialize(result)),
            "duration_ms": round(duration_ms, 2),
            "dry_run": dry_run,
        }
        if incident_id:
            entry["incident_id"] = incident_id

        line = json.dumps(entry)
        with self._lock:
            try:
                with open(self._path, "a") as fh:
                    fh.write(line + "\n")
            except Exception:
                logger.exception("Failed to write audit log entry")

    def _safe_serialize(self, value: Any) -> Any:
        if isinstance(value, (str, int, float, bool, type(None))):
            return value
        if isinstance(value, dict):
            return {k: self._safe_serialize(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self._safe_serialize(v) for v in value]
        return str(value)

    def tail(self, n: int = 20) -> list:
        """Return last n entries as parsed dicts (for debugging)."""
        try:
            with open(self._path) as fh:
                lines = fh.readlines()
            return [json.loads(l) for l in lines[-n:] if l.strip()]
        except FileNotFoundError:
            return []
