"""MonitoringAgent — continuous poll loop, emits IncidentEvents."""

import logging
import threading
import time
from typing import Set

from extensions.agentic.communication.event_bus import AgentEventBus
from extensions.agentic.config import AgenticConfig
from extensions.agentic.memory.episodic import EpisodicMemory
from extensions.agentic.memory.playbooks import PlaybookStore
from extensions.agentic.observation.models import AgentEvent, Incident, IncidentStatus
from extensions.agentic.observation.observer import SystemObserver
from extensions.agentic.communication.metrics import metrics as agent_metrics

logger = logging.getLogger(__name__)


class MonitoringAgent:
    """
    Runs on a tight poll loop (no LLM involved — uses the cheap/fast path).

    Responsibilities:
    1. Call observer.snapshot() every poll_interval_secs
    2. Run rule-based anomaly detection on each snapshot
    3. Filter out silenced/suppressed alerts and already-open duplicates
    4. Persist new incidents to EpisodicMemory
    5. Emit incident.detected events to wake the OrchestratorAgent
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

        self._running = False
        self._thread: threading.Thread = None
        self._open_incident_keys: Set[str] = set()  # dedup key = plugin:anomaly_type
        self._silenced: dict = {}  # metric → expiry_ts  (populated via event)

        # Listen for silence decisions from config tools
        self.event_bus.subscribe("alert.silenced", self._on_silence)
        self.event_bus.subscribe("incident.resolved", self._on_incident_resolved)

    # ── Lifecycle ──────────────────────────────────────────────────────────────

    def start(self) -> None:
        self._running = True
        self._thread = threading.Thread(
            target=self._poll_loop,
            name="MonitoringAgent",
            daemon=True,
        )
        self._thread.start()
        logger.info("MonitoringAgent started (interval=%ss)", self.config.poll_interval_secs)

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=10)
        logger.info("MonitoringAgent stopped")

    # ── Poll loop ──────────────────────────────────────────────────────────────

    def _poll_loop(self) -> None:
        while self._running:
            try:
                self._tick()
            except Exception:
                logger.exception("MonitoringAgent tick error")
            time.sleep(self.config.poll_interval_secs)

    def _tick(self) -> None:
        snap = self.observer.snapshot()
        agent_metrics.record_snapshot()
        incidents = self.observer.detect_anomalies(snap)

        for incident in incidents:
            if incident.severity_score < self.config.anomaly_severity_threshold:
                continue
            if self._is_silenced(incident.metric):
                logger.debug("Alert silenced for metric %s", incident.metric)
                continue

            dedup_key = f"{incident.plugin}:{incident.anomaly_type.value}"
            if dedup_key in self._open_incident_keys:
                logger.debug("Dedup: incident already open for %s", dedup_key)
                continue

            # Check for a matching playbook (fast path)
            playbook = self.playbook_store.match(incident.to_dict())
            if playbook:
                incident.tags.append(f"playbook:{playbook['name']}")

            # Persist to episodic memory
            self.episodic_memory.save(incident)
            self._open_incident_keys.add(dedup_key)
            agent_metrics.record_incident_detected(incident.severity.value, incident.anomaly_type.value)

            logger.warning(
                "Incident detected: %s [%s] severity=%.2f plugin=%s",
                incident.anomaly_type.value,
                incident.severity.value,
                incident.severity_score,
                incident.plugin,
            )

            # Wake Orchestrator
            self.event_bus.emit(AgentEvent(
                event_type="incident.detected",
                payload={
                    "incident": incident.to_dict(),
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

    def _on_incident_resolved(self, event: AgentEvent) -> None:
        resolved_key = event.payload.get("dedup_key", "")
        self._open_incident_keys.discard(resolved_key)
        logger.info("Incident resolved, cleared dedup key: %s", resolved_key)

    def _is_silenced(self, metric: str) -> bool:
        exp = self._silenced.get(metric)
        if exp is None:
            return False
        if time.time() > exp:
            del self._silenced[metric]
            return False
        return True
