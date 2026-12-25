import json
import math
from base import Metric, OutputPlugin
from typing import Optional, List
from filter import Filter


def _esc(s, chars: str) -> str:
    s = str(s).replace("\\", "\\\\").replace("\n", "\\n")
    for c in chars:
        s = s.replace(c, "\\" + c)
    return s


def _field_value(v) -> Optional[str]:
    if isinstance(v, bool):  # before int: bool is an int subclass
        return "true" if v else "false"
    if isinstance(v, int):
        return f"{v}i"
    if isinstance(v, float):
        return repr(v) if math.isfinite(v) else None  # line protocol has no NaN/Inf
    if v is None:
        return None
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def to_line_protocol(metric: Metric) -> Optional[str]:
    """InfluxDB line protocol: measurement,tag=v field=v timestamp_ns.
    Returns None when the metric has no representable field."""
    fields = ",".join(f"{_esc(k, ',= ')}={fv}" for k, v in metric.fields.items()
                      if (fv := _field_value(v)) is not None)
    if not fields:
        return None
    tags = "".join(f",{_esc(k, ',= ')}={_esc(v, ',= ')}"
                   for k, v in sorted(metric.tags.items()) if v not in (None, ""))
    return f"{_esc(metric.name, ', ')}{tags} {fields} {round(metric.timestamp * 1_000_000) * 1000}"


def _text(metric: Metric) -> str:
    tags_str = ", ".join(f"{k}={v}" for k, v in metric.tags.items())
    fields_str = ", ".join(f"{k}={v}" for k, v in metric.fields.items())
    return f"Metric(name={metric.name}, tags={{{tags_str}}}, fields={{{fields_str}}}, timestamp={metric.timestamp})"


def _json(metric: Metric) -> str:
    return json.dumps({"name": metric.name, "tags": metric.tags, "fields": metric.fields,
                       "timestamp": metric.timestamp}, default=str)


FORMATS = {"text": _text, "json": _json, "influx": to_line_protocol}


class ConsoleOutputPlugin(OutputPlugin):
    def __init__(self, namepass=None, namedrop=None, tagpass=None, tagdrop=None,
                 namespace: Optional[str] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 format: str = "text"):
        if format not in FORMATS:
            raise ValueError(f"console format must be one of {sorted(FORMATS)}, got {format!r}")
        self.filter = Filter(namepass, namedrop, tagpass, tagdrop)
        self.namespace = namespace
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass
        self.format = format

    def write(self, metrics: list[Metric]):
        serialize = FORMATS[self.format]
        for metric in metrics:
            if self.filter.filter_metric(metric):
                line = serialize(metric)
                if line is not None:
                    print(line)
        print(end="", flush=True)  # without a terminal (Docker, systemd) Python would hold them back
