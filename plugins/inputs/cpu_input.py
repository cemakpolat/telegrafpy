from base import Metric, Processor
from base import InputPlugin
import socket
import psutil
import logging
from typing import Optional, List
from filter import Filter

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")


class CPUInputPlugin(InputPlugin):
    def __init__(self, interval: int = 5, namepass=None, namedrop=None, tagpass=None, tagdrop=None,
                 namespace: Optional[str] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.interval = interval
        self.filter = Filter(namepass, namedrop, tagpass, tagdrop)
        self.namespace = namespace
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

    def gather(self) -> list[Metric]:
        cpu_percent = psutil.cpu_percent(interval=1)
        cpu_count = psutil.cpu_count(logical=True)
        cpu_times = psutil.cpu_times()

        metric = Metric(
            name="cpu",
            tags={"host": socket.gethostname()},
            fields={
                "usage_percent": cpu_percent,
                "cpu_count": cpu_count,
                "user_time": cpu_times.user,
                "system_time": cpu_times.system,
                "idle_time": cpu_times.idle,
            },
        )

        # Apply the filter
        if self.filter.filter_metric(metric):
            return [metric]
        return []
