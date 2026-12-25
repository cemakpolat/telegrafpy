"""Turns text from files and programs into metrics"""
import json
import math
import re
from typing import Any, List, Tuple

from base import Metric

FORMATS = ("influx", "json", "value")

# In all of these a backslash protects the next character
_LINE = re.compile(r'((?:\\.|[^ \\])+) +((?:\\.|"(?:\\.|[^"\\])*"|[^ "\\])+)(?: +(-?\d+))?', re.DOTALL)
_FIELD = re.compile(r'((?:\\.|[^,=\\])+)=("(?:\\.|[^"\\])*"|[^,"]+)(?:,(?!$)|$)', re.DOTALL)
_BOOLEANS = {"t": True, "true": True, "f": False, "false": False}


def _unescape(text: str) -> str:
    return re.sub(r'\\([,= "\\])', r"\1", text)


def number(text: str) -> Any:
    """The number in a text, or the text itself"""
    for kind in (int, float):
        try:
            value = kind(text)
        except ValueError:
            continue
        return value if math.isfinite(value) else text
    return text


def _influx_value(text: str) -> Any:
    if text.startswith('"'):
        return re.sub(r'\\(["\\])', r"\1", text[1:-1])
    if text.lower() in _BOOLEANS:
        return _BOOLEANS[text.lower()]
    return int(text[:-1]) if text[-1] in "iu" else float(text)


def parse_influx(line: str) -> Metric:
    """One line of InfluxDB line protocol: name,tag=value field=value time_in_nanoseconds"""
    match = _LINE.fullmatch(line.strip())
    if not match:
        raise ValueError("not line protocol")
    head, field_text, time_ns = match.groups()
    name, *tags = re.findall(r"(?:\\.|[^,\\])+", head)
    pairs = [re.findall(r"(?:\\.|[^=\\])+", tag) for tag in tags]
    fields, end = {}, 0
    while end < len(field_text) and (field := _FIELD.match(field_text, end)):
        fields[_unescape(field[1])], end = _influx_value(field[2]), field.end()
    if end < len(field_text) or any(len(pair) != 2 for pair in pairs):
        raise ValueError("not line protocol")
    extra = {"timestamp": round(int(time_ns) / 1e9, 6)} if time_ns else {}
    return Metric(_unescape(name), {_unescape(k): _unescape(v) for k, v in pairs}, fields, **extra)


def _flat(value: Any, name: str = "") -> dict:
    if isinstance(value, (dict, list)):
        items = value.items() if isinstance(value, dict) else enumerate(value)
        return {k: v for key, item in items for k, v in _flat(item, f"{name}_{key}" if name else str(key)).items()}
    return {} if value is None else {name or "value": value}


def _from_json(value: Any, name: str) -> List[Metric]:
    if isinstance(value, list):
        return [m for item in value for m in _from_json(item, name)]
    if isinstance(value, dict) and isinstance(value.get("fields"), dict) and "name" in value:
        # as the file output and other plugins write it
        extra = {"timestamp": value["timestamp"]} if isinstance(value.get("timestamp"), (int, float)) else {}
        return [Metric(str(value["name"]), dict(value.get("tags") or {}), value["fields"], **extra)]
    fields = _flat(value)
    return [Metric(name, {}, fields)] if fields else []


def parse(text: str, data_format: str, name: str) -> Tuple[List[Metric], List[str]]:
    """The metrics in a text, and what was wrong with the rest"""
    if not text.strip():
        return [], []
    if data_format == "value":
        return [Metric(name, {}, {"value": number(text.strip())})], []
    if data_format == "json":
        try:
            return _from_json(json.loads(text), name), []
        except ValueError:
            pass  # perhaps one document per line
    metrics, errors = [], []
    for line in text.splitlines():
        if not line.strip() or (data_format == "influx" and line.lstrip().startswith("#")):
            continue
        try:
            metrics += [parse_influx(line)] if data_format == "influx" else _from_json(json.loads(line), name)
        except ValueError as e:
            errors.append(f"cannot read {line.strip()[:80]!r} as {data_format}: {e}")
    return metrics, errors
