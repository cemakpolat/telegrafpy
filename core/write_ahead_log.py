"""Write-ahead log (WAL) — persistent queue for metrics before the buffer.

Metrics are persisted to SQLite before being added to the in-memory buffer.
On restart, undelivered metrics from the WAL are recovered and re-queued.

This prevents data loss if telegrafpy crashes before flushing metrics to outputs.
"""

import json
import logging
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from base import Metric

logger = logging.getLogger(__name__)


@dataclass
class WalEntry:
    """A single write-ahead log entry."""
    id: int
    metric_json: str


class WriteAheadLog:
    """Persistent queue for metrics using SQLite."""

    def __init__(self, db_path: str = "./data/wal.db"):
        self.db_path = db_path
        self._lock = threading.RLock()
        self._init_db()

    def _init_db(self) -> None:
        """Initialize the WAL database if it doesn't exist."""
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS wal_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                metric_json TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()
        conn.close()
        logger.debug(f"Write-ahead log initialized at {self.db_path}")

    def append(self, metric: Metric) -> int:
        """Append a metric to the WAL. Returns the entry ID."""
        metric_json = json.dumps(
            {
                "name": metric.name,
                "tags": metric.tags,
                "fields": metric.fields,
                "timestamp": metric.timestamp,
            }
        )
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("INSERT INTO wal_entries (metric_json) VALUES (?)", (metric_json,))
            entry_id = cursor.lastrowid
            conn.commit()
            conn.close()
        return entry_id

    def remove(self, entry_id: int) -> None:
        """Remove an entry from the WAL (after successful output)."""
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("DELETE FROM wal_entries WHERE id = ?", (entry_id,))
            conn.commit()
            conn.close()

    def remove_batch(self, entry_ids: List[int]) -> None:
        """Remove multiple entries (after batch output success)."""
        if not entry_ids:
            return
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            placeholders = ",".join("?" * len(entry_ids))
            cursor.execute(f"DELETE FROM wal_entries WHERE id IN ({placeholders})", entry_ids)
            conn.commit()
            conn.close()

    def recover_all(self) -> List[WalEntry]:
        """Recover all entries from the WAL (called on startup)."""
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("SELECT id, metric_json FROM wal_entries ORDER BY id ASC")
            rows = cursor.fetchall()
            conn.close()

        entries = [WalEntry(id=row[0], metric_json=row[1]) for row in rows]
        if entries:
            logger.info(f"Recovered {len(entries)} metrics from WAL")
        return entries

    def metric_from_entry(self, entry: WalEntry) -> Metric:
        """Convert a WAL entry back to a Metric object."""
        data = json.loads(entry.metric_json)
        return Metric(
            name=data["name"],
            tags=data["tags"],
            fields=data["fields"],
            timestamp=data.get("timestamp"),
        )

    def stats(self) -> dict:
        """Return statistics about the WAL (for monitoring)."""
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM wal_entries")
            count = cursor.fetchone()[0]
            conn.close()
        return {"pending_metrics": count}

    def clear(self) -> None:
        """Clear all entries (for testing)."""
        with self._lock:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("DELETE FROM wal_entries")
            conn.commit()
            conn.close()
