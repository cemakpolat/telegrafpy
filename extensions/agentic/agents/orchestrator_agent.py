"""OrchestratorAgent — coordinates all specialist agents."""

import logging
import threading
from queue import Empty, PriorityQueue
from typing import Any, Dict, Optional, Tuple

from extensions.agentic.agents.base_agent import AgentResult
from extensions.agentic.agents.diagnosis_agent import DiagnosisAgent
from extensions.agentic.agents.remediation_agent import RemediationAgent
from extensions.agentic.agents.reporting_agent import ReportingAgent
from extensions.agentic.communication.audit_log import AuditLog
from extensions.agentic.communication.event_bus import AgentEventBus
from extensions.agentic.config import AgenticConfig
from extensions.agentic.memory.episodic import EpisodicMemory
from extensions.agentic.observation.models import AgentEvent, Incident, IncidentStatus

logger = logging.getLogger(__name__)

# Priority constants (lower = higher priority)
_PRI_CRITICAL = 0
_PRI_HIGH = 1
_PRI_MEDIUM = 2
_PRI_LOW = 3

_SEVERITY_PRIORITY = {
    "critical": _PRI_CRITICAL,
    "high": _PRI_HIGH,
    "medium": _PRI_MEDIUM,
    "low": _PRI_LOW,
}


class OrchestratorAgent:
    """
    Top-level coordinator.

    Responsibilities:
    - Subscribe to incident.detected events from MonitoringAgent
    - Maintain a priority queue of pending incidents
    - Dispatch DiagnosisAgent → RemediationAgent → ReportingAgent in sequence
    - Emit results back to the event bus for the NL interface
    - Accept ad-hoc NL queries and route to ReportingAgent
    """

    name = "OrchestratorAgent"

    def __init__(
        self,
        config: AgenticConfig,
        diagnosis_agent: DiagnosisAgent,
        remediation_agent: RemediationAgent,
        reporting_agent: ReportingAgent,
        episodic_memory: EpisodicMemory,
        event_bus: AgentEventBus,
        audit_log: AuditLog,
    ):
        self.config = config
        self.diagnosis_agent = diagnosis_agent
        self.remediation_agent = remediation_agent
        self.reporting_agent = reporting_agent
        self.episodic_memory = episodic_memory
        self.event_bus = event_bus
        self.audit_log = audit_log

        # Priority queue: (priority_int, sequence_counter, payload_dict)
        self._queue: PriorityQueue = PriorityQueue()
        self._seq = 0
        self._running = False
        self._worker_thread: Optional[threading.Thread] = None

        self.event_bus.subscribe("incident.detected", self._on_incident_detected)
        self.event_bus.subscribe("incident.cleared", self._on_incident_cleared)
        self.event_bus.subscribe("query.nl", self._on_nl_query)

    # ── Lifecycle ──────────────────────────────────────────────────────────────

    def start(self) -> None:
        self._running = True
        self._worker_thread = threading.Thread(
            target=self._work_loop,
            name="OrchestratorAgent",
            daemon=True,
        )
        self._worker_thread.start()
        logger.info("OrchestratorAgent started")

    def stop(self) -> None:
        self._running = False
        if self._worker_thread:
            self._worker_thread.join(timeout=15)
        logger.info("OrchestratorAgent stopped")

    # ── Work loop ──────────────────────────────────────────────────────────────

    def _work_loop(self) -> None:
        while self._running:
            try:
                priority, seq, task = self._queue.get(timeout=1.0)
            except Empty:
                continue
            try:
                self._dispatch(task)
            except Exception:
                logger.exception("OrchestratorAgent dispatch error for task %s", task.get("type"))

    def _dispatch(self, task: Dict[str, Any]) -> None:
        task_type = task.get("type")
        if task_type == "incident":
            incident = task["incident"]
            try:
                self._handle_incident(incident, task.get("playbook"))
            finally:
                self.event_bus.emit(AgentEvent(
                    event_type="incident.handled",
                    payload={"incident_id": incident["id"],
                             "dedup_key": f"{incident['plugin']}:{incident['anomaly_type']}"},
                    source_agent=self.name,
                    correlation_id=incident["id"],
                ))
        elif task_type == "cleared":
            self._finish_incident(task["incident_id"], task["dedup_key"])
        elif task_type == "nl_query":
            self._handle_nl_query(task["question"], task.get("context", ""), task.get("reply_event_id"))
        else:
            logger.warning("Unknown task type: %s", task_type)

    # ── Incident handling ──────────────────────────────────────────────────────

    def _handle_incident(self, incident: Dict[str, Any], playbook: Optional[Dict]) -> None:
        incident_id = incident["id"]
        stored = self.episodic_memory.get(incident_id) or {}
        if stored.get("status") == IncidentStatus.RESOLVED.value:
            logger.info("Incident %s ended before the agents looked at it", incident_id)
            return
        logger.info("Orchestrator handling incident %s: %s", incident_id, incident["description"])

        self.episodic_memory.update_status(incident_id, IncidentStatus.INVESTIGATING)
        self.event_bus.emit(AgentEvent(
            event_type="incident.status_changed",
            payload={"incident_id": incident_id, "status": "investigating"},
            source_agent=self.name,
            correlation_id=incident_id,
        ))

        # ── Step 1: Diagnose ──
        diagnosis_result = self.diagnosis_agent.diagnose(incident, (playbook or {}).get("diagnosis_hints"))
        diagnosis_text = diagnosis_result.conclusion if diagnosis_result.success else f"Diagnosis failed: {diagnosis_result.error}"

        # A failed attempt does not replace what an earlier one found
        self.episodic_memory.update_status(
            incident_id, IncidentStatus.REMEDIATING,
            diagnosis=diagnosis_text if diagnosis_result.success or not stored.get("diagnosis") else None)

        # ── Step 2: Remediate ──
        playbook_steps = (playbook or {}).get("steps") or (playbook or {}).get("remediation_steps")
        remediation_result = self.remediation_agent.remediate(incident, diagnosis_text, playbook_steps)
        resolution_text = remediation_result.conclusion if remediation_result.success else f"Remediation incomplete: {remediation_result.error}"

        # The MonitoringAgent closes the incident once the problem is really gone
        outcome = IncidentStatus.REMEDIATING if remediation_result.success else IncidentStatus.ESCALATED
        self.episodic_memory.update_status(
            incident_id, outcome,
            resolution=resolution_text if remediation_result.success or not stored.get("resolution") else None)
        logger.info("Incident %s handled → %s", incident_id, outcome.value)

    def _finish_incident(self, incident_id: str, dedup_key: str) -> None:
        """The problem is gone: write the post-mortem, if the agents worked on it, and tell clients."""
        incident = self.episodic_memory.get(incident_id) or {}
        post_mortem = ""
        if incident.get("diagnosis"):
            post_mortem = self.reporting_agent.write_post_mortem(
                incident, incident["diagnosis"], incident.get("resolution") or "none").conclusion
        self.event_bus.emit(AgentEvent(
            event_type="incident.resolved",
            payload={
                "incident_id": incident_id,
                "dedup_key": dedup_key,
                "outcome": IncidentStatus.RESOLVED.value,
                "diagnosis": incident.get("diagnosis"),
                "resolution": incident.get("resolution"),
                "post_mortem": post_mortem,
            },
            source_agent=self.name,
            correlation_id=incident_id,
        ))

    # ── NL query handling ──────────────────────────────────────────────────────

    def _handle_nl_query(self, question: str, context: str, reply_id: Optional[str]) -> None:
        result = self.reporting_agent.answer_query(question, context)
        self.event_bus.emit(AgentEvent(
            event_type="query.nl.response",
            payload={
                "reply_id": reply_id,
                "answer": result.conclusion,
                "success": result.success,
            },
            source_agent=self.name,
        ))

    def handle_query(self, question: str, context: str = "") -> AgentResult:
        """Blocking version for direct calls (e.g. from NL interface). Can take minutes."""
        return self.reporting_agent.answer_query(question, context)

    # ── Event handlers ─────────────────────────────────────────────────────────

    def _on_incident_detected(self, event: AgentEvent) -> None:
        incident = event.payload.get("incident", {})
        severity = incident.get("severity", "low")
        priority = _SEVERITY_PRIORITY.get(severity, _PRI_LOW)
        self._seq += 1
        self._queue.put((priority, self._seq, {
            "type": "incident",
            "incident": incident,
            "playbook": event.payload.get("playbook"),
        }))
        logger.info(
            "Orchestrator queued incident %s (priority=%d, queue_depth=%d)",
            incident.get("id", "?"), priority, self._queue.qsize(),
        )

    def _on_incident_cleared(self, event: AgentEvent) -> None:
        self._seq += 1
        self._queue.put((_PRI_LOW, self._seq, {"type": "cleared", **event.payload}))

    def _on_nl_query(self, event: AgentEvent) -> None:
        self._seq += 1
        self._queue.put((_PRI_LOW, self._seq, {
            "type": "nl_query",
            "question": event.payload.get("question", ""),
            "context": event.payload.get("context", ""),
            "reply_event_id": event.payload.get("reply_id"),
        }))
