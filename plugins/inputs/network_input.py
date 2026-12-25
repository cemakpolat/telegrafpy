# plugins/inputs/network_input.py
import socket
from fnmatch import fnmatch
import psutil
from typing import Optional, List
from base import Metric, InputPlugin

class NetworkInputPlugin(InputPlugin):
    def __init__(self,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 interfaces: Optional[List[str]] = None):
        self.interfaces = interfaces  # names or globs; unset = one aggregate metric
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

    def gather(self) -> list[Metric]:
        host = socket.gethostname()
        if self.interfaces:
            counters = {
                (("host", host), ("interface", nic)): io
                for nic, io in psutil.net_io_counters(pernic=True).items()
                if any(fnmatch(nic, pattern) for pattern in self.interfaces)
            }
        else:
            counters = {(("host", host),): psutil.net_io_counters()}

        return [
            Metric(
                name="network",
                tags=dict(tags),
                fields={
                    "bytes_sent": net_io.bytes_sent,
                    "bytes_recv": net_io.bytes_recv,
                    "packets_sent": net_io.packets_sent,
                    "packets_recv": net_io.packets_recv,
                    "errin": net_io.errin,
                    "errout": net_io.errout,
                    "dropin": net_io.dropin,
                    "dropout": net_io.dropout,
                },
            )
            for tags, net_io in counters.items()
        ]
