# plugins/inputs/process_input.py
"""
Process Monitoring Input Plugin
Monitors specific processes and collects resource usage metrics
"""

import logging
import threading
from typing import Optional, List, Dict, Any
from base import Metric, InputPlugin

logger = logging.getLogger(__name__)


class ProcessInput(InputPlugin):
    """
    Process monitoring plugin.

    Features:
    - Monitor specific processes by name
    - Collect CPU and memory usage
    - Track thread count and process state
    - Per-process metrics
    - Uses psutil with fallback to /proc parsing
    - Thread-safe operation
    """

    def __init__(self,
                 processes: Optional[List[str]] = None,
                 include_children: bool = False,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        """
        Initialize process input plugin.

        Args:
            processes: List of process names to monitor (e.g., ["python", "redis-server"])
            include_children: Whether to include child processes in metrics
            namespace: Optional namespace for metrics
            namedrop: Optional name drop filter
            fielddrop: Optional field drop filter
            fieldpass: Optional field pass filter
        """
        self.processes = processes or []
        self.include_children = include_children
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass
        self._lock = threading.RLock()

        # Try to import psutil
        try:
            import psutil
            self._psutil = psutil
            self._use_psutil = True
            logger.info("ProcessInput using psutil for process monitoring")
        except ImportError:
            self._use_psutil = False
            logger.warning("psutil not available, will attempt /proc parsing on Linux")

        if not self.processes:
            logger.warning("No processes configured for monitoring")

    def _gather_with_psutil(self) -> List[Metric]:
        """Gather process metrics using psutil."""
        metrics = []

        try:
            for proc_name in self.processes:
                matching_procs = []

                # Find processes matching the name
                for proc in self._psutil.process_iter(['pid', 'name', 'status']):
                    try:
                        if proc.name() == proc_name or proc_name in proc.name():
                            matching_procs.append(proc)
                    except (self._psutil.NoSuchProcess, self._psutil.AccessDenied):
                        continue

                for proc in matching_procs:
                    try:
                        pid = proc.pid
                        name = proc.name()

                        # Get metrics
                        try:
                            cpu_percent = proc.cpu_percent(interval=0.1)
                        except (self._psutil.NoSuchProcess, self._psutil.AccessDenied):
                            cpu_percent = 0

                        try:
                            mem_info = proc.memory_info()
                            memory_mb = mem_info.rss / 1024 / 1024
                            memory_percent = proc.memory_percent()
                        except (self._psutil.NoSuchProcess, self._psutil.AccessDenied):
                            memory_mb = 0
                            memory_percent = 0

                        try:
                            num_threads = proc.num_threads()
                        except (self._psutil.NoSuchProcess, self._psutil.AccessDenied):
                            num_threads = 0

                        try:
                            status = proc.status()
                        except (self._psutil.NoSuchProcess, self._psutil.AccessDenied):
                            status = "unknown"

                        # If configured, include child processes
                        children_count = 0
                        children_memory_mb = 0
                        if self.include_children:
                            try:
                                children = proc.children(recursive=True)
                                children_count = len(children)
                                for child in children:
                                    try:
                                        child_mem = child.memory_info()
                                        children_memory_mb += child_mem.rss / 1024 / 1024
                                    except (self._psutil.NoSuchProcess, self._psutil.AccessDenied):
                                        continue
                            except (self._psutil.NoSuchProcess, self._psutil.AccessDenied):
                                pass

                        fields = {
                            'cpu_percent': cpu_percent,
                            'memory_mb': memory_mb,
                            'memory_percent': memory_percent,
                            'num_threads': num_threads,
                        }

                        if self.include_children:
                            fields['children_count'] = children_count
                            fields['children_memory_mb'] = children_memory_mb

                        metric = Metric(
                            name="process_metrics",
                            tags={
                                "process_name": name,
                                "pid": str(pid),
                                "status": status,
                            },
                            fields=fields,
                        )
                        metrics.append(metric)

                    except Exception as e:
                        logger.debug(f"Error collecting metrics for process {proc_name}: {e}")
                        continue

        except Exception as e:
            logger.error(f"Error gathering process metrics with psutil: {e}")

        return metrics

    def _gather_with_proc(self) -> List[Metric]:
        """Gather process metrics using /proc filesystem (Linux fallback)."""
        metrics = []

        try:
            import os
            import glob

            for proc_name in self.processes:
                # Find PIDs matching process name
                matching_pids = []

                for pid_dir in glob.glob('/proc/[0-9]*'):
                    try:
                        with open(os.path.join(pid_dir, 'comm'), 'r') as f:
                            comm = f.read().strip()
                            if comm == proc_name or proc_name in comm:
                                matching_pids.append(int(os.path.basename(pid_dir)))
                    except (IOError, OSError):
                        continue

                for pid in matching_pids:
                    try:
                        # Read /proc/[pid]/stat
                        with open(f'/proc/{pid}/stat', 'r') as f:
                            stat_data = f.read().strip().split()
                            # Fields: pid, comm, state, ppid, ...
                            name = stat_data[1].strip('()')
                            status = stat_data[2]
                            utime = int(stat_data[13])
                            stime = int(stat_data[14])
                            num_threads = int(stat_data[17])

                        # Read /proc/[pid]/status for memory
                        memory_mb = 0
                        with open(f'/proc/{pid}/status', 'r') as f:
                            for line in f:
                                if line.startswith('VmRSS:'):
                                    # VmRSS is in KB
                                    memory_kb = int(line.split()[1])
                                    memory_mb = memory_kb / 1024
                                    break

                        fields = {
                            'cpu_time_user': utime,
                            'cpu_time_system': stime,
                            'memory_mb': memory_mb,
                            'num_threads': num_threads,
                        }

                        metric = Metric(
                            name="process_metrics",
                            tags={
                                "process_name": name,
                                "pid": str(pid),
                                "status": status,
                            },
                            fields=fields,
                        )
                        metrics.append(metric)

                    except (IOError, OSError, ValueError, IndexError) as e:
                        logger.debug(f"Error reading /proc/{pid}: {e}")
                        continue

        except Exception as e:
            logger.error(f"Error gathering process metrics with /proc: {e}")

        return metrics

    def gather(self) -> List[Metric]:
        """Gather process metrics."""
        with self._lock:
            if self._use_psutil:
                return self._gather_with_psutil()
            else:
                return self._gather_with_proc()
