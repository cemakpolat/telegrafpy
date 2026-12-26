"""Agentic extension configuration."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from core.secret_manager import unresolved


@dataclass
class AgenticConfig:
    enabled: bool = False

    # LLM models
    model: str = "claude-sonnet-4-6"
    anthropic_api_key: Optional[str] = None

    # Human approval gate — actions at or above this risk level pause for human confirmation
    # Values: LOW | MED | HIGH  (HIGH = only most destructive actions need approval)
    human_gate_risk_level: str = "HIGH"
    gate_timeout_secs: int = 300

    # Monitoring agent
    poll_interval_secs: int = 30
    anomaly_severity_threshold: float = 0.6

    # Memory
    episodic_db_path: str = "./data/incidents.db"
    playbooks_dir: str = str(Path(__file__).resolve().parent / "playbooks")  # the bundled ones

    # Safety
    max_react_steps: int = 12
    max_llm_calls_per_hour: int = 100       # all agents and questions together; 0 = no limit
    dry_run_always: bool = False
    audit_log_path: str = "./data/agent_audit.jsonl"

    # NL WebSocket interface
    nl_interface_enabled: bool = True
    nl_interface_host: str = "localhost"
    nl_interface_port: int = 8765

    # REST API + dashboard
    api_host: str = "127.0.0.1"             # "0.0.0.0" to expose it; then set an API key
    api_port: int = 8080

    # MCP server: read-only tools for external agents (needs no Anthropic key)
    mcp_enabled: bool = False
    mcp_host: str = "127.0.0.1"             # any other host requires api_key_required
    mcp_port: int = 8081

    # Security
    api_rate_limit_rps: float = 10.0
    api_rate_limit_burst: int = 30
    api_allowed_origins: List[str] = field(default_factory=list)  # cross-origin callers; the dashboard needs none
    api_key_required: bool = False
    api_key: Optional[str] = None

    # Prometheus Pushgateway — keeps metrics alive across restarts (leave empty to disable)
    pushgateway_url: str = ""               # e.g. "http://pushgateway:9091"
    pushgateway_job: str = "telegrafpy"
    pushgateway_interval_secs: float = 15.0
    pushgateway_instance: str = ""          # defaults to hostname

    # On-call integration — notified when a HIGH-risk human gate request fires
    oncall_pagerduty_routing_key: str = ""  # PagerDuty Events API v2 integration key
    oncall_webhook_url: str = ""            # generic POST webhook (Slack, Teams, etc.)
    oncall_webhook_timeout_secs: float = 5.0

    def __post_init__(self):
        if not self.anthropic_api_key:
            self.anthropic_api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not self.api_key:
            self.api_key = os.environ.get("TELEGRAFPY_API_KEY")
        if not self.oncall_pagerduty_routing_key:
            self.oncall_pagerduty_routing_key = os.environ.get("PAGERDUTY_ROUTING_KEY", "")
        if not self.oncall_webhook_url:
            self.oncall_webhook_url = os.environ.get("ONCALL_WEBHOOK_URL", "")

    def needs_key(self, host: str) -> bool:
        """True if listening on `host` would expose agent actions without a key."""
        return not self.api_key_required and host not in ("127.0.0.1", "localhost", "::1")

    @classmethod
    def from_dict(cls, d: dict) -> "AgenticConfig":
        known = {k for k in cls.__dataclass_fields__}
        settings = {k: v for k, v in d.items() if k in known}
        if unresolved(settings.get("anthropic_api_key")):
            del settings["anthropic_api_key"]  # the MCP server runs without it
        if settings.get("enabled") and (missing := unresolved(settings)):
            # A missing api_key would make its own text, which is in the config, the key
            raise ValueError(f"secret not found: {', '.join(missing)}")
        return cls(**settings)
