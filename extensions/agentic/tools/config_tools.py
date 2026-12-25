"""Config and alert management tools — HIGH risk for writes, READ for reads."""

import json
import os
import re
import shutil
import time
from typing import Any, Dict, List, Optional

from extensions.agentic.tools.registry import RiskLevel, ToolDefinition


def build_config_tools(config_path: Optional[str] = None, backup_dir: str = "./data/config_backups") -> List[ToolDefinition]:
    """Return config/alert management tool definitions."""

    _alert_rules: List[Dict[str, Any]] = []
    _silenced: Dict[str, float] = {}   # metric → expiry_ts

    def backup_config(label: str = "") -> Dict[str, Any]:
        """Snapshot the current config file to a timestamped backup."""
        if not config_path or not os.path.exists(config_path):
            return {"success": False, "error": "No config file path configured"}
        os.makedirs(backup_dir, exist_ok=True)
        ts = int(time.time())
        label = re.sub(r"[^A-Za-z0-9_-]", "", label)  # it becomes part of a filename
        suffix = f"_{label}" if label else ""
        dest = os.path.join(backup_dir, f"config_{ts}{suffix}.toml")
        shutil.copy2(config_path, dest)
        return {"success": True, "backup_path": dest, "timestamp": ts}

    def list_config_backups() -> Dict[str, Any]:
        """List available config backups."""
        if not os.path.isdir(backup_dir):
            return {"backups": []}
        files = sorted(
            [f for f in os.listdir(backup_dir) if f.endswith(".toml")],
            reverse=True,
        )
        return {"backups": files, "backup_dir": backup_dir}

    def rollback_config(backup_filename: str) -> Dict[str, Any]:
        """Restore a config backup. Requires a subsequent reload to take effect."""
        if not config_path:
            return {"success": False, "error": "No config file path configured"}
        if os.path.basename(backup_filename) != backup_filename:
            return {"success": False, "error": "backup_filename must be a file name from list_config_backups"}
        src = os.path.join(backup_dir, backup_filename)
        if not os.path.exists(src):
            return {"success": False, "error": f"Backup not found: {backup_filename}"}
        shutil.copy2(src, config_path)
        return {"success": True, "restored_from": src, "note": "Pipeline reload required to apply"}

    def silence_alert(metric: str, duration_secs: int = 300) -> Dict[str, Any]:
        """Suppress anomaly alerts for a metric for a given duration."""
        expiry = time.time() + duration_secs
        _silenced[metric] = expiry
        return {
            "success": True,
            "metric": metric,
            "silenced_until": expiry,
            "duration_secs": duration_secs,
        }

    def list_silenced_alerts() -> Dict[str, Any]:
        """List currently silenced alert metrics."""
        now = time.time()
        # Clean expired silences
        expired = [m for m, exp in _silenced.items() if exp < now]
        for m in expired:
            del _silenced[m]
        return {
            "silenced": {
                m: {"expires_at": exp, "remaining_secs": round(exp - now, 0)}
                for m, exp in _silenced.items()
            }
        }

    def create_alert_rule(
        metric: str,
        operator: str,
        threshold: float,
        action: str,
        label: str = "",
    ) -> Dict[str, Any]:
        """Register a new alert rule evaluated on every observer snapshot."""
        rule = {
            "id": f"rule_{int(time.time())}",
            "label": label or f"{metric} {operator} {threshold}",
            "metric": metric,
            "operator": operator,
            "threshold": threshold,
            "action": action,
            "created_at": time.time(),
        }
        _alert_rules.append(rule)
        return {"success": True, "rule": rule}

    def list_alert_rules() -> Dict[str, Any]:
        return {"rules": _alert_rules, "count": len(_alert_rules)}

    def is_silenced(metric: str) -> bool:
        """Check whether a metric is currently silenced (internal helper for agents)."""
        exp = _silenced.get(metric)
        if exp is None:
            return False
        if time.time() > exp:
            del _silenced[metric]
            return False
        return True

    return [
        ToolDefinition(
            name="backup_config",
            description="Create a timestamped backup of the current TOML configuration file.",
            input_schema={
                "type": "object",
                "properties": {
                    "label": {"type": "string", "description": "Optional label appended to the backup filename", "default": ""}
                },
                "required": [],
            },
            risk_level=RiskLevel.LOW,  # writes a file
            handler=backup_config,
            category="config",
        ),
        ToolDefinition(
            name="list_config_backups",
            description="List all available configuration backup files.",
            input_schema={"type": "object", "properties": {}, "required": []},
            risk_level=RiskLevel.READ,
            handler=list_config_backups,
            category="config",
        ),
        ToolDefinition(
            name="rollback_config",
            description=(
                "Restore a configuration backup. "
                "WARNING: This overwrites the live config file. A pipeline reload is needed to apply."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "backup_filename": {"type": "string", "description": "Filename from list_config_backups"}
                },
                "required": ["backup_filename"],
            },
            risk_level=RiskLevel.HIGH,
            handler=rollback_config,
            category="config",
        ),
        ToolDefinition(
            name="silence_alert",
            description="Suppress anomaly alerts for a specific metric for a given duration (e.g. during maintenance).",
            input_schema={
                "type": "object",
                "properties": {
                    "metric": {"type": "string", "description": "Metric name to silence"},
                    "duration_secs": {"type": "integer", "description": "Silence duration in seconds", "default": 300},
                },
                "required": ["metric"],
            },
            risk_level=RiskLevel.MED,
            handler=silence_alert,
            category="config",
        ),
        ToolDefinition(
            name="list_silenced_alerts",
            description="List all currently silenced alert metrics and their expiry times.",
            input_schema={"type": "object", "properties": {}, "required": []},
            risk_level=RiskLevel.READ,
            handler=list_silenced_alerts,
            category="config",
        ),
        ToolDefinition(
            name="create_alert_rule",
            description="Register a new threshold-based alert rule evaluated on pipeline snapshots.",
            input_schema={
                "type": "object",
                "properties": {
                    "metric": {"type": "string", "description": "Snapshot field name"},
                    "operator": {"type": "string", "description": "Comparison operator: >=, <=, ==, >, <"},
                    "threshold": {"type": "number", "description": "Threshold value"},
                    "action": {"type": "string", "description": "Action description (informational)"},
                    "label": {"type": "string", "description": "Human-readable rule label", "default": ""},
                },
                "required": ["metric", "operator", "threshold", "action"],
            },
            risk_level=RiskLevel.LOW,
            handler=create_alert_rule,
            category="config",
        ),
        ToolDefinition(
            name="list_alert_rules",
            description="List all configured alert rules.",
            input_schema={"type": "object", "properties": {}, "required": []},
            risk_level=RiskLevel.READ,
            handler=list_alert_rules,
            category="config",
        ),
    ]
