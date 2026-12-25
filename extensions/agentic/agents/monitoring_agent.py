"""MonitoringAgent — continuous poll loop, emits IncidentEvents."""

import logging
import threading
import time
from dataclasses import dataclass
from typing import Dict, Optional

from extensions.agentic.communication.event_bus import AgentEventBus
from extensions.agentic.config import AgenticConfig
from extensions.agentic.memory.episodic import EpisodicMemory
from extensions.agentic.memory.playbooks import PlaybookStore
from extensions.agentic.observation.models import AgentEvent, IncidentStatus
from extensions.agentic.observation.observer import SystemObserver
from extensions.agentic.communication.metrics import metrics as agent_metrics

logger = logging.getLogger(__name__)

_CLEAN_POLLS = 3                 # an incident is over after this many polls without the problem
_FIRST_RETRY_SECS = 15 * 60      # wait before the agents look at a lasting problem again,
_MAX_RETRY_SECS = 4 * 3600       # doubled after every attempt up to this


@dataclass
class _Problem:
    """What is known about one plugin + anomaly type. Kept after the incident ended, so that
    a problem that keeps coming back does not start the agents each time."""
    incident_id: Optional[str] = None      # None = no open incident
    clean_polls: int = 0
    attempts: int = 0
    next_attempt: float = 0.0              # time.monotonic(); inf while the agents work on it


class MonitoringAgent:
    """
    Runs on a tight poll loop (no LLM involved — uses the cheap/fast path).

    Responsibilities:
    1. Call observer.snapshot() every poll_interval_secs
    2. Run rule-based anomaly detection on each snapshot
    3. Filter out silenced/suppressed alerts and already-open duplicates
    4. Persist new incidents to EpisodicMemory
    5. Emit incident.detected events to wake the OrchestratorAgent, again after a growing
       pause while the problem lasts
    6. Close an incident once its problem is gone, and only then
    """

    name = "MonitoringAgent"

    def __init__(
        self,
        config: AgenticConfig,
        observer: SystemObserver,
        episodic_memory: EpisodicMemory,
        event_bus: AgentEventBus,
        playbook_store: PlaybookStore,
    ):
        self.config = config
        self.observer = observer
        self.episodic_memory = episodic_memory
        self.event_bus = event_bus
        self.playbook_store = playbook_store

        self._stop = threading.Event()
        self._thread: threading.Thread = None
        self._problems: Dict[str, _Problem] = {}  # key = plugin:anomaly_type
        self._silenced: dict = {}  # metric → expiry_ts  (populated via event)

        # Listen for silence decisions from config tools
        self.event_bus.subscribe("alert.silenced", self._on_silence)
        self.event_bus.subscribe("incident.handled", self._on_incident_handled)

    # ── Lifecycle ──────────────────────────────────────────────────────────────

    def start(self) -> None:
        self._restore_open_incidents()
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._poll_loop,
            name="MonitoringAgent",
            daemon=True,
        )
        self._thread.start()
        logger.info("MonitoringAgent started (interval=%ss)", self.config.poll_interval_secs)

    def stop(self) -> None:
        self._stop.set()  # also ends the wait between two polls
        if self._thread:
            self._thread.join(timeout=10)
        logger.info("MonitoringAgent stopped")

    def _restore_open_incidents(self) -> None:
        """Continue with the incidents that were open when the agent stopped."""
        for row in self.episodic_memory.list_open():  # newest first
            key = f"{row['plugin']}:{row['anomaly_type']}"
            if key in self._problems:
                self.episodic_memory.update_status(row["id"], IncidentStatus.SUPPRESSED)
                continue
            self._problems[key] = _Problem(row["id"], next_attempt=time.monotonic() + _FIRST_RETRY_SECS)
            agent_metrics.incidents_open.inc()

    # ── Poll loop ──────────────────────────────────────────────────────────────

    def _poll_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception:
                logger.exception("MonitoringAgent tick error")
            self._stop.wait(self.config.poll_interval_secs)

    def _tick(self) -> None:
        snap = self.observer.snapshot()
        agent_metrics.record_snapshot()
        incidents = self.observer.detect_anomalies(snap)

        present = {f"{i.plugin}:{i.anomaly_type.value}" for i in incidents}
        for key, problem in self._problems.items():
            if problem.incident_id is None:
                continue
            problem.clean_polls = 0 if key in present else problem.clean_polls + 1
            if problem.clean_polls >= _CLEAN_POLLS:
                self._close(key, problem)

        for incident in incidents:
            if incident.severity_score < self.config.anomaly_severity_threshold:
                continue
            if self._is_silenced(incident.metric):
                logger.debug("Alert silenced for metric %s", incident.metric)
                continue

            dedup_key = f"{incident.plugin}:{incident.anomaly_type.value}"
            problem = self._problems.setdefault(dedup_key, _Problem())
            is_new = problem.incident_id is None
            due = time.monotonic() >= problem.next_attempt
            if not is_new and not due:
                logger.debug("Dedup: incident already open for %s", dedup_key)
                continue

            # Check for a matching playbook (fast path)
            playbook = self.playbook_store.match(incident.to_dict())
            if playbook:
                incident.tags.append(f"playbook:{playbook['name']}")

            if is_new:
                # Persist to episodic memory
                self.episodic_memory.save(incident)
                problem.incident_id = incident.id
                problem.clean_polls = 0
                agent_metrics.record_incident_detected(incident.severity.value, incident.anomaly_type.value)
                logger.warning(
                    "Incident detected: %s [%s] severity=%.2f plugin=%s%s",
                    incident.anomaly_type.value,
                    incident.severity.value,
                    incident.severity_score,
                    incident.plugin,
                    "" if due else " (came back soon: the agents wait before the next attempt)",
                )
                if not due:
                    continue
                problem.attempts = 0
            else:
                incident.id = problem.incident_id
                logger.warning("Incident %s still there: %s", incident.id, incident.description)
            problem.next_attempt = float("inf")  # until the orchestrator reports back

            # Wake Orchestrator
            self.event_bus.emit(AgentEvent(
                event_type="incident.detected",
                payload={
                    "incident": {**incident.to_dict(), "context": incident.context},
                    "playbook": playbook,
                },
                source_agent=self.name,
                correlation_id=incident.id,
            ))

    # ── Event handlers ─────────────────────────────────────────────────────────

    def _on_silence(self, event: AgentEvent) -> None:
        metric = event.payload.get("metric", "")
        duration = event.payload.get("duration_secs", 300)
        self._silenced[metric] = time.time() + duration
        logger.info("Alert silenced for metric '%s' (%ds)", metric, duration)

    def _on_incident_handled(self, event: AgentEvent) -> None:
        problem = self._problems.get(event.payload.get("dedup_key", ""))
        if problem:
            wait = min(_FIRST_RETRY_SECS * 2 ** problem.attempts, _MAX_RETRY_SECS)
            problem.attempts += 1
            problem.next_attempt = time.monotonic() + wait

    def _close(self, key: str, problem: _Problem) -> None:
        incident_id, problem.incident_id = problem.incident_id, None
        self.episodic_memory.update_status(incident_id, IncidentStatus.RESOLVED)
        agent_metrics.record_incident_resolved()
        logger.info("Incident %s is over: %s not seen for %d polls", incident_id, key, _CLEAN_POLLS)
        self.event_bus.emit(AgentEvent(
            event_type="incident.cleared",
            payload={"incident_id": incident_id, "dedup_key": key},
            source_agent=self.name,
            correlation_id=incident_id,
        ))

    def _is_silenced(self, metric: str) -> bool:
        exp = self._silenced.get(metric)
        if exp is None:
            return False
        if time.time() > exp:
            del self._silenced[metric]
            return False
        return True
