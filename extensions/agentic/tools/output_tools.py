"""Output management + circuit breaker tools."""

from typing import Any, Dict, List

from extensions.agentic.tools.registry import RiskLevel, ToolDefinition


def build_output_tools(output_manager) -> List[ToolDefinition]:
    """Return output management tools bound to the AsyncOutputManager."""

    def get_output_health() -> Dict[str, Any]:
        """Get health and circuit breaker state of every output plugin."""
        perf = output_manager.get_performance_metrics()
        stats = output_manager.get_output_stats()
        cb_states = {}
        if hasattr(output_manager, "circuit_breakers"):
            cb_states = {
                name: cb.state.value
                for name, cb in output_manager.circuit_breakers.items()
            }
        return {
            "healthy_outputs": perf.get("healthy_outputs", 0),
            "total_outputs": perf.get("total_outputs", 0),
            "circuit_breakers": cb_states,
            "output_details": {
                name: {
                    "state": s.state.value if hasattr(s, "state") else "unknown",
                    "success_count": getattr(s, "success_count", 0),
                    "failure_count": getattr(s, "failure_count", 0),
                    "avg_write_time_ms": round(getattr(s, "avg_write_time_ms", 0.0), 2),
                    "last_error": getattr(s, "last_error", ""),
                }
                for name, s in stats.items()
            },
        }

    def reset_circuit_breaker(output_name: str) -> Dict[str, Any]:
        """Reset an open circuit breaker, allowing the output to resume."""
        if not hasattr(output_manager, "circuit_breakers"):
            return {"success": False, "error": "Circuit breakers not enabled"}
        cb = output_manager.circuit_breakers.get(output_name)
        if cb is None:
            return {"success": False, "error": f"No circuit breaker for '{output_name}'"}
        from core.output_manager import OutputState
        cb.failure_count = 0
        cb.state = OutputState.HEALTHY
        return {"success": True, "output": output_name, "action": "circuit_breaker_reset"}

    def disable_output(output_name: str) -> Dict[str, Any]:
        """Disable an output plugin (stops sending metrics to it)."""
        output_manager.disable_output(output_name)
        return {"success": True, "output": output_name, "action": "disabled"}

    def enable_output(output_name: str) -> Dict[str, Any]:
        """Re-enable a disabled output and reset its circuit breaker."""
        output_manager.enable_output(output_name)
        return {"success": True, "output": output_name, "action": "enabled"}

    def list_healthy_outputs() -> Dict[str, Any]:
        """Return the names of currently healthy outputs."""
        healthy = output_manager.get_healthy_outputs()
        return {"healthy_outputs": healthy, "count": len(healthy)}

    return [
        ToolDefinition(
            name="get_output_health",
            description=(
                "Get health, circuit breaker state, and performance stats for every output plugin. "
                "Use to identify which outputs are failing and why."
            ),
            input_schema={"type": "object", "properties": {}, "required": []},
            risk_level=RiskLevel.READ,
            handler=get_output_health,
            category="outputs",
        ),
        ToolDefinition(
            name="reset_circuit_breaker",
            description=(
                "Reset an open circuit breaker for a specific output, allowing it to retry. "
                "Use after the downstream system has recovered."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "output_name": {"type": "string", "description": "Output plugin name"}
                },
                "required": ["output_name"],
            },
            risk_level=RiskLevel.MED,
            handler=reset_circuit_breaker,
            category="outputs",
        ),
        ToolDefinition(
            name="disable_output",
            description="Disable an output plugin to stop sending metrics to it (e.g. while destination is down).",
            input_schema={
                "type": "object",
                "properties": {
                    "output_name": {"type": "string", "description": "Output plugin name"}
                },
                "required": ["output_name"],
            },
            risk_level=RiskLevel.HIGH,
            handler=disable_output,
            category="outputs",
        ),
        ToolDefinition(
            name="enable_output",
            description="Re-enable a previously disabled output and reset its circuit breaker.",
            input_schema={
                "type": "object",
                "properties": {
                    "output_name": {"type": "string", "description": "Output plugin name"}
                },
                "required": ["output_name"],
            },
            risk_level=RiskLevel.MED,
            handler=enable_output,
            category="outputs",
        ),
        ToolDefinition(
            name="list_healthy_outputs",
            description="List the names of all currently healthy output plugins.",
            input_schema={"type": "object", "properties": {}, "required": []},
            risk_level=RiskLevel.READ,
            handler=list_healthy_outputs,
            category="outputs",
        ),
    ]
