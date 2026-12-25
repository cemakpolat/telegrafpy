"""Receives StatsD messages over UDP, also with DogStatsD tags"""
import logging
import math
import random
import statistics
from typing import List, Optional

from base import InputPlugin, Metric, ReadError
from plugins.udp import UdpReceiver

MAX_SERIES = 50_000    # name and tags; more are refused, so that a faulty client cannot fill the memory
MAX_SAMPLES = 10_000   # of one timing between two reads, for the percentile


class _Timing:
    def __init__(self):
        self.count = self.sum = 0
        self.lower, self.upper = math.inf, -math.inf
        self.samples = []
        self.seen = 0

    def add(self, value: float, weight: float):
        self.count += weight
        self.sum += value * weight
        self.lower, self.upper = min(self.lower, value), max(self.upper, value)
        self.seen += 1
        if len(self.samples) < MAX_SAMPLES:
            self.samples.append(value)
        elif (place := random.randrange(self.seen)) < MAX_SAMPLES:  # a fair selection of all
            self.samples[place] = value

    def fields(self) -> dict:
        ordered = sorted(self.samples)
        return {"count": round(self.count), "sum": self.sum, "mean": self.sum / self.count,
                "lower": self.lower, "upper": self.upper, "stddev": statistics.pstdev(ordered),
                "90_percentile": ordered[math.ceil(len(ordered) * 0.9) - 1]}


class StatsdInput(InputPlugin):
    collects_between_reads = True

    def __init__(self, host: str = "127.0.0.1", port: int = 8125):
        """host: "0.0.0.0" also accepts messages from other computers. StatsD has no login."""
        self.host = host
        self.port = port
        self.receiver: Optional[UdpReceiver] = None
        self.closed = False
        self._gauges = {}
        try:
            self._listen()
        except ReadError as e:
            logging.error(f"{e}; trying again at every interval")

    def _listen(self):
        try:
            self.receiver = UdpReceiver(self.host, self.port)
        except OSError as e:
            raise ReadError(f"StatsD input cannot listen on {self.host}:{self.port}: {e}") from e
        logging.info(f"StatsD input listening on {self.host}:{self.port}")

    @staticmethod
    def _parse(line: str):
        """name:value|type|@rate|#tag:value,tag, with several values as value:value"""
        name, _, rest = line.partition(":")
        values, kind, *options = rest.split("|")
        name, *name_tags = name.split(",")  # name,tag=value is InfluxDB's variant
        if not name or not values or kind not in ("c", "g", "ms", "h", "d", "s"):
            raise ValueError
        tags = dict(tag.split("=", 1) for tag in name_tags)
        rate = 1.0
        for option in options:
            if option.startswith("@"):
                rate = float(option[1:])
            elif option.startswith("#"):
                for tag in filter(None, option[1:].split(",")):
                    key, _, value = tag.partition(":")
                    tags[key] = value or "true"
        if not 0 < rate <= 1:
            raise ValueError
        values = values.split(":")
        if kind != "s":
            if not all(math.isfinite(float(v)) for v in values):
                raise ValueError
        return name, "timing" if kind in ("ms", "h", "d") else kind, tags, values, rate

    def gather(self) -> List[Metric]:
        if self.closed:
            return []
        if not self.receiver:
            self._listen()
        try:
            messages = self.receiver.read()
        except OSError as e:
            self.receiver.close()
            self.receiver = None
            raise ReadError(f"Error receiving StatsD messages: {e}") from e

        series, bad, refused, example = {}, 0, 0, ""
        for data, _, _ in messages:
            for line in filter(None, map(str.strip, data.decode(errors="replace").splitlines())):
                if line.startswith(("_e{", "_sc|")):
                    continue  # events and service checks of DogStatsD
                try:
                    name, kind, tags, values, rate = self._parse(line)
                except ValueError:
                    bad, example = bad + 1, line[:80]
                    continue
                key = (name, kind, tuple(sorted(tags.items())))
                new_gauge = kind == "g" and key not in self._gauges
                if (key not in series and len(series) >= MAX_SERIES) or (
                        new_gauge and len(self._gauges) >= MAX_SERIES):
                    refused += 1
                    continue
                if kind == "c":
                    series[key] = series.get(key, 0) + sum(float(v) for v in values) / rate
                elif kind == "g":
                    for value in values:  # +5 and -5 change the last value
                        base = self._gauges.get(key, 0.0) if value[0] in "+-" else 0.0
                        self._gauges[key] = series[key] = base + float(value)
                elif kind == "s":
                    series.setdefault(key, set()).update(values)
                else:
                    timing = series.setdefault(key, _Timing())
                    for value in values:
                        timing.add(float(value), 1 / rate)

        metrics = []
        types = {"c": "counter", "g": "gauge", "s": "set", "timing": "timing"}
        for (name, kind, tags), value in series.items():
            fields = (value.fields() if kind == "timing" else
                      {"value": len(value) if kind == "s" else round(value, 9)})
            metrics.append(Metric(name, {**dict(tags), "metric_type": types[kind]}, fields))

        lost = self.receiver.take_lost()
        problems = [text for count, text in (
            (lost, f"{lost} messages lost, they arrive faster than they are read: use a shorter interval"),
            (refused, f"{refused} values refused, more than {MAX_SERIES} different names and tags"),
            (bad, f"{bad} invalid messages, such as {example!r}")) if count]
        if problems:
            raise ReadError("StatsD: " + "; ".join(problems), metrics)
        return metrics

    def close(self):
        self.closed = True
        receiver, self.receiver = self.receiver, None
        if receiver:
            receiver.close()
