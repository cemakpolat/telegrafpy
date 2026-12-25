"""SQLite-backed episodic memory — persists incidents and their resolutions."""

import json
import logging
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

from extensions.agentic.observation.models import Incident, IncidentStatus

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
    id          TEXT PRIMARY KEY,
    timestamp   REAL NOT NULL,
    anomaly_type TEXT NOT NULL,
    severity    TEXT NOT NULL,
    severity_score REAL NOT NULL,
    plugin      TEXT NOT NULL,
    metric      TEXT NOT NULL,
    description TEXT NOT NULL,
    context     TEXT NOT NULL,   -- JSON blob
    status      TEXT NOT NULL,
    diagnosis   TEXT,
    resolution  TEXT,
    resolved_at REAL,
    tags        TEXT             -- JSON list
);
CREATE INDEX IF NOT EXISTS idx_plugin ON incidents(plugin);
CREATE INDEX IF NOT EXISTS idx_anomaly_type ON incidents(anomaly_type);
CREATE INDEX IF NOT EXISTS idx_timestamp ON incidents(timestamp);
"""


class EpisodicMemory:
    """
    Persistent store for every incident observed by the Monitoring Agent.

    Used by the Diagnosis Agent to find similar past incidents and retrieve
    known resolutions without having to call the LLM.
    """

    def __init__(self, db_path: str):
        import os
        os.makedirs(os.path.dirname(db_path) if os.path.dirname(db_path) else ".", exist_ok=True)
        self._db_path = db_path
        self._lock = threading.Lock()
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._db_path)
        try:
            conn.row_factory = sqlite3.Row
            with conn:  # commits or rolls back, but does not close
                yield conn
        finally:
            conn.close()  # Windows cannot delete the file while it is open

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    # ── Write ──────────────────────────────────────────────────────────────────

    def save(self, incident: Incident) -> None:
        row = (
            incident.id,
            incident.timestamp,
            incident.anomaly_type.value,
            incident.severity.value,
            incident.severity_score,
            incident.plugin,
            incident.metric,
            incident.description,
            json.dumps(incident.context),
            incident.status.value,
            incident.diagnosis,
            incident.resolution,
            incident.resolved_at,
            json.dumps(incident.tags),
        )
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """INSERT OR REPLACE INTO incidents
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    row,
                )
        logger.debug("EpisodicMemory saved incident %s", incident.id)

    def update_status(
        self,
        incident_id: str,
        status: IncidentStatus,
        diagnosis: Optional[str] = None,
        resolution: Optional[str] = None,
    ) -> None:
        """Texts left out keep their stored value. A resolved incident stays resolved."""
        resolved_at = time.time() if status == IncidentStatus.RESOLVED else None
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """UPDATE incidents SET
                         status = CASE WHEN status='resolved' THEN status ELSE ? END,
                         diagnosis = COALESCE(?, diagnosis),
                         resolution = COALESCE(?, resolution),
                         resolved_at = COALESCE(resolved_at, ?)
                       WHERE id=?""",
                    (status.value, diagnosis, resolution, resolved_at, incident_id),
                )

    # ── Query ──────────────────────────────────────────────────────────────────

    def find_similar(
        self,
        plugin: str,
        anomaly_type: str,
        limit: int = 5,
    ) -> List[Dict[str, Any]]:
        """Return resolved incidents with same plugin + anomaly type (most recent first)."""
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    """SELECT * FROM incidents
                       WHERE plugin=? AND anomaly_type=? AND status='resolved'
                       ORDER BY timestamp DESC LIMIT ?""",
                    (plugin, anomaly_type, limit),
                ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get(self, incident_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM incidents WHERE id=?", (incident_id,)
                ).fetchone()
        return self._row_to_dict(row) if row else None

    def list_open(self) -> List[Dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM incidents WHERE status NOT IN ('resolved','suppressed') ORDER BY timestamp DESC"
                ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def list_by_status(self, status: str) -> List[Dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM incidents WHERE status=? ORDER BY timestamp DESC", (status,)
                ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            with self._connect() as conn:
                total = conn.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
                resolved = conn.execute(
                    "SELECT COUNT(*) FROM incidents WHERE status='resolved'"
                ).fetchone()[0]
                open_count = conn.execute(
                    "SELECT COUNT(*) FROM incidents WHERE status NOT IN ('resolved','suppressed')"
                ).fetchone()[0]
        return {"total": total, "resolved": resolved, "open": open_count}

    def _row_to_dict(self, row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["context"] = json.loads(d["context"] or "{}")
        d["tags"] = json.loads(d["tags"] or "[]")
        return d
