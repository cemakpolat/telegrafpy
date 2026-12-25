"""
JSON structured log formatter with correlation ID support.
"""

import json
import logging
import traceback
from datetime import datetime, timezone
from typing import Optional


class JsonFormatter(logging.Formatter):
    """Emit each log record as a single JSON line."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat()
        entry = {
            "ts": ts,
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "correlation_id": getattr(record, "correlation_id", None),
            "agent": getattr(record, "agent", None),
        }
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def get_logger(name: str, correlation_id: str = "") -> logging.LoggerAdapter:
    """Return a LoggerAdapter that injects correlation_id and agent into every record."""
    base = logging.getLogger(name)
    return logging.LoggerAdapter(base, {"correlation_id": correlation_id, "agent": name})


def configure_json_logging(level: str = "INFO") -> None:
    """
    Replace the root handler's formatter with JsonFormatter.
    Idempotent — no-ops if a JsonFormatter is already installed.
    """
    root = logging.getLogger()
    for handler in root.handlers:
        if isinstance(handler.formatter, JsonFormatter):
            return
    formatter = JsonFormatter()
    if root.handlers:
        root.handlers[0].setFormatter(formatter)
    else:
        handler = logging.StreamHandler()
        handler.setFormatter(formatter)
        root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
