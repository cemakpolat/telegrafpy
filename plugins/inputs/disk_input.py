from base import read_result, Metric, InputPlugin
import os
import socket
import sys
import psutil
import logging
from typing import Optional, List
from filter import Filter

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")


class DiskInputPlugin(InputPlugin):
    def __init__(self, interval: int = 30, mount_points: Optional[List[str]] = None,
                 namepass=None, namedrop=None, tagpass=None, tagdrop=None,
                 namespace: Optional[str] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.interval = interval
        self.mount_points = mount_points or ["/"]
        if sys.platform == "win32" and "/" in self.mount_points:  # Windows has no "/"
            self.mount_points = [*self.mount_points, os.environ.get("SystemDrive", "C:") + "\\"]
        self.filter = Filter(namepass, namedrop, tagpass, tagdrop)
        self.namespace = namespace
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

    def gather(self) -> list[Metric]:
        metrics, errors = [], []

        # all=True: in a container "/" is an overlay, which psutil does not count as a
        # physical disk. mount_points decides what is reported. The dict keeps the last
        # of several mounts on one path, the one that is visible.
        partitions = {p.mountpoint: p for p in psutil.disk_partitions(all=True)}.values()

        for partition in partitions:
            # Filter by mount points if specified
            if self.mount_points and partition.mountpoint not in self.mount_points:
                continue

            try:
                usage = psutil.disk_usage(partition.mountpoint)
                used, used_percent = usage.used, usage.percent
                if sys.platform == "darwin" and partition.fstype == "apfs":
                    # APFS volumes share their container's space: total and free are the
                    # container's, but used is this volume's alone. For "/" that is only
                    # the small system volume, which makes a full disk look empty.
                    used = usage.total - usage.free
                    used_percent = round(100 * used / usage.total, 1) if usage.total else 0.0

                metric = Metric(
                    name="disk",
                    tags={
                        "host": socket.gethostname(),
                        "path": partition.mountpoint,
                        "device": partition.device,
                        "fstype": partition.fstype
                    },
                    fields={
                        "total": usage.total,
                        "used": used,
                        "free": usage.free,
                        "used_percent": used_percent,
                    },
                )

                # Apply the filter
                if self.filter.filter_metric(metric):
                    metrics.append(metric)

            except PermissionError:
                logging.warning(f"Permission denied accessing disk: {partition.mountpoint}")
            except Exception as e:
                logging.error(f"Error gathering disk metrics for {partition.mountpoint}: {e}")
                errors.append(f"{partition.mountpoint}: {e}")

        return read_result(metrics, errors)
