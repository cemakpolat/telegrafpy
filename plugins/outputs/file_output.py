# plugins/outputs/file_output.py
import json
import os
import re
import logging
import time
import shutil
from datetime import datetime
from pathlib import Path
from typing import Optional, List
from base import Metric, OutputPlugin

logger = logging.getLogger(__name__)


_SIZE_UNITS = {"": 1, "b": 1, "kb": 1024, "mb": 1024 ** 2, "gb": 1024 ** 3}
_TIME_UNITS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}


def _parse_quantity(value, units, what):
    """Accept a number or a string such as "10MB" / "1h" (as the example configs use)."""
    if value is None or isinstance(value, (int, float)):
        return value
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]*)\s*", str(value))
    if not match or match.group(2).lower() not in units:
        raise ValueError(f"Invalid {what}: {value!r}")
    return int(float(match.group(1)) * units[match.group(2).lower()])


class FileOutputPlugin(OutputPlugin):
    def __init__(self, file_path: str = None, path: str = None, **kwargs):
        # Support both 'file_path' and 'path' parameter names for compatibility
        if file_path:
            self.file_path = file_path
        elif path:
            self.file_path = path
        else:
            raise ValueError("Required parameter 'file_path' or 'path' missing for FileOutputPlugin")

        # Handle additional file rotation parameters from config
        self.rotation_interval = _parse_quantity(
            kwargs.get('rotation_interval'), _TIME_UNITS, 'rotation_interval')  # seconds, or "1h"
        self.rotation_max_size = _parse_quantity(
            kwargs.get('rotation_max_size'), _SIZE_UNITS, 'rotation_max_size')  # bytes, or "10MB"
        self.rotation_max_archives = kwargs.get('rotation_max_archives', 3)

        # Field filtering parameters
        self.namespace = kwargs.get('namespace')
        self.namedrop = kwargs.get('namedrop')
        self.fielddrop = kwargs.get('fielddrop')
        self.fieldpass = kwargs.get('fieldpass')

        # Rotation tracking
        self.last_rotation_time = time.time()
        self.file_created_time = None

        # Ensure directory exists
        file_path_obj = Path(self.file_path)
        file_path_obj.parent.mkdir(parents=True, exist_ok=True)

    def _apply_filters(self, metrics: List[Metric]) -> List[Metric]:
        """Apply namespace, namedrop, fielddrop, fieldpass filters"""
        filtered = []
        for metric in metrics:
            # namespace filter
            if self.namespace and not metric.name.startswith(self.namespace):
                continue

            # namedrop filter (exclude these metric names)
            if self.namedrop and metric.name in self.namedrop:
                continue

            # fielddrop filter (remove these fields)
            # (on a copy: the same Metric object is handed to every output)
            fields = metric.fields
            if self.fielddrop:
                fields = {k: v for k, v in fields.items() if k not in self.fielddrop}

            # fieldpass filter (keep only these fields)
            if self.fieldpass:
                fields = {k: v for k, v in fields.items() if k in self.fieldpass}

            # Skip metrics with no fields after filtering
            if fields:
                filtered.append(metric if fields is metric.fields
                                else Metric(metric.name, metric.tags, fields, metric.timestamp))

        return filtered

    def _should_rotate(self) -> bool:
        """Check if file should be rotated"""
        if not os.path.exists(self.file_path):
            return False

        # Check size-based rotation
        if self.rotation_max_size:
            try:
                file_size = os.path.getsize(self.file_path)
                if file_size >= self.rotation_max_size:
                    logger.info(f"File size {file_size} exceeds max size {self.rotation_max_size}, rotating")
                    return True
            except OSError as e:
                logger.error(f"Error checking file size: {e}")

        # Check time-based rotation
        if self.rotation_interval:
            current_time = time.time()
            time_since_rotation = current_time - self.last_rotation_time
            if time_since_rotation >= self.rotation_interval:
                logger.info(f"Time since last rotation {time_since_rotation}s exceeds interval {self.rotation_interval}s, rotating")
                return True

        return False

    def _rotate_file(self):
        """Rotate the log file"""
        if not os.path.exists(self.file_path):
            return

        try:
            # Generate timestamp for rotated file
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            base_path = Path(self.file_path)
            rotated_path = base_path.parent / f"{base_path.stem}_{timestamp}{base_path.suffix}"

            # Rename current file
            shutil.move(self.file_path, rotated_path)
            logger.info(f"Rotated file to {rotated_path}")

            # Clean up old archives
            self._cleanup_old_archives()

            # Update rotation time
            self.last_rotation_time = time.time()

        except Exception as e:
            logger.error(f"Error rotating file: {e}")

    def _cleanup_old_archives(self):
        """Remove old archived files beyond max_archives limit"""
        if not self.rotation_max_archives:
            return

        try:
            base_path = Path(self.file_path)
            parent_dir = base_path.parent
            base_name = base_path.stem
            extension = base_path.suffix

            # Find all rotated files
            pattern = f"{base_name}_*{extension}"
            rotated_files = sorted(
                parent_dir.glob(pattern),
                key=lambda p: p.stat().st_mtime,
                reverse=True
            )

            # Remove files beyond the limit
            for old_file in rotated_files[self.rotation_max_archives:]:
                try:
                    old_file.unlink()
                    logger.info(f"Removed old archive: {old_file}")
                except Exception as e:
                    logger.error(f"Error removing old archive {old_file}: {e}")

        except Exception as e:
            logger.error(f"Error cleaning up old archives: {e}")

    def _serialize_metric(self, metric: Metric) -> dict:
        """Serialize metric to dict with proper datetime handling"""
        return {
            "name": metric.name,
            "tags": metric.tags if hasattr(metric, 'tags') else {},
            "fields": metric.fields,
            "timestamp": getattr(metric.timestamp, 'isoformat', lambda: metric.timestamp)() if hasattr(metric, 'timestamp') and metric.timestamp else datetime.utcnow().isoformat()
        }

    def write(self, metrics: list[Metric]):
        try:
            # Apply filters
            filtered_metrics = self._apply_filters(metrics)

            if not filtered_metrics:
                return

            # Check if rotation is needed
            if self._should_rotate():
                self._rotate_file()

            # Convert metrics to JSON
            metrics_json = [self._serialize_metric(m) for m in filtered_metrics]

            # Write metrics to the file
            with open(self.file_path, "a") as f:
                for metric in metrics_json:
                    f.write(json.dumps(metric, default=str) + "\n")

            logger.debug(f"Successfully wrote {len(filtered_metrics)} metrics to {self.file_path}")

        except PermissionError as e:
            logger.error(f"Permission denied writing to file {self.file_path}: {e}")
        except IOError as e:
            logger.error(f"IO error writing metrics to file {self.file_path}: {e}")
        except Exception as e:
            logger.error(f"Unexpected error writing metrics to file {self.file_path}: {e}")

    def close(self):
        """Cleanup and final rotation if needed"""
        if self._should_rotate():
            self._rotate_file()

    def get_plugin_info(self):
        """Get plugin information for monitoring"""
        return {
            'plugin_type': 'file_output',
            'file_path': self.file_path,
            'rotation_interval': self.rotation_interval,
            'rotation_max_size': self.rotation_max_size,
            'rotation_max_archives': self.rotation_max_archives,
            'file_exists': os.path.exists(self.file_path) if self.file_path else False
        }