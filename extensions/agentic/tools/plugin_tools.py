"""Plugin management tools — LOW/MED risk, mutate plugin state."""

from typing import Any, Dict, List

from extensions.agentic.tools.registry import RiskLevel, ToolDefinition


def build_plugin_tools(pipeline, plugin_manager) -> List[ToolDefinition]:
    """Return plugin management tool definitions bound to live objects."""

    def reconfigure_plugin(name: str, params: Dict[str, Any], dry_run: bool = False) -> Dict[str, Any]:
        """
        Update a plugin's configuration attributes at runtime.
        Only attributes already present on the instance can be changed.
        """
        info = plugin_manager.get_plugin_info(name)
        if not info:
            return {"success": False, "error": f"Plugin '{name}' not found"}

        instance = info.instance
        diff = {}
        unsupported = []

        for key, value in params.items():
            # Plain config attributes only: no private state, no methods
            if not key.startswith("_") and hasattr(instance, key) and not callable(getattr(instance, key)):
                diff[key] = {"old": getattr(instance, key), "new": value}
            else:
                unsupported.append(key)

        if dry_run:
            return {"dry_run": True, "would_change": diff, "unsupported": unsupported}

        for key, change in diff.items():
            setattr(instance, key, change["new"])

        # Persist to plugin_info config so restarts pick it up
        info.config.update({k: v["new"] for k, v in diff.items()})

        return {
            "success": True,
            "plugin": name,
            "changed": diff,
            "unsupported_params": unsupported,
        }

    def pause_plugin(name: str, duration_secs: int = 0) -> Dict[str, Any]:
        """Temporarily pause a plugin (stop its data collection)."""
        ok = plugin_manager.pause_plugin(name)
        return {"success": ok, "plugin": name, "action": "paused", "duration_secs": duration_secs}

    def resume_plugin(name: str) -> Dict[str, Any]:
        """Resume a paused plugin."""
        ok = plugin_manager.resume_plugin(name)
        return {"success": ok, "plugin": name, "action": "resumed"}

    def restart_plugin(name: str) -> Dict[str, Any]:
        """Restart a plugin that is in error state."""
        ok = plugin_manager.restart_plugin(name)
        return {"success": ok, "plugin": name, "action": "restarted"}

    def list_plugins() -> Dict[str, Any]:
        """List all registered plugins with their types and current states."""
        all_plugins = plugin_manager.get_all_plugins()
        return {
            name: {
                "type": info.plugin_type,
                "class": info.class_name,
                "state": info.state.value,
                "error_count": info.error_count,
            }
            for name, info in all_plugins.items()
        }

    return [
        ToolDefinition(
            name="reconfigure_plugin",
            description=(
                "Update runtime configuration of a plugin (e.g. change collection interval). "
                "Use dry_run=true to preview changes without applying them. "
                "Only attributes that exist on the plugin instance can be changed."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Plugin name"},
                    "params": {
                        "type": "object",
                        "description": "Key-value pairs to update on the plugin instance",
                    },
                    "dry_run": {
                        "type": "boolean",
                        "description": "If true, show what would change without applying",
                        "default": False,
                    },
                },
                "required": ["name", "params"],
            },
            risk_level=RiskLevel.HIGH,  # can change any setting; dry_run=true previews are ungated
            handler=reconfigure_plugin,
            category="plugins",
        ),
        ToolDefinition(
            name="pause_plugin",
            description="Temporarily pause a plugin's data collection. Does not remove it from the pipeline.",
            input_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Plugin name"},
                    "duration_secs": {
                        "type": "integer",
                        "description": "Intended pause duration in seconds (informational only)",
                        "default": 0,
                    },
                },
                "required": ["name"],
            },
            risk_level=RiskLevel.MED,
            handler=pause_plugin,
            category="plugins",
        ),
        ToolDefinition(
            name="resume_plugin",
            description="Resume a paused plugin.",
            input_schema={
                "type": "object",
                "properties": {"name": {"type": "string", "description": "Plugin name"}},
                "required": ["name"],
            },
            risk_level=RiskLevel.LOW,
            handler=resume_plugin,
            category="plugins",
        ),
        ToolDefinition(
            name="restart_plugin",
            description="Restart a plugin that is in error state. Creates a fresh instance with the same config.",
            input_schema={
                "type": "object",
                "properties": {"name": {"type": "string", "description": "Plugin name"}},
                "required": ["name"],
            },
            risk_level=RiskLevel.MED,
            handler=restart_plugin,
            category="plugins",
        ),
        ToolDefinition(
            name="list_plugins",
            description="List all registered plugins with their type, class, state, and error count.",
            input_schema={"type": "object", "properties": {}, "required": []},
            risk_level=RiskLevel.READ,
            handler=list_plugins,
            category="plugins",
        ),
    ]
