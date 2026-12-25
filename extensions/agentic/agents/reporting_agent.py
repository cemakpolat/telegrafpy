"""ReportingAgent — answers NL queries and generates incident summaries."""

import logging
from typing import Any, Dict, Optional

from extensions.agentic.agents.base_agent import AgentResult, BaseAgent
from extensions.agentic.memory.working import WorkingMemory

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """You are the ReportingAgent for TelegrafPy — a metrics collection pipeline.

You answer human questions about the system state in plain English.
You also write incident post-mortems and daily health summaries.

Guidelines:
- Be factual. Use tool results to support statements.
- Be concise — operators want short answers, not essays.
- When you don't know something, say so and suggest what tool to check.
- Format numbers neatly (e.g. "1,234 metrics/sec", "45.2%", "~3 minutes").
- For incident reports include: what happened, root cause, what was done, current state.
"""

_ALLOWED_TOOLS = [
    "get_pipeline_stats",
    "get_plugin_health",
    "get_buffer_state",
    "get_pipeline_status",
    "query_metrics",
    "correlate_metrics",
    "get_anomaly_history",
    "get_incident_detail",
    "list_plugins",
    "list_silenced_alerts",
    "list_alert_rules",
]


class ReportingAgent(BaseAgent):
    """
    Handles two use cases:
    1. Ad-hoc NL queries from the human via the WebSocket interface.
    2. Post-incident summaries requested by OrchestratorAgent.
    """

    name = "ReportingAgent"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.model = self.config.model
        self.system_prompt = _SYSTEM_PROMPT

    def answer_query(self, question: str, human_context: str = "") -> AgentResult:
        """Respond to a free-form human question about the pipeline."""
        wm = WorkingMemory(
            incident_id="nl_query",
            goal=question,
            human_context=human_context,
        )
        return self.run(goal=question, working_memory=wm, tool_names=_ALLOWED_TOOLS)

    def write_post_mortem(self, incident: Dict[str, Any], diagnosis: str, remediation: str) -> AgentResult:
        """Generate a structured post-mortem for a resolved incident."""
        wm = WorkingMemory(
            incident_id=incident["id"],
            goal="Write a post-mortem for the resolved incident",
        )
        goal = (
            f"Write a concise post-mortem for this resolved incident.\n\n"
            f"Incident: {incident['description']}\n"
            f"Plugin: {incident['plugin']}, Type: {incident['anomaly_type']}\n"
            f"Severity: {incident['severity']}\n\n"
            f"Diagnosis:\n{diagnosis}\n\n"
            f"Remediation:\n{remediation}\n\n"
            "Include: summary, timeline, root cause, actions taken, lessons learned."
        )
        return self.run(goal=goal, working_memory=wm, tool_names=_ALLOWED_TOOLS)

    def daily_summary(self) -> AgentResult:
        """Generate a daily pipeline health summary."""
        wm = WorkingMemory(incident_id="daily_summary", goal="Daily health summary")
        goal = (
            "Generate a daily health summary for the TelegrafPy pipeline. "
            "Include: overall health, throughput, error rate, any open incidents, "
            "plugin states, and any recommendations for the operator."
        )
        return self.run(goal=goal, working_memory=wm, tool_names=_ALLOWED_TOOLS)
