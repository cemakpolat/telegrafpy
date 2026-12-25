"""Safe remediation actions — whitelist of validated remediation patterns.

The RemediationAgent only executes actions in this whitelist. Each action
specifies what tool to call, what parameters are safe, and whether it requires
dry_run + human gate.
"""

from typing import Any, Dict, List, Optional, Tuple

# Safe remediation patterns. Each defines:
#   - name: human-readable action name
#   - tool: the tool_name to execute (must be in _ALLOWED_TOOLS)
#   - required_args: parameter names that must be present
#   - optional_args: parameter names that are allowed (if present)
#   - forbidden_args: parameter names that are never allowed
#   - risk_level: LOW | MED | HIGH (triggers human gate if >= config threshold)
#   - requires_dry_run: if True, must call with dry_run=true before real execution

SAFE_REMEDIATIONS = [
    # Diagnostic actions (no side effects)
    {
        "name": "get_pipeline_stats",
        "tool": "get_pipeline_stats",
        "required_args": [],
        "optional_args": [],
        "forbidden_args": [],
        "risk_level": "LOW",
        "requires_dry_run": False,
    },
    {
        "name": "get_plugin_health",
        "tool": "get_plugin_health",
        "required_args": [],
        "optional_args": ["plugin_name"],
        "forbidden_args": [],
        "risk_level": "LOW",
        "requires_dry_run": False,
    },
    {
        "name": "get_buffer_state",
        "tool": "get_buffer_state",
        "required_args": [],
        "optional_args": [],
        "forbidden_args": [],
        "risk_level": "LOW",
        "requires_dry_run": False,
    },
    {
        "name": "query_metrics",
        "tool": "query_metrics",
        "required_args": ["query"],
        "optional_args": ["limit"],
        "forbidden_args": [],
        "risk_level": "LOW",
        "requires_dry_run": False,
    },
    {
        "name": "list_plugins",
        "tool": "list_plugins",
        "required_args": [],
        "optional_args": ["plugin_type"],
        "forbidden_args": [],
        "risk_level": "LOW",
        "requires_dry_run": False,
    },
    {
        "name": "get_output_health",
        "tool": "get_output_health",
        "required_args": [],
        "optional_args": ["output_name"],
        "forbidden_args": [],
        "risk_level": "LOW",
        "requires_dry_run": False,
    },
    {
        "name": "list_healthy_outputs",
        "tool": "list_healthy_outputs",
        "required_args": [],
        "optional_args": [],
        "forbidden_args": [],
        "risk_level": "LOW",
        "requires_dry_run": False,
    },
    # Control plane actions (moderate risk)
    {
        "name": "pause_plugin",
        "tool": "pause_plugin",
        "required_args": ["plugin_name"],
        "optional_args": [],
        "forbidden_args": [],
        "risk_level": "MED",
        "requires_dry_run": False,  # non-destructive; can be reversed with resume
    },
    {
        "name": "resume_plugin",
        "tool": "resume_plugin",
        "required_args": ["plugin_name"],
        "optional_args": [],
        "forbidden_args": [],
        "risk_level": "MED",
        "requires_dry_run": False,
    },
    {
        "name": "restart_plugin",
        "tool": "restart_plugin",
        "required_args": ["plugin_name"],
        "optional_args": [],
        "forbidden_args": [],
        "risk_level": "MED",
        "requires_dry_run": False,
    },
    {
        "name": "reset_circuit_breaker",
        "tool": "reset_circuit_breaker",
        "required_args": ["output_name"],
        "optional_args": [],
        "forbidden_args": [],
        "risk_level": "MED",
        "requires_dry_run": False,
    },
    {
        "name": "disable_output",
        "tool": "disable_output",
        "required_args": ["output_name"],
        "optional_args": [],
        "forbidden_args": [],
        "risk_level": "MED",
        "requires_dry_run": False,
    },
    {
        "name": "enable_output",
        "tool": "enable_output",
        "required_args": ["output_name"],
        "optional_args": [],
        "forbidden_args": [],
        "risk_level": "MED",
        "requires_dry_run": False,
    },
    # Configuration changes (HIGH risk — requires dry_run + human gate)
    {
        "name": "reconfigure_plugin",
        "tool": "reconfigure_plugin",
        "required_args": ["plugin_name", "dry_run"],  # MUST include dry_run
        "optional_args": ["config_changes"],
        "forbidden_args": [],  # no arbitrary fields
        "risk_level": "HIGH",
        "requires_dry_run": True,  # enforce dry_run before real action
    },
    # Observability actions (LOW risk — non-destructive)
    {
        "name": "silence_alert",
        "tool": "silence_alert",
        "required_args": ["alert_name"],
        "optional_args": ["duration_minutes"],
        "forbidden_args": [],
        "risk_level": "LOW",
        "requires_dry_run": False,
    },
    {
        "name": "backup_config",
        "tool": "backup_config",
        "required_args": [],
        "optional_args": ["backup_path"],
        "forbidden_args": [],
        "risk_level": "LOW",
        "requires_dry_run": False,
    },
]


def find_safe_action(tool_name: str) -> Optional[Dict[str, Any]]:
    """Look up a tool name in the safe actions list."""
    for action in SAFE_REMEDIATIONS:
        if action["tool"] == tool_name:
            return action
    return None


def validate_tool_call(
    tool_name: str, tool_args: Dict[str, Any]
) -> Tuple[bool, Optional[str]]:
    """Validate that a tool call is safe.

    Returns (is_safe, error_message).
    - is_safe=True means the call matches a whitelisted pattern.
    - error_message is non-None if validation failed.
    """
    action = find_safe_action(tool_name)
    if not action:
        return False, f"Tool '{tool_name}' is not in the whitelist of safe remediations"

    # Check required args
    for arg in action["required_args"]:
        if arg not in tool_args:
            return False, f"Tool '{tool_name}' requires parameter '{arg}'"

    # Check for forbidden args
    for arg in tool_args:
        if arg in action["forbidden_args"]:
            return False, f"Tool '{tool_name}' forbids parameter '{arg}'"
        if arg not in action["required_args"] and arg not in action["optional_args"]:
            return False, f"Tool '{tool_name}' has unexpected parameter '{arg}'"

    # If requires_dry_run, enforce it
    if action["requires_dry_run"] and tool_name == "reconfigure_plugin":
        dry_run = tool_args.get("dry_run")
        if dry_run is not True:
            return False, f"Tool '{tool_name}' requires dry_run=true"

    return True, None


def get_action_risk_level(tool_name: str) -> Optional[str]:
    """Return the risk level (LOW, MED, HIGH) of a tool, or None if not found."""
    action = find_safe_action(tool_name)
    return action["risk_level"] if action else None
