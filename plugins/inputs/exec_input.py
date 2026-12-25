"""Runs programs and reads metrics from what they print"""
import os
import shlex
import signal
import subprocess
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

from base import InputPlugin, Metric, read_result
from plugins.parsers import FORMATS, parse


class ExecInput(InputPlugin):
    def __init__(self, commands: List[str], data_format: str = "influx", timeout: float = 10.0,
                 metric_name: str = "exec", working_dir: Optional[str] = None,
                 environment: Optional[Dict[str, str]] = None):
        """commands: programs with their arguments, run without a shell (use "sh -c '...'" for one).
        data_format: "influx" (line protocol), "json" or "value" (a single value)."""
        if isinstance(commands, str) or not commands:
            raise ValueError("exec: commands must be a list with at least one command")
        if data_format not in FORMATS:
            raise ValueError(f"exec: data_format must be one of {', '.join(FORMATS)}")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ValueError("exec: timeout must be a number of seconds above 0")
        if os.name == "nt":  # POSIX rules would eat the backslashes in Windows paths
            self.commands = [[part.strip('"') for part in shlex.split(c, posix=False)] for c in commands]
        else:
            self.commands = [shlex.split(c) for c in commands]
        if not all(self.commands):
            raise ValueError("exec: a command is empty")
        self.data_format = data_format
        self.timeout = timeout
        self.metric_name = metric_name
        self.working_dir = working_dir
        self.environment = {k: str(v) for k, v in (environment or {}).items()}

    def _run(self, command: List[str]):
        """The metrics of one command, and its errors"""
        program = os.path.basename(command[0])  # not the arguments: they may contain a password
        try:
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=self.working_dir, env={**os.environ, **self.environment}, start_new_session=True)
        except OSError as e:
            return [], [f"{program}: {e.strerror or e}"]
        try:
            out, err = process.communicate(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            self._kill(process)
            return [], [f"{program}: stopped after {self.timeout} s"]
        if process.returncode:
            reason = err.decode(errors="replace").strip()[-300:]
            return [], [f"{program}: exit code {process.returncode}" + (f": {reason}" if reason else "")]
        metrics, errors = parse(out.decode(errors="replace"), self.data_format, self.metric_name)
        if self.data_format == "value":
            for metric in metrics:
                metric.tags["command"] = program
        return metrics, [f"{program}: {e}" for e in errors]

    @staticmethod
    def _kill(process):
        """Also the programs it started, which would keep running and hold its output open"""
        try:
            if os.name == "nt":
                process.kill()
            else:
                os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass  # ended in the meantime
        process.stdout.close()
        process.stderr.close()
        process.wait()

    def gather(self) -> List[Metric]:
        with ThreadPoolExecutor(min(len(self.commands), 8)) as pool:
            results = list(pool.map(self._run, self.commands))
        return read_result([m for metrics, _ in results for m in metrics],
                           [e for _, errors in results for e in errors])
