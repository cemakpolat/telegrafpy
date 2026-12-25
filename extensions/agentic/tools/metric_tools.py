"""Metric query and correlation tools."""

import math
import time
from fnmatch import fnmatchcase
from typing import Any, Dict, List, Optional

from extensions.agentic.tools.registry import RiskLevel, ToolDefinition


def build_metric_tools(observer, episodic_memory) -> List[ToolDefinition]:
    """Return metric analysis tool definitions."""

    def get_latest_metrics(
        name: str = "*",
        tags: Optional[Dict[str, str]] = None,
        limit: int = 50,
    ) -> Dict[str, Any]:
        """Newest collected value of each series matching a name pattern and tags."""
        series = observer.latest_metrics()
        wanted = {k: str(v) for k, v in (tags or {}).items()}
        found = [s for s in series if fnmatchcase(s["name"], name or "*")
                 and all(str(s["tags"].get(k)) == v for k, v in wanted.items())]
        found.sort(key=lambda s: (s["name"], str(sorted(s["tags"].items()))))
        shown = found[:max(1, min(limit, 500))]
        now = time.time()
        result: Dict[str, Any] = {
            "matched": len(found),
            "returned": len(shown),
            "metrics": [{
                "name": s["name"], "tags": s["tags"], "fields": s["fields"],
                "timestamp": s["timestamp"],
                "age_secs": round(now - s["received_at"], 1),
            } for s in shown],
        }
        if not found:
            result["available_names"] = sorted({s["name"] for s in series})[:100]
        return result

    def query_metrics(
        field: str,
        last_n: int = 20,
    ) -> Dict[str, Any]:
        """Pull a time-series of a snapshot field from observer history."""
        history = observer.get_metric_history(field, last_n=last_n)
        if not history:
            return {"field": field, "count": 0, "series": [], "summary": {}}
        values = [h["value"] for h in history if isinstance(h["value"], (int, float))]
        summary: Dict[str, Any] = {}
        if values:
            summary = {
                "min": round(min(values), 3),
                "max": round(max(values), 3),
                "mean": round(sum(values) / len(values), 3),
                "latest": round(values[-1], 3),
                "trend": "up" if len(values) > 1 and values[-1] > values[0] else "down" if len(values) > 1 else "flat",
            }
        return {"field": field, "count": len(history), "series": history, "summary": summary}

    def correlate_metrics(
        field_a: str,
        field_b: str,
        last_n: int = 30,
    ) -> Dict[str, Any]:
        """Compute Pearson correlation between two snapshot fields over a window."""
        series_a = observer.get_metric_history(field_a, last_n=last_n)
        series_b = observer.get_metric_history(field_b, last_n=last_n)

        min_len = min(len(series_a), len(series_b))
        if min_len < 3:
            return {"error": "Insufficient data for correlation (need ≥3 points)", "correlation": None}

        vals_a = [s["value"] for s in series_a[-min_len:]]
        vals_b = [s["value"] for s in series_b[-min_len:]]

        correlation = _pearson(vals_a, vals_b)
        return {
            "field_a": field_a,
            "field_b": field_b,
            "correlation": round(correlation, 4) if correlation is not None else None,
            "n": min_len,
            "interpretation": _interpret_correlation(correlation),
        }

    def get_anomaly_history(
        plugin: str = "",
        anomaly_type: str = "",
        limit: int = 10,
    ) -> Dict[str, Any]:
        """Retrieve past resolved incidents from episodic memory matching plugin/type."""
        results = episodic_memory.find_similar(
            plugin=plugin,
            anomaly_type=anomaly_type,
            limit=limit,
        )
        return {
            "count": len(results),
            "incidents": results,
            "db_stats": episodic_memory.stats(),
        }

    def get_incident_detail(incident_id: str) -> Dict[str, Any]:
        """Retrieve full details of a specific past incident including diagnosis and resolution."""
        record = episodic_memory.get(incident_id)
        if not record:
            return {"error": f"Incident {incident_id} not found"}
        return record

    return [
        ToolDefinition(
            name="get_latest_metrics",
            description=(
                "Get the newest value of the metrics telegrafpy collects from its inputs: CPU, "
                "disk, MQTT and other device or sensor readings. One entry per metric name and "
                "tag set, as seen after processors run. Check age_secs before relying on a value: "
                "a source that stopped reporting keeps its last one. If nothing matches, "
                "available_names lists what is being collected."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Metric name, case-sensitive; * and ? are wildcards, e.g. 'cpu*'",
                        "default": "*",
                    },
                    "tags": {
                        "type": "object",
                        "description": "Only series carrying all these tag values, e.g. {\"host\": \"lab-1\"}",
                        "additionalProperties": {"type": "string"},
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum series to return (1-500)",
                        "default": 50,
                    },
                },
                "required": [],
            },
            risk_level=RiskLevel.READ,
            handler=get_latest_metrics,
            category="metrics",
        ),
        ToolDefinition(
            name="query_metrics",
            description=(
                "Query a time-series of a pipeline metric field from observer history. "
                "Available fields: throughput_per_second, queue_size, metrics_collected, "
                "metrics_written, metrics_dropped, uptime_seconds."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "field": {
                        "type": "string",
                        "description": "Pipeline snapshot field name to retrieve",
                    },
                    "last_n": {
                        "type": "integer",
                        "description": "Number of recent data points to return",
                        "default": 20,
                    },
                },
                "required": ["field"],
            },
            risk_level=RiskLevel.READ,
            handler=query_metrics,
            category="metrics",
        ),
        ToolDefinition(
            name="correlate_metrics",
            description=(
                "Compute Pearson correlation between two pipeline metric fields over a time window. "
                "Useful for diagnosing whether two metrics move together (e.g. lag + errors)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "field_a": {"type": "string", "description": "First metric field"},
                    "field_b": {"type": "string", "description": "Second metric field"},
                    "last_n": {"type": "integer", "description": "Window size in data points", "default": 30},
                },
                "required": ["field_a", "field_b"],
            },
            risk_level=RiskLevel.READ,
            handler=correlate_metrics,
            category="metrics",
        ),
        ToolDefinition(
            name="get_anomaly_history",
            description=(
                "Retrieve past resolved incidents from episodic memory. "
                "Useful for finding known fixes for the current problem. "
                "Filter by plugin name and/or anomaly_type."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "plugin": {"type": "string", "description": "Plugin name to filter by", "default": ""},
                    "anomaly_type": {
                        "type": "string",
                        "description": "Type: spike, drop, drift, error_rate, circuit_open, queue_full, plugin_down, throughput_drop, slow_output, disk_pressure, bad_data",
                        "default": "",
                    },
                    "limit": {"type": "integer", "description": "Max results", "default": 10},
                },
                "required": [],
            },
            risk_level=RiskLevel.READ,
            handler=get_anomaly_history,
            category="metrics",
        ),
        ToolDefinition(
            name="get_incident_detail",
            description="Retrieve full details of a past incident including its diagnosis and resolution.",
            input_schema={
                "type": "object",
                "properties": {
                    "incident_id": {"type": "string", "description": "The incident UUID"}
                },
                "required": ["incident_id"],
            },
            risk_level=RiskLevel.READ,
            handler=get_incident_detail,
            category="metrics",
        ),
    ]


# ── Helpers ────────────────────────────────────────────────────────────────────

def _pearson(xs: List[float], ys: List[float]) -> Optional[float]:
    n = len(xs)
    if n < 2:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    return num / den if den != 0 else 0.0


def _interpret_correlation(r: Optional[float]) -> str:
    if r is None:
        return "insufficient data"
    a = abs(r)
    sign = "positive" if r > 0 else "negative"
    if a >= 0.8:
        return f"strong {sign} correlation"
    if a >= 0.5:
        return f"moderate {sign} correlation"
    if a >= 0.2:
        return f"weak {sign} correlation"
    return "no meaningful correlation"
