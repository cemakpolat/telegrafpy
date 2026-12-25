"""
AgenticExtension — the top-level entry point wired into ExtensionManager.

Follows the same pattern as the existing Phase 2 extensions:
- Instantiates all components
- Exposes start() / stop()
- Gracefully no-ops if anthropic is not installed, unless mcp_enabled is set: the
  MCP server and the monitoring loop need no LLM
"""

import logging
import os
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

from extensions.agentic import AGENTIC_AVAILABLE
from extensions.agentic.config import AgenticConfig
from extensions.agentic.communication.audit_log import AuditLog
from extensions.agentic.communication.event_bus import AgentEventBus
from extensions.agentic.memory.episodic import EpisodicMemory
from extensions.agentic.memory.playbooks import PlaybookStore
from extensions.agentic.memory.working import WorkingMemory
from extensions.agentic.observation.observer import SystemObserver
from extensions.agentic.tools.registry import ToolRegistry
from extensions.agentic.tools.pipeline_tools import build_pipeline_tools
from extensions.agentic.tools.metric_tools import build_metric_tools
from extensions.agentic.tools.device_tools import build_device_tools
from extensions.agentic.tools.plugin_tools import build_plugin_tools
from extensions.agentic.tools.config_tools import build_config_tools
from extensions.agentic.tools.output_tools import build_output_tools
from extensions.agentic.communication.metrics import metrics as agent_metrics
from extensions.agentic.communication.oncall import OnCallNotifier


class AgenticExtension:
    """
    Assembles the full agentic layer and wires it to the existing pipeline.

    Usage (inside ExtensionManager or agent.py):
        ext = AgenticExtension(config_dict, pipeline, plugin_manager)
        ext.start()
        ...
        ext.stop()
    """

    def __init__(
        self,
        config_dict: Dict[str, Any],
        pipeline,
        plugin_manager,
        output_manager=None,
        config_path: Optional[str] = None,
        get_devices: Callable[[], List[Dict[str, Any]]] = list,
    ):
        self._available = False    # True once the LLM agents are built
        self.observer = None
        self.monitoring_agent = None
        self.mcp_server = None

        self.config = AgenticConfig.from_dict(config_dict)
        if not self.config.enabled:
            logger.info("AgenticExtension: disabled in config (enabled=false)")
            return

        no_llm = None
        if not AGENTIC_AVAILABLE:
            no_llm = "'anthropic' package not installed. Install with: pip install anthropic"
        elif not self.config.anthropic_api_key:
            no_llm = ("no Anthropic API key. "
                      "Set ANTHROPIC_API_KEY env var or anthropic_api_key in config.")
        if no_llm and not self.config.mcp_enabled:
            logger.error("AgenticExtension disabled: %s", no_llm)
            return

        # ── Core infrastructure ────────────────────────────────────────────────
        self.event_bus = AgentEventBus()
        self.audit_log = AuditLog(self.config.audit_log_path)
        self.episodic_memory = EpisodicMemory(self.config.episodic_db_path)
        self.playbook_store = PlaybookStore(self.config.playbooks_dir)
        self.observer = SystemObserver(pipeline, plugin_manager)

        # ── Tool registry ──────────────────────────────────────────────────────
        self.tool_registry = ToolRegistry()
        self.tool_registry.register_all(
            build_pipeline_tools(pipeline, plugin_manager, self.observer)
        )
        self.tool_registry.register_all(
            build_metric_tools(self.observer, self.episodic_memory)
        )
        self.tool_registry.register_all(
            build_device_tools(self.observer, get_devices)
        )
        self.tool_registry.register_all(
            build_plugin_tools(pipeline, plugin_manager)
        )
        self.tool_registry.register_all(
            build_config_tools(config_path)
        )
        if output_manager is not None:
            self.tool_registry.register_all(
                build_output_tools(output_manager)
            )
        logger.info(
            "AgenticExtension: %d tools registered (%s)",
            len(self.tool_registry.list_names()),
            ", ".join(self.tool_registry.list_names()),
        )

        # ── No LLM needed: monitoring loop and MCP server ──────────────────────
        from extensions.agentic.agents.monitoring_agent import MonitoringAgent
        self.monitoring_agent = MonitoringAgent(
            config=self.config,
            observer=self.observer,
            episodic_memory=self.episodic_memory,
            event_bus=self.event_bus,
            playbook_store=self.playbook_store,
        )
        if self.config.mcp_enabled:
            from extensions.agentic.communication.mcp_server import MCPServer
            self.mcp_server = MCPServer(self.config, self.tool_registry, self.audit_log)

        if no_llm:
            logger.warning("AgenticExtension: monitoring and MCP only, no LLM agents: %s", no_llm)
            return
        self._available = True

        # ── Agents ─────────────────────────────────────────────────────────────
        from extensions.agentic.agents.diagnosis_agent import DiagnosisAgent
        from extensions.agentic.agents.remediation_agent import RemediationAgent
        from extensions.agentic.agents.reporting_agent import ReportingAgent
        from extensions.agentic.agents.orchestrator_agent import OrchestratorAgent

        _agent_args = (
            self.config, self.tool_registry, self.episodic_memory,
            self.event_bus, self.audit_log,
        )
        self.diagnosis_agent = DiagnosisAgent(*_agent_args)
        self.remediation_agent = RemediationAgent(*_agent_args)
        self.reporting_agent = ReportingAgent(*_agent_args)

        self.orchestrator = OrchestratorAgent(
            config=self.config,
            diagnosis_agent=self.diagnosis_agent,
            remediation_agent=self.remediation_agent,
            reporting_agent=self.reporting_agent,
            episodic_memory=self.episodic_memory,
            event_bus=self.event_bus,
            audit_log=self.audit_log,
        )

        # ── REST API + Dashboard ───────────────────────────────────────────────
        from extensions.agentic.communication.api import AgentAPI
        self.api = AgentAPI(self, host=self.config.api_host, port=self.config.api_port)

        # ── NL Interface (optional) ────────────────────────────────────────────
        self.nl_interface = None
        if self.config.nl_interface_enabled and (
            self.config.needs_key(self.config.nl_interface_host)
            or (self.config.api_key_required and not self.config.api_key)
        ):
            logger.error("NL WebSocket not started: it can approve gated actions. "
                         "Set api_key_required = true and api_key, or bind it to localhost")
        elif self.config.nl_interface_enabled:
            from extensions.agentic.communication.nl_interface import NLInterface
            self.nl_interface = NLInterface(
                host=self.config.nl_interface_host,
                port=self.config.nl_interface_port,
                query_handler=self.orchestrator.handle_query,
                event_bus=self.event_bus,
                api_key=self.config.api_key if self.config.api_key_required else None,
                allowed_origins=self.config.api_allowed_origins,
            )

    # ── Lifecycle ──────────────────────────────────────────────────────────────

    def start(self) -> None:
        if self._available:
            self.orchestrator.start()  # before monitoring, so it sees the first incident
        if self.monitoring_agent:
            self.monitoring_agent.start()
        if self.mcp_server:
            self.mcp_server.start()
        if not self._available:
            return
        logger.info("AgenticExtension starting...")
        if self.nl_interface:
            self.nl_interface.start()
        self.api.start()

        # ── Tier 2: Pushgateway ────────────────────────────────────────────────
        if self.config.pushgateway_url:
            agent_metrics.start_push(
                gateway_url=self.config.pushgateway_url,
                job=self.config.pushgateway_job,
                interval_secs=self.config.pushgateway_interval_secs,
                instance=self.config.pushgateway_instance,
            )

        # ── Tier 2: On-call notifier ───────────────────────────────────────────
        if self.config.oncall_pagerduty_routing_key or self.config.oncall_webhook_url:
            self._oncall = OnCallNotifier(self.config)
            self.event_bus.subscribe("human.gate.request", self._oncall.on_gate_request)
            logger.info(
                "On-call notifications enabled (PagerDuty=%s, webhook=%s)",
                bool(self.config.oncall_pagerduty_routing_key),
                bool(self.config.oncall_webhook_url),
            )
        else:
            self._oncall = None

        logger.info(
            "AgenticExtension started. Dashboard: http://%s:%d | NL WebSocket: ws://%s:%d",
            self.config.api_host,
            self.config.api_port,
            self.config.nl_interface_host,
            self.config.nl_interface_port,
        )

    def stop(self) -> None:
        if self.mcp_server:
            self.mcp_server.stop()
        if self.monitoring_agent:
            self.monitoring_agent.stop()
        if not self._available:
            return
        logger.info("AgenticExtension stopping...")
        self.orchestrator.stop()
        if self.nl_interface:
            self.nl_interface.stop()
        self.api.stop()
        agent_metrics.stop_push()
        logger.info("AgenticExtension stopped")

    # ── Status ─────────────────────────────────────────────────────────────────

    def get_status(self) -> Dict[str, Any]:
        if not self._available:
            return {"available": False}
        return {
            "available": True,
            "enabled": self.config.enabled,
            "model": self.config.model,
            "tools_registered": len(self.tool_registry.list_names()),
            "episodic_memory": self.episodic_memory.stats(),
            "playbooks_loaded": len(self.playbook_store.get_all()),
            "nl_interface": {
                "enabled": self.nl_interface is not None,
                "url": f"ws://{self.config.nl_interface_host}:{self.config.nl_interface_port}",
            },
        }

    def ask(self, question: str) -> str:
        """Convenience method — ask a question and get a plain-text answer."""
        if not self._available:
            return "AgenticExtension is not available."
        return self.orchestrator.handle_query(question).conclusion
