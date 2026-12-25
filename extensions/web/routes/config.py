"""What is configured: plugins and their state, extensions, config summary"""

from fastapi import APIRouter, Request

from .metrics import _agent

router = APIRouter()


@router.get("/plugins")
@router.get("/api/plugins/status")
def plugins(request: Request):
    agent = _agent(request)
    result = {"inputs": {}, "processors": {}, "aggregators": {}, "outputs": {}}
    details = agent.plugin_manager.get_performance_metrics()["plugin_details"] if agent.plugin_manager else {}
    for name, info in details.items():
        result.setdefault(f"{info['type']}s", {})[name] = {
            "class": info["class"],
            "state": info["state"],
            "uptime_seconds": info["uptime_seconds"],
            "error_count": info["error_count"],
            "last_error": info["last_error"],
        }
    return result


@router.get("/api/extensions/status")
def extensions(request: Request):
    manager = _agent(request).extension_manager
    return manager.get_extension_status() if manager else {"loaded_extensions": {}}


@router.get("/api/config/summary")
def config_summary(request: Request):
    """Section and plugin names only - config values may hold secrets."""
    agent = _agent(request)
    return {
        "config_path": agent.config_path,
        "sections": {section: sorted(value) if isinstance(value, dict) else None
                     for section, value in agent.config.items()},
    }
