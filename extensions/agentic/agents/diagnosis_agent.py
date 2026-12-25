"""DiagnosisAgent — multi-step root cause analysis using the ReAct loop."""

import json
import logging
from typing import Any, Dict, List, Optional

from extensions.agentic.agents.base_agent import AgentResult, BaseAgent
from extensions.agentic.communication.audit_log import AuditLog
from extensions.agentic.communication.event_bus import AgentEventBus
from extensions.agentic.config import AgenticConfig
from extensions.agentic.memory.episodic import EpisodicMemory
from extensions.agentic.memory.working import WorkingMemory
from extensions.agentic.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """You are the DiagnosisAgent for TelegrafPy, a metrics collection pipeline.

Your job is to identify the ROOT CAUSE of a detected incident by methodically gathering
evidence using the available tools.

Approach:
1. Start by reading the incident description and snapshot context provided.
2. Use get_pipeline_stats and get_plugin_health to get the current state.
3. Use query_metrics to inspect relevant metric time-series.
4. Use correlate_metrics to find metrics that move together.
5. Use get_anomaly_history to check if this exact pattern has been seen before.
6. Form a hypothesis, test it with tools, refine.
7. When confident, write a concise RootCause conclusion.

Output format for your final answer:
ROOT_CAUSE: <one sentence>
CONFIDENCE: <0.0–1.0>
EVIDENCE: <bullet list>
RECOMMENDATION: <what the RemediationAgent should do>

Be concise. Do not guess without evidence. If you cannot determine the root cause, say so clearly.
"""

# Tools the Diagnosis agent is allowed to use (all READ + correlate)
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
    "get_output_health",
    "list_healthy_outputs",
]


class DiagnosisAgent(BaseAgent):
    """
    Spawned by OrchestratorAgent for each incident.

    Returns a structured RootCauseReport via AgentResult.conclusion.
    Uses only READ-level tools — cannot modify the system.
    """

    name = "DiagnosisAgent"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.model = self.config.model
        self.system_prompt = _SYSTEM_PROMPT

    def diagnose(self, incident: Dict[str, Any], hints: Optional[str] = None) -> AgentResult:
        wm = WorkingMemory(
            incident_id=incident["id"],
            goal=f"Diagnose: {incident['description']}",
            human_context=f"Anomaly type: {incident['anomaly_type']}, plugin: {incident['plugin']}, severity: {incident['severity']}",
        )

        # In the goal: working memory shows only the start of long results
        snapshot = incident.get("context")
        goal = (
            f"Incident detected on plugin '{incident['plugin']}': {incident['description']}\n"
            f"Anomaly type: {incident['anomaly_type']}, severity score: {incident['severity_score']:.2f}.\n"
            + (f"Pipeline when it was detected:\n{json.dumps(snapshot, default=str)}\n" if snapshot else "")
            + (f"Playbook hints (advice, not evidence):\n{hints}\n" if hints else "")
            + "Diagnose the root cause using the available tools."
        )

        result = self.run(goal=goal, working_memory=wm, tool_names=_ALLOWED_TOOLS)
        logger.info("DiagnosisAgent completed for incident %s: success=%s", incident["id"], result.success)
        return result
