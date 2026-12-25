"""Follows text files, such as logs, and forwards every new line"""
import glob
import hashlib
import json
import logging
import os
import re
from typing import Dict, List, Optional, Tuple

from base import InputPlugin, Metric, read_result
from plugins.parsers import number, parse

MAX_BYTES = 8 * 1024 * 1024  # of one file per read; the rest follows with the next one
MAX_LINE = 1024 * 1024


def _open_shared(path: str):
    """On Windows, open() would keep the writer of the file from renaming or deleting it"""
    if os.name != "nt":
        return open(path, "rb")
    import _winapi
    import msvcrt
    share_read_write_delete = 1 | 2 | 4
    handle = _winapi.CreateFile(path, _winapi.GENERIC_READ, share_read_write_delete, 0, _winapi.OPEN_EXISTING, 0, 0)
    return open(msvcrt.open_osfhandle(handle, os.O_RDONLY), "rb")


class _File:
    """An open file. Keeping it open allows reading its last lines after it was rotated."""

    def __init__(self, path: str):
        self.path = path
        self.file = _open_shared(path)
        self.rest = b""  # a line that is not finished yet

    def lines(self) -> List[str]:
        if os.fstat(self.file.fileno()).st_size < self.file.tell():  # emptied by its writer
            self.file.seek(0)
            self.rest = b""
        *lines, self.rest = (self.rest + self.file.read(MAX_BYTES)).split(b"\n")
        if len(self.rest) > MAX_LINE:
            lines.append(self.rest)
            self.rest = b""
        return [line.decode(errors="replace").rstrip("\r") for line in lines]

    def _start(self, size: int) -> str:
        """Identifies the content: another file may get the same number after this one is deleted"""
        here = self.file.tell()
        self.file.seek(0)
        start = self.file.read(size)
        self.file.seek(here)
        return hashlib.sha256(start).hexdigest() if len(start) == size else ""

    def position(self) -> dict:
        offset = self.file.tell() - len(self.rest)
        size = min(offset, 1024)
        return {"path": self.path, "inode": os.fstat(self.file.fileno()).st_ino,
                "offset": offset, "start_size": size, "start": self._start(size)}

    def resume(self, saved: dict) -> bool:
        """Go to a saved position, if it belongs to this file"""
        if (os.fstat(self.file.fileno()).st_ino != saved["inode"] or self._start(saved["start_size"]) != saved["start"]
                or os.fstat(self.file.fileno()).st_size < saved["offset"]):
            return False
        self.file.seek(saved["offset"])
        return True


class TailInput(InputPlugin):
    collects_between_reads = True

    def __init__(self, files: List[str], from_beginning: bool = False, data_format: str = "line",
                 pattern: Optional[str] = None, metric_name: str = "tail", position_file: Optional[str] = None):
        """files: paths, also with wildcards. from_beginning: send what is already in the files.
        data_format: "line" (the text as field "message"), "json" or "influx".
        pattern: regular expression with named groups, which become the fields; other lines are skipped.
        position_file: remembers how far the files were read, to continue there after a restart.
        Every tail input needs its own."""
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
        self.position_file = position_file
        self._saved = None
        self._open: Dict[Tuple[int, int], _File] = {}  # by device and inode: a rotated file keeps them
        saved = self._load_positions()
        self._continue_rotated(saved or [])
        self._find(saved, from_end=saved is None and not from_beginning)

    def _load_positions(self) -> Optional[List[dict]]:
        """None: there are none yet"""
        if not self.position_file or not os.path.exists(self.position_file):
            return None
        try:
            with open(self.position_file, encoding="utf-8") as f:
                saved = json.load(f)
            return [s for s in saved if isinstance(s["path"], str) and isinstance(s["start"], str)
                    and all(isinstance(s[k], int) and s[k] >= 0 for k in ("inode", "offset", "start_size"))]
        except (OSError, ValueError, TypeError, KeyError) as e:
            logging.error(f"tail: cannot use {self.position_file}, starting without positions: {e!r}")
            return None

    def save_positions(self) -> List[str]:
        """Errors, if it failed"""
        if not self.position_file:
            return []
        try:
            positions = [file.position() for file in self._open.values()]
            if positions != self._saved:
                os.makedirs(os.path.dirname(os.path.abspath(self.position_file)), exist_ok=True)
                with open(self.position_file + ".new", "w", encoding="utf-8") as f:
                    json.dump(positions, f, indent=1)
                os.replace(self.position_file + ".new", self.position_file)
                self._saved = positions
        except OSError as e:
            return [f"cannot save the positions in {self.position_file}: {e.strerror or e}"]
        return []

    def _continue_rotated(self, saved: List[dict]):
        """Files that were renamed while the agent was not running: their last lines come first"""
        for position in saved:
            try:
                if os.path.exists(position["path"]) and os.stat(position["path"]).st_ino == position["inode"]:
                    continue
                with os.scandir(os.path.dirname(position["path"]) or ".") as entries:
                    # not e.stat(): it has no inode on Windows
                    renamed = [e.path for e in entries if e.is_file() and os.stat(e.path).st_ino == position["inode"]]
                for path in renamed:
                    file = _File(path)
                    if file.resume(position):
                        self._open[self._identity(path)] = file
                    else:
                        file.file.close()
            except OSError as e:
                logging.warning(f"tail: cannot look for the rest of {position['path']}: {e}")

    @staticmethod
    def _identity(path: str) -> Tuple[int, int]:
        status = os.stat(path)
        return status.st_dev, status.st_ino

    def _find(self, saved: Optional[List[dict]] = None, from_end: bool = False) -> Tuple[set, List[str]]:
        """Open what is new. Returns which of the open files are still wanted, and errors"""
        wanted, errors = set(), []
        for name in self.files:
            for path in glob.glob(name, recursive=True) or ([] if glob.has_magic(name) else [name]):
                try:
                    if os.path.isdir(path):
                        continue
                    identity = self._identity(path)
                    wanted.add(identity)
                    if identity in self._open:
                        self._open[identity].path = path  # it may have been renamed
                        continue
                    file = self._open[identity] = _File(path)
                    if not any(file.resume(position) for position in saved or ()) and from_end:
                        file.file.seek(0, os.SEEK_END)
                except OSError as e:
                    errors.append(f"{path}: {e.strerror or e}")
        return wanted, errors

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
        # Only now: what the last read returned has been handed over
        errors = self.save_positions()
        wanted, problems = self._find()
        errors += problems
        metrics = []
        for identity, file in list(self._open.items()):
            try:
                lines = file.lines()
                if not lines and identity not in wanted:  # deleted or rotated, and read to its end
                    self._open.pop(identity).file.close()
            except OSError as e:
                errors.append(f"{file.path}: {e.strerror or e}")
                continue
            metrics += self._metrics(file.path, lines, errors)
        return read_result(metrics, errors)

    def close(self):
        if self._open:
            for error in self.save_positions():
                logging.error(f"tail: {error}")
        files, self._open = self._open, {}
        for file in files.values():
            file.file.close()
