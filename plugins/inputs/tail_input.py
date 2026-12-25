"""Follows text files, such as logs, and forwards every new line"""
import glob
import os
import re
from typing import List, Optional

from base import InputPlugin, Metric, read_result
from plugins.parsers import number, parse

MAX_BYTES = 8 * 1024 * 1024  # of one file per read; the rest follows with the next one
MAX_LINE = 1024 * 1024


class _File:
    """An open file. Keeping it open allows reading its last lines after it was rotated."""

    def __init__(self, path: str, from_end: bool):
        self.file = open(path, "rb")
        self.rest = b""  # a line that is not finished yet
        if from_end:
            self.file.seek(0, os.SEEK_END)

    def lines(self) -> List[str]:
        if os.fstat(self.file.fileno()).st_size < self.file.tell():  # emptied by its writer
            self.file.seek(0)
            self.rest = b""
        *lines, self.rest = (self.rest + self.file.read(MAX_BYTES)).split(b"\n")
        if len(self.rest) > MAX_LINE:
            lines.append(self.rest)
            self.rest = b""
        return [line.decode(errors="replace").rstrip("\r") for line in lines]

    def replaced(self, path: str) -> bool:
        try:
            return not os.path.samestat(os.fstat(self.file.fileno()), os.stat(path))
        except FileNotFoundError:
            return False  # between two steps of a rotation


class TailInput(InputPlugin):
    collects_between_reads = True

    def __init__(self, files: List[str], from_beginning: bool = False, data_format: str = "line",
                 pattern: Optional[str] = None, metric_name: str = "tail"):
        """files: paths, also with wildcards. from_beginning: send what is already in the files.
        data_format: "line" (the text as field "message"), "json" or "influx".
        pattern: regular expression with named groups, which become the fields; other lines are skipped."""
        if isinstance(files, str) or not files:
            raise ValueError("tail: files must be a list with at least one path")
        if data_format not in ("line", "json", "influx"):
            raise ValueError("tail: data_format must be line, json or influx")
        self.pattern = re.compile(pattern) if pattern else None
        if self.pattern and (data_format != "line" or not self.pattern.groupindex):
            raise ValueError("tail: pattern needs named groups like (?P<status>\\d+), and data_format line")
        self.files = files
        self.data_format = data_format
        self.metric_name = metric_name
        # ponytail: positions are kept in memory only, so lines written while the agent is down
        # are not sent; save them to a file when that matters.
        self._open = {}
        self._problems = set()
        errors = self._find(from_end=not from_beginning)
        self._problems.update(errors)

    def _find(self, from_end: bool = False) -> List[str]:
        errors = []
        for wanted in self.files:
            paths = glob.glob(wanted, recursive=True) or ([] if glob.has_magic(wanted) else [wanted])
            for path in paths:
                if path not in self._open and not os.path.isdir(path):
                    try:
                        self._open[path] = _File(path, from_end)
                    except OSError as e:
                        errors.append(f"{path}: {e.strerror or e}")
        return errors

    def _metrics(self, path: str, lines: List[str], errors: List[str]) -> List[Metric]:
        metrics = []
        for line in lines:
            if not line.strip():
                continue
            if self.data_format != "line":
                found, problems = parse(line, self.data_format, self.metric_name)
                metrics += found
                errors += [f"{path}: {p}" for p in problems]
            elif not self.pattern:
                metrics.append(Metric(self.metric_name, {}, {"message": line}))
            elif match := self.pattern.search(line):
                fields = {k: number(v) for k, v in match.groupdict().items() if v is not None}
                if fields:
                    metrics.append(Metric(self.metric_name, {}, fields))
        for metric in metrics:
            metric.tags.setdefault("path", path)
        return metrics

    def gather(self) -> List[Metric]:
        errors, metrics = self._find(), []
        for path, file in list(self._open.items()):
            try:
                lines = file.lines()
                if file.replaced(path):
                    while more := file.lines():  # the end of the old file
                        lines += more
                    file.file.close()
                    del self._open[path]  # in case the new one cannot be opened
                    self._open[path] = _File(path, from_end=False)
                    lines += self._open[path].lines()
                elif not lines and not os.path.exists(path):
                    self._open.pop(path).file.close()  # deleted; a new one is read from its start
            except OSError as e:
                errors.append(f"{path}: {e.strerror or e}")
                lines = []
            metrics += self._metrics(path, lines, errors)
        return read_result(metrics, errors)

    def close(self):
        files, self._open = self._open, {}
        for file in files.values():
            file.file.close()
