# plugins/inputs/logs_input.py
"""
System Logs Input Plugin
Monitors systemd journal or syslog files and extracts metrics
"""

import logging
import os
import re
import threading
import time
from typing import Optional, List, Dict, Any
from base import Metric, InputPlugin

logger = logging.getLogger(__name__)


class LogsInput(InputPlugin):
    """
    System logs monitoring plugin.

    Features:
    - Systemd journal monitoring (journalctl)
    - Syslog file monitoring
    - Log severity level tracking (ERROR, WARN, INFO)
    - Application name extraction
    - Message length metrics
    - Cursor-based reading to avoid re-processing
    - Thread-safe operation
    """

    # Severity level patterns
    SEVERITY_PATTERNS = {
        'ERROR': re.compile(r'\bERROR\b', re.IGNORECASE),
        'WARN': re.compile(r'\b(WARN|WARNING)\b', re.IGNORECASE),
        'INFO': re.compile(r'\bINFO\b', re.IGNORECASE),
    }

    def __init__(self,
                 log_source: str = "journald",  # "journald" or "syslog"
                 syslog_path: str = "/var/log/syslog",
                 journald_unit: Optional[str] = None,
                 follow: bool = True,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        """
        Initialize logs input plugin.

        Args:
            log_source: "journald" (systemd) or "syslog" for syslog file
            syslog_path: Path to syslog file if using syslog
            journald_unit: Optional specific systemd unit to monitor
            follow: Whether to follow new log entries
            namespace: Optional namespace for metrics
            namedrop: Optional name drop filter
            fielddrop: Optional field drop filter
            fieldpass: Optional field pass filter
        """
        self.log_source = log_source
        self.syslog_path = syslog_path
        self.journald_unit = journald_unit
        self.follow = follow
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        # State tracking
        self._lock = threading.RLock()
        self._cursor = None  # For journald cursor-based reading
        self._syslog_position = 0  # Byte position for syslog file
        self._severity_counts = {'ERROR': 0, 'WARN': 0, 'INFO': 0}
        self._app_counts: Dict[str, int] = {}
        self._last_read = {}

        # Validate log source
        if self.log_source not in ("journald", "syslog"):
            raise ValueError(f"Invalid log_source: {self.log_source}. Must be 'journald' or 'syslog'")

        if self.log_source == "syslog" and not os.path.exists(syslog_path):
            logger.warning(f"Syslog file not found: {syslog_path}")

        logger.info(f"LogsInput initialized with source={log_source}")

    def _parse_severity(self, message: str) -> Optional[str]:
        """Detect log severity level from message."""
        for severity, pattern in self.SEVERITY_PATTERNS.items():
            if pattern.search(message):
                return severity
        return None

    def _extract_app_name(self, message: str) -> str:
        """Extract application name from log message."""
        # Try common patterns: "app_name:" or "[app_name]"
        match = re.match(r'^([^\s\[\]:]+)(?:\[[\d]+\])?:', message)
        if match:
            return match.group(1)

        match = re.match(r'^\[([^\]]+)\]', message)
        if match:
            return match.group(1)

        return "unknown"

    def _gather_journald(self) -> List[Metric]:
        """Gather metrics from systemd journal."""
        metrics = []

        try:
            import subprocess

            # Build journalctl command
            # --show-cursor appends a "-- cursor: <cursor>" line we resume from next time
            cmd = ["journalctl", "--output=short-precise", "--no-pager", "--show-cursor"]

            if self.journald_unit:
                cmd.extend(["-u", self.journald_unit])

            # Start from cursor if available
            if self._cursor:
                cmd.extend(["--after-cursor", self._cursor])
            else:
                # Start from recent entries
                cmd.extend(["-n", "100"])

            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)

            if result.returncode != 0:
                logger.error(f"journalctl failed: {result.stderr}")
                return metrics

            # Parse output
            lines = result.stdout.strip().split('\n')
            for line in lines:
                if not line.strip():
                    continue

                # Remember where we stopped so the next gather only sees new entries
                if line.startswith("-- cursor: "):
                    self._cursor = line[len("-- cursor: "):].strip()
                    continue

                severity = self._parse_severity(line)
                app_name = self._extract_app_name(line)
                msg_len = len(line)

                if severity:
                    self._severity_counts[severity] += 1
                    self._app_counts[app_name] = self._app_counts.get(app_name, 0) + 1

            # Create aggregated metrics
            if any(self._severity_counts.values()):
                metric = Metric(
                    name="log_events",
                    tags={"source": "journald", "unit": self.journald_unit or "all"},
                    fields={
                        "error_count": self._severity_counts['ERROR'],
                        "warning_count": self._severity_counts['WARN'],
                        "info_count": self._severity_counts['INFO'],
                        "total_events": sum(self._severity_counts.values()),
                    },
                )
                metrics.append(metric)

                # Reset counts for next interval
                self._severity_counts = {'ERROR': 0, 'WARN': 0, 'INFO': 0}

        except ImportError:
            logger.warning("subprocess module not available for journalctl")
        except subprocess.TimeoutExpired:
            logger.error("journalctl command timed out")
        except FileNotFoundError:
            logger.warning("journalctl not found (systemd not available?)")
        except Exception as e:
            logger.error(f"Error gathering journald metrics: {e}")

        return metrics

    def _gather_syslog(self) -> List[Metric]:
        """Gather metrics from syslog file."""
        metrics = []

        try:
            if not os.path.exists(self.syslog_path):
                logger.warning(f"Syslog file not found: {self.syslog_path}")
                return metrics

            # File was rotated/truncated: start again from the top
            if os.path.getsize(self.syslog_path) < self._syslog_position:
                self._syslog_position = 0

            with open(self.syslog_path, 'r') as f:
                # Seek to last position
                f.seek(self._syslog_position)

                for line in f:
                    line = line.strip()
                    if not line:
                        continue

                    severity = self._parse_severity(line)
                    app_name = self._extract_app_name(line)
                    msg_len = len(line)

                    if severity:
                        self._severity_counts[severity] += 1

                    self._app_counts[app_name] = self._app_counts.get(app_name, 0) + 1

                # Save new position
                self._syslog_position = f.tell()

            # Create aggregated metrics
            if any(self._severity_counts.values()):
                metric = Metric(
                    name="log_events",
                    tags={"source": "syslog", "file": os.path.basename(self.syslog_path)},
                    fields={
                        "error_count": self._severity_counts['ERROR'],
                        "warning_count": self._severity_counts['WARN'],
                        "info_count": self._severity_counts['INFO'],
                        "total_events": sum(self._severity_counts.values()),
                    },
                )
                metrics.append(metric)

                # Reset counts for next interval
                self._severity_counts = {'ERROR': 0, 'WARN': 0, 'INFO': 0}

        except IOError as e:
            logger.error(f"Error reading syslog file {self.syslog_path}: {e}")
        except Exception as e:
            logger.error(f"Error gathering syslog metrics: {e}")

        return metrics

    def gather(self) -> List[Metric]:
        """Gather log metrics."""
        with self._lock:
            if self.log_source == "journald":
                return self._gather_journald()
            else:
                return self._gather_syslog()
