from base import Metric, InputPlugin
import socket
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
        self.filter = Filter(namepass, namedrop, tagpass, tagdrop)
        self.namespace = namespace
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

    def gather(self) -> list[Metric]:
        metrics = []

        # Get all disk partitions
        partitions = psutil.disk_partitions()

        for partition in partitions:
            # Filter by mount points if specified
            if self.mount_points and partition.mountpoint not in self.mount_points:
                continue

            try:
                usage = psutil.disk_usage(partition.mountpoint)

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
                        "used": usage.used,
                        "free": usage.free,
                        "used_percent": usage.percent,
                    },
                )

                # Apply the filter
                if self.filter.filter_metric(metric):
                    metrics.append(metric)

            except PermissionError:
                logging.warning(f"Permission denied accessing disk: {partition.mountpoint}")
            except Exception as e:
                logging.error(f"Error gathering disk metrics for {partition.mountpoint}: {e}")

        return metrics
