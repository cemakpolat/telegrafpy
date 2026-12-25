"""Pipeline inspection tools — all READ risk, safe to call freely."""

from typing import Any, Dict, List

from extensions.agentic.tools.registry import RiskLevel, ToolDefinition


def build_pipeline_tools(pipeline, plugin_manager, observer) -> List[ToolDefinition]:
    """Return pipeline inspection tool definitions bound to live objects."""

    def get_pipeline_stats(window_secs: int = 60) -> Dict[str, Any]:
        stats = pipeline.get_stats()
        status = pipeline.get_status()
        history = observer.get_metric_history("throughput_per_second", last_n=window_secs // 10 or 6)
        return {
            "state": status.get("state"),
            "uptime_seconds": round(stats.uptime_seconds, 1),
            # As judged by the monitoring: the last minutes, not the mean since the start
            "throughput_per_second": round(history[-1]["value"] if history else stats.metrics_per_second, 1),
            "metrics_collected": stats.metrics_collected,
            "metrics_written": stats.metrics_written,
            "metrics_dropped": stats.metrics_dropped,
            "queue_size": status.get("queue_size", 0),
            "errors": status.get("errors", {}),
            "components": status.get("components", {}),
            "throughput_history": history,
        }

    def get_plugin_health(plugin_name: str = "") -> Dict[str, Any]:
        all_plugins = plugin_manager.get_all_plugins()
        perf = plugin_manager.get_performance_metrics()
        if plugin_name:
            info = all_plugins.get(plugin_name)
            if not info:
                return {"error": f"Plugin '{plugin_name}' not found"}
            return perf["plugin_details"].get(plugin_name, {})
        return {
            "summary": {
                "total": perf["total_plugins"],
                "running": perf["running_plugins"],
                "error": perf["error_plugins"],
            },
            "plugins": perf["plugin_details"],
        }

    def get_buffer_state() -> Dict[str, Any]:
        status = pipeline.get_status()
        max_q = pipeline.max_queue_size
        current_q = status.get("queue_size", 0)
        fill_ratio = current_q / max_q if max_q else 0
        return {
            "queue_size": current_q,
            "max_queue_size": max_q,
            "fill_ratio": round(fill_ratio, 3),
            "fill_percent": round(fill_ratio * 100, 1),
            "status": "critical" if fill_ratio > 0.85 else "warning" if fill_ratio > 0.60 else "ok",
        }

    def get_pipeline_status() -> Dict[str, Any]:
        status = dict(pipeline.get_status())
        recent = observer.get_metric_history("throughput_per_second", last_n=1)
        if recent:
            status["throughput_per_second"] = recent[-1]["value"]
        return status

    return [
        ToolDefinition(
            name="get_pipeline_stats",
            description=(
                "Get current pipeline performance statistics including throughput, "
                "error counts, queue depth, and component inventory."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "window_secs": {
                        "type": "integer",
                        "description": "Lookback window in seconds for throughput history",
                        "default": 60,
                    }
                },
                "required": [],
            },
            risk_level=RiskLevel.READ,
            handler=get_pipeline_stats,
            category="pipeline",
        ),
        ToolDefinition(
            name="get_plugin_health",
            description=(
                "Get health and performance details for all plugins or a specific one. "
                "Returns state (running/error/paused), uptime, error count, and last error."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "plugin_name": {
                        "type": "string",
                        "description": "Specific plugin name. Leave empty to get all plugins.",
                        "default": "",
                    }
                },
                "required": [],
            },
            risk_level=RiskLevel.READ,
            handler=get_plugin_health,
            category="pipeline",
        ),
        ToolDefinition(
            name="get_buffer_state",
            description=(
                "Get the metric queue fill level and backpressure status. "
                "High fill ratio means the pipeline is producing faster than outputs can consume."
            ),
            input_schema={"type": "object", "properties": {}, "required": []},
            risk_level=RiskLevel.READ,
            handler=get_buffer_state,
            category="pipeline",
        ),
        ToolDefinition(
            name="get_pipeline_status",
            description="Get full pipeline status dict including all component counts and last collection time.",
            input_schema={"type": "object", "properties": {}, "required": []},
            risk_level=RiskLevel.READ,
            handler=get_pipeline_status,
            category="pipeline",
        ),
    ]
