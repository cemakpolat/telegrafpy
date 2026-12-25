"""RemediationAgent — executes fix plans safely with dry-run and human gate."""

import logging
from typing import Any, Dict, List, Optional

from extensions.agentic.agents.base_agent import AgentResult, BaseAgent
from extensions.agentic.memory.working import WorkingMemory

logger = logging.getLogger(__name__)


def _step_text(step: Any) -> str:
    """A playbook step is {tool, args} or plain text; YAML reads text with ': ' in it as a dict."""
    if not isinstance(step, dict):
        return str(step)
    if "tool" in step:
        return f"{step['tool']}({step.get('args') or {}})"
    return "; ".join(f"{k}: {v}" for k, v in step.items())

_SYSTEM_PROMPT = """You are the RemediationAgent for TelegrafPy.

You receive a diagnosis (ROOT_CAUSE + RECOMMENDATION) and must execute a safe remediation.

Rules you MUST follow:
1. Always use dry_run=true first for any reconfigure_plugin call. Show the expected diff.
2. Only proceed with the real action after verifying dry_run output looks correct.
3. After each action, use get_pipeline_stats or get_plugin_health to verify the effect.
4. If an action makes things worse, STOP and report what happened.
5. Prefer minimal, reversible changes over broad reconfigurations.
6. If the recommended fix requires human approval (HIGH risk tools), explain what you'd do
   and wait — the human gate will pause execution automatically.

Output format for your final answer:
ACTIONS_TAKEN: <bulleted list>
VERIFICATION: <what you observed after remediation>
OUTCOME: resolved | partial | failed
NOTES: <anything the human should know>
"""

_ALLOWED_TOOLS = [
    "get_pipeline_stats",
    "get_plugin_health",
    "get_buffer_state",
    "list_plugins",
    "query_metrics",
    "reconfigure_plugin",
    "pause_plugin",
    "resume_plugin",
    "restart_plugin",
    "backup_config",
    "silence_alert",
    "get_output_health",
    "reset_circuit_breaker",
    "disable_output",
    "enable_output",
    "list_healthy_outputs",
]


class RemediationAgent(BaseAgent):
    """
    Executes a remediation plan produced by DiagnosisAgent + Orchestrator.

    Safety protocol:
    1. dry_run check
    2. human gate (if risk >= gate threshold)
    3. execute
    4. verify effect
    5. rollback on failure
    """

    name = "RemediationAgent"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.model = self.config.model
        self.system_prompt = _SYSTEM_PROMPT

    def remediate(
        self,
        incident: Dict[str, Any],
        diagnosis: str,
        playbook_steps: Optional[List[Any]] = None,
    ) -> AgentResult:
        wm = WorkingMemory(
            incident_id=incident["id"],
            goal=f"Remediate incident on plugin '{incident['plugin']}': {incident['description']}",
            human_context=f"Diagnosis: {diagnosis}",
        )

        playbook_info = ""
        if playbook_steps:
            steps_str = "\n".join(f"  - {_step_text(s)}" for s in playbook_steps)
            playbook_info = f"\nSuggested playbook steps (advice; skip what your tools can't do):\n{steps_str}"

        goal = (
            f"Incident: {incident['description']}\n"
            f"Plugin: {incident['plugin']}, Anomaly: {incident['anomaly_type']}\n\n"
            f"Diagnosis:\n{diagnosis}"
            f"{playbook_info}\n\n"
            "Execute a safe remediation. Start with a dry_run, then apply if it looks correct."
        )

        result = self.run(goal=goal, working_memory=wm, tool_names=_ALLOWED_TOOLS)
        logger.info(
            "RemediationAgent completed for incident %s: success=%s steps=%d",
            incident["id"], result.success, result.steps_taken,
        )
        return result
