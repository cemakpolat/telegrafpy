"""Liveness and component health"""

import time

from fastapi import APIRouter, Request

router = APIRouter()


def component_health(agent) -> dict:
    """Health of each pipeline component of a TelegrafPyV2 instance"""
    components = {"agent": {"healthy": bool(agent.running)}}
    if agent.metric_buffer:
        buffer = agent.metric_buffer.get_performance_metrics()
        components["buffer"] = {"healthy": buffer["is_healthy"],
                                "utilization": buffer["buffer_utilization"]}
    if agent.output_manager:
        outputs = agent.output_manager.get_performance_metrics()
        components["outputs"] = {
            "healthy": outputs["failed_outputs"] == 0,
            "healthy_outputs": outputs["healthy_outputs"],
            "total_outputs": outputs["total_outputs"],
        }
    if agent.plugin_manager:
        plugins = agent.plugin_manager.get_performance_metrics()
        failing = len(agent.failing_plugins())  # their names need the API key: see /plugins
        components["plugins"] = {"healthy": failing == 0,
                                 "running": plugins["running_plugins"],
                                 "error": failing}
    return components


@router.get("/health")
@router.get("/health/detailed")
def health(request: Request):
    """Always 200 while the process serves requests; `status` says how well. A server that
    is down must not make Docker or Kubernetes restart the agent."""
    agent = request.app.state.agent
    components = component_health(agent) if agent else {}
    healthy = bool(components) and all(c["healthy"] for c in components.values())
    started = agent.internal_metrics["start_time"] if agent else 0
    return {
        "status": "healthy" if healthy else "degraded",
        "uptime_seconds": time.time() - started if started else 0.0,
        "timestamp": time.time(),
        "components": components,
    }
