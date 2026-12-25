# plugins/inputs/ping_input.py
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import List
from base import InputPlugin, Metric, read_result


class PingInput(InputPlugin):
    """Packet loss and response times of hosts, measured with the system's ping program"""

    def __init__(self, urls: List[str], count: int = 1, timeout: float = 1.0):
        """urls: host names or addresses. timeout: seconds to wait for each answer"""
        if sys.platform == "win32":
            raise ValueError("ping: Windows is not supported")
        if any(not host or host.startswith("-") for host in urls):
            raise ValueError("ping: a host cannot be empty or start with '-'")
        self.urls, self.count, self.timeout = urls, max(1, int(count)), timeout

    def gather(self) -> List[Metric]:
        metrics, errors = [], []
        with ThreadPoolExecutor(max_workers=32) as pool:
            for host, job in [(host, pool.submit(self._ping, host)) for host in self.urls]:
                try:
                    metrics.append(job.result())
                except Exception as e:
                    errors.append(f"ping {host}: {e}")
        return read_result(metrics, errors)

    def _ping(self, host: str) -> Metric:
        # -W: milliseconds on macOS, whole seconds elsewhere
        wait = int(self.timeout * 1000) if sys.platform == "darwin" else max(1, round(self.timeout))
        done = subprocess.run(["ping", "-n", "-c", str(self.count), "-W", str(wait), host], capture_output=True,
                              text=True, timeout=self.count * (1 + max(1, self.timeout)) + 10,
                              env={**os.environ, "LC_ALL": "C"})
        return Metric("ping", {"url": host}, self.parse(done.stdout, done.stderr))

    @staticmethod
    def parse(output: str, problem: str = "") -> dict:
        packets = re.search(r"(\d+) packets transmitted, (\d+) (?:packets )?received", output)
        if not packets:  # unknown host, no permission, ...
            raise RuntimeError((problem or output).strip() or "no answer from the ping program")
        sent, received = map(int, packets.groups())
        fields = {"packets_transmitted": sent, "packets_received": received,
                  "percent_packet_loss": 100.0 * (sent - received) / sent if sent else 100.0}
        times = re.search(r"min/avg/max\S* = ([\d.]+)/([\d.]+)/([\d.]+)", output)
        if times:
            fields.update(zip(("minimum_response_ms", "average_response_ms", "maximum_response_ms"),
                              map(float, times.groups())))
        return fields
