"""Tools over the [[devices]] section: what each device is and what it reads now.

Read-only. The ranges are descriptions for whoever reads the values; nothing is enforced.
"""

import math
import time
from typing import Any, Callable, Dict, List, Optional

from extensions.agentic.tools.registry import RiskLevel, ToolDefinition

DEFAULT_MAX_AGE = 300  # seconds without a new value before a reading counts as stale

_TEXT, _NUMBER = "text", "a number"
_SOURCE = {"metric": _TEXT, "tags": "a table"}  # on the device, or on one measurement to override it
_DEVICE = {"name": _TEXT, "description": _TEXT, "location": _TEXT, "max_age": _NUMBER,
           "measurements": "tables: [[devices.measurements]]", **_SOURCE}
_MEASUREMENT = {"name": _TEXT, "description": _TEXT, "field": _TEXT, "unit": _TEXT,
                "min": _NUMBER, "max": _NUMBER, **_SOURCE}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_tables(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, dict) for v in value)


def device_errors(devices: Any) -> List[str]:
    """What is wrong with the [[devices]] section. Unknown settings are errors too:
    a mistyped 'max' would otherwise silently lose a limit."""
    if not _is_tables(devices):
        return ["'devices' must be an array of tables: [[devices]]"]
    errors: List[str] = []

    def check(table: Dict[str, Any], known: Dict[str, str], label: str, seen: set) -> None:
        for key, value in table.items():
            kind = known.get(key)
            if kind is None:
                errors.append(f"{label}: unknown setting '{key}', use {', '.join(known)}")
            elif not (isinstance(value, str) if kind == _TEXT else _is_number(value) if kind == _NUMBER
                      else isinstance(value, dict) if key == "tags" else _is_tables(value)):
                errors.append(f"{label}: '{key}' must be {kind}, got {value!r}")
        name = table.get("name")
        if not name:
            errors.append(f"{label}: 'name' is missing")
        elif str(name) in seen:
            errors.append(f"{label}: the name is used twice")
        seen.add(str(name))

    device_names: set = set()
    for i, device in enumerate(devices, 1):
        label = f"[[devices]] {device.get('name') or f'number {i}'}"
        check(device, _DEVICE, label, device_names)
        if _is_number(device.get("max_age")) and device["max_age"] <= 0:
            errors.append(f"{label}: 'max_age' must be greater than 0")
        measurements = device.get("measurements")
        if not measurements:
            errors.append(f"{label}: needs at least one [[devices.measurements]]")
        elif _is_tables(measurements):
            names: set = set()
            for j, m in enumerate(measurements, 1):
                where = f"{label}, measurement {m.get('name') or f'number {j}'}"
                check(m, _MEASUREMENT, where, names)
                if not (m.get("metric") or device.get("metric")):
                    errors.append(f"{where}: 'metric' is missing, here and on the device")
                if _is_number(m.get("min")) and _is_number(m.get("max")) and m["min"] > m["max"]:
                    errors.append(f"{where}: 'min' is greater than 'max'")
    return errors


def build_device_tools(observer, get_devices: Callable[[], List[Dict[str, Any]]]) -> List[ToolDefinition]:
    """Return the device tools. get_devices is called each time, so config reloads apply."""

    def describe(m: Dict[str, Any]) -> Dict[str, Any]:
        return {k: m[k] for k in ("name", "description", "unit", "min", "max") if k in m}

    def list_devices() -> Dict[str, Any]:
        """Every described device, without its readings."""
        devices = get_devices()
        result: Dict[str, Any] = {"count": len(devices), "devices": [
            {**{k: d[k] for k in ("name", "description", "location") if k in d},
             "measurements": [describe(m) for m in d["measurements"]]} for d in devices]}
        if not devices:
            result["note"] = "No [[devices]] in the configuration. get_latest_metrics shows the raw metrics."
        return result

    def read_device(name: str) -> Dict[str, Any]:
        """The newest reading of each of a device's measurements."""
        devices = get_devices()
        device = next((d for d in devices if d["name"] == name), None)
        if device is None:
            return {"error": f"Device '{name}' not found", "available": [d["name"] for d in devices]}
        series, now = observer.latest_metrics(), time.time()
        max_age = device.get("max_age", DEFAULT_MAX_AGE)
        return {
            **{k: device[k] for k in ("name", "description", "location") if k in device},
            "measurements": [{**describe(m), **_read(device, m, series, now, max_age)}
                             for m in device["measurements"]],
        }

    return [
        ToolDefinition(
            name="list_devices",
            description=(
                "List the devices described in telegrafpy's configuration: what each one is, where it "
                "is, what it measures, and the unit and normal range (min, max) of each measurement. "
                "Start here for questions about equipment or sensors, then call read_device."
            ),
            input_schema={"type": "object", "properties": {}, "required": []},
            risk_level=RiskLevel.READ,
            handler=list_devices,
            category="device",
        ),
        ToolDefinition(
            name="read_device",
            description=(
                "Read the newest value of every measurement of one device, with its unit, normal range "
                "and age. status is 'ok' (recent, and inside the range if one is given), 'out_of_range', "
                "'stale' (no new value for too long: the device may be offline, do not treat the value "
                "as current), 'not_numeric' (a range is given but the value is not a number) or "
                "'no_data' (nothing received since telegrafpy started). This only reads: it cannot "
                "change the device."
            ),
            input_schema={
                "type": "object",
                "properties": {"name": {"type": "string", "description": "Device name from list_devices"}},
                "required": ["name"],
            },
            risk_level=RiskLevel.READ,
            handler=read_device,
            category="device",
        ),
    ]


def _read(device: Dict[str, Any], m: Dict[str, Any], series: List[Dict[str, Any]],
          now: float, max_age: float) -> Dict[str, Any]:
    metric, field = m.get("metric") or device["metric"], m.get("field") or m["name"]
    tags = {**device.get("tags", {}), **m.get("tags", {})}
    # ponytail: only each series' newest message is kept, so a device that spreads its fields over
    # several messages with the same tags shows no_data for the others; keep values per field if needed
    found = [s for s in series if s["name"] == metric and field in s["fields"]
             and all(k in s["tags"] and str(s["tags"][k]) == str(v) for k, v in tags.items())]
    if not found:
        return {"status": "no_data"}
    newest = max(found, key=lambda s: s["received_at"])
    value, age = newest["fields"][field], now - newest["received_at"]
    low: Optional[float] = m.get("min")
    high: Optional[float] = m.get("max")
    if age > max_age:
        status = "stale"
    elif low is None and high is None:
        status = "ok"
    elif not _is_number(value):
        status = "not_numeric"
    elif (low is not None and value < low) or (high is not None and value > high):
        status = "out_of_range"
    else:
        status = "ok"
    result = {"value": value, "status": status, "timestamp": newest["timestamp"], "age_secs": round(age, 1)}
    if len(found) > 1:
        result["note"] = (f"{len(found)} series match this measurement and the newest is shown; "
                          "add tags to its description to select one")
    return result
