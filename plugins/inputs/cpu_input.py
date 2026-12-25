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
                 fieldpass: Optional[List[str]] = None,
                 percpu: bool = False, totalcpu: bool = True,
                 collect_cpu_time: bool = True, report_active: bool = False):
        self.interval = interval
        self.percpu = percpu
        self.totalcpu = totalcpu
        self.collect_cpu_time = collect_cpu_time
        self.report_active = report_active
        self._last = self._snapshot()  # baseline, so gather() never has to block
        self.filter = Filter(namepass, namedrop, tagpass, tagdrop)
        self.namespace = namespace
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

    def _snapshot(self) -> dict:
        """Raw time counters keyed by the Telegraf cpu tag value."""
        snap = {}
        if self.totalcpu:
            snap["cpu-total"] = psutil.cpu_times()
        if self.percpu:
            for i, times in enumerate(psutil.cpu_times(percpu=True)):
                snap[f"cpu{i}"] = times
        return snap

    @staticmethod
    def _total(times) -> float:
        # Linux counts guest time inside user/nice already (same correction psutil makes)
        return sum(times) - getattr(times, "guest", 0) - getattr(times, "guest_nice", 0)

    def gather(self) -> list[Metric]:
        # Usage is the delta since the previous gather (or the constructor), computed
        # here instead of psutil.cpu_percent(): that one blocks or keeps per-thread state.
        now = self._snapshot()
        last, self._last = self._last, now
        host = socket.gethostname()

        metrics = []
        for cpu, times in now.items():
            prev = last.get(cpu, times)
            total = self._total(times) - self._total(prev)
            idle = times.idle - prev.idle
            iowait = getattr(times, "iowait", 0) - getattr(prev, "iowait", 0)

            def pct(busy):
                return round(min(100.0, max(0.0, 100.0 * busy / total)), 1) if total > 0 else 0.0

            fields = {"usage_percent": pct(total - idle - iowait)}
            if cpu == "cpu-total":
                fields["cpu_count"] = psutil.cpu_count(logical=True)
            if self.collect_cpu_time:
                fields["user_time"] = times.user
                fields["system_time"] = times.system
                fields["idle_time"] = times.idle
                if self.report_active:
                    fields["active_time"] = self._total(times) - times.idle
            if self.report_active:
                fields["usage_active"] = pct(total - idle)

            metric = Metric(name="cpu", tags={"host": host, "cpu": cpu}, fields=fields)
            if self.filter.filter_metric(metric):
                metrics.append(metric)
        return metrics
