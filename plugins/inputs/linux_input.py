# plugins/inputs/linux_input.py
"""Statistics of the Linux kernel. proc_path: set it to e.g. "/host/proc" to read those of
the host from inside a container."""
from pathlib import Path
from typing import List
from base import InputPlugin, Metric


class ConntrackInput(InputPlugin):
    """How full the table of tracked connections is; a full one makes the kernel drop packets"""

    def __init__(self, proc_path: str = "/proc"):
        self.folder = Path(proc_path, "sys/net/netfilter")

    def gather(self) -> List[Metric]:
        try:
            count, limit = (int((self.folder / f"nf_conntrack_{n}").read_text()) for n in ("count", "max"))
        except FileNotFoundError as e:
            raise RuntimeError(f"{e.filename} is missing: connection tracking is not active here") from e
        return [Metric("conntrack", {}, {"count": count, "max": limit,
                                         "used_percent": 100.0 * count / limit if limit else 0.0})]


class KernelInput(InputPlugin):
    """Context switches, interrupts and started processes since boot"""

    NAMES = {"ctxt": "context_switches", "intr": "interrupts", "btime": "boot_time", "processes": "processes_forked",
             "procs_running": "processes_running", "procs_blocked": "processes_blocked"}

    def __init__(self, proc_path: str = "/proc"):
        self.proc = Path(proc_path)

    def gather(self) -> List[Metric]:
        fields = {}
        for line in (self.proc / "stat").read_text().splitlines():
            name, *values = line.split()
            if name in self.NAMES:
                fields[self.NAMES[name]] = int(values[0])
        entropy = self.proc / "sys/kernel/random/entropy_avail"
        if entropy.exists():
            fields["entropy_available"] = int(entropy.read_text())
        return [Metric("kernel", {}, fields)]


class InterruptsInput(InputPlugin):
    """Interrupts since boot by source"""

    def __init__(self, per_cpu: bool = False, proc_path: str = "/proc"):
        """per_cpu: also one field for every CPU"""
        self.per_cpu, self.proc = per_cpu, Path(proc_path)

    def gather(self) -> List[Metric]:
        return [m for name, file in (("interrupts", "interrupts"), ("soft_interrupts", "softirqs"))
                for m in self._read(name, self.proc / file)]

    def _read(self, name: str, path: Path) -> List[Metric]:
        lines = path.read_text().splitlines()
        if not lines:  # some virtual machines have an empty table
            return []
        cpus = lines.pop(0).split()
        metrics = []
        for line in lines:
            irq, _, rest = line.partition(":")
            parts = rest.split()
            counts = []
            while parts and len(counts) < len(cpus) and parts[0].isdigit():  # ERR and MIS have one number
                counts.append(int(parts.pop(0)))
            if not counts:
                continue
            tags = {"irq": irq.strip()}
            if parts:
                tags["device"] = " ".join(parts)
            fields = {"total": sum(counts)}
            if self.per_cpu:
                fields.update(zip(cpus, counts))
            metrics.append(Metric(name, tags, fields))
        return metrics
