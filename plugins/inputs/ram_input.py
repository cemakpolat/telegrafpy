# plugins/inputs/ram_input.py
import socket
import psutil
from typing import Optional, List
from base import Metric, InputPlugin


class RAMInputPlugin(InputPlugin):
    def __init__(self,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

    def gather(self) -> list[Metric]:
        # Collect RAM usage metrics
        mem = psutil.virtual_memory()
        swap = psutil.swap_memory()

        # Create metrics
        metrics = [
            Metric(
                name="ram",
                tags={"host": socket.gethostname()},
                fields={
                    "total": mem.total,
                    "available": mem.available,
                    "used": mem.used,
                    "free": mem.free,
                    "percent": mem.percent,
                    "swap_total": swap.total,
                    "swap_used": swap.used,
                    "swap_free": swap.free,
                    "swap_percent": swap.percent,
                },
            )
        ]
        return metrics
