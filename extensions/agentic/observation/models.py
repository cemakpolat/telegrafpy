"""Data models for system observations and incidents."""

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class Severity(Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @classmethod
    def from_score(cls, score: float) -> "Severity":
        if score >= 0.9:
            return cls.CRITICAL
        if score >= 0.7:
            return cls.HIGH
        if score >= 0.4:
            return cls.MEDIUM
        return cls.LOW


class AnomalyType(Enum):
    SPIKE = "spike"
    DROP = "drop"
    DRIFT = "drift"
    ERROR_RATE = "error_rate"
    CIRCUIT_OPEN = "circuit_open"
    QUEUE_FULL = "queue_full"
    PLUGIN_DOWN = "plugin_down"
    THROUGHPUT_DROP = "throughput_drop"
    SLOW_OUTPUT = "slow_output"
    DISK_PRESSURE = "disk_pressure"
    BAD_DATA = "bad_data"


class IncidentStatus(Enum):
    OPEN = "open"
    INVESTIGATING = "investigating"
    REMEDIATING = "remediating"
    RESOLVED = "resolved"
    ESCALATED = "escalated"
    SUPPRESSED = "suppressed"


@dataclass
class PipelineSnapshot:
    """Point-in-time snapshot of full pipeline state."""
    timestamp: float
    pipeline_state: str
    uptime_seconds: float
    metrics_collected: int
    metrics_written: int
    metrics_dropped: int
    throughput_per_second: float
    queue_size: int
    error_counts: Dict[str, int]          # total, input, processor, output
    plugin_states: Dict[str, str]         # name → state
    plugin_errors: Dict[str, int]         # name → error_count
    component_counts: Dict[str, int]      # inputs, outputs, processors, aggregators
    output_write_seconds: Dict[str, float] = field(default_factory=dict)  # active output → average write time
    disk_used: Dict[str, float] = field(default_factory=dict)  # folder the agent writes to → share of its disk in use

    def to_dict(self) -> Dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "pipeline_state": self.pipeline_state,
            "uptime_seconds": self.uptime_seconds,
            "throughput_per_second": self.throughput_per_second,
            "queue_size": self.queue_size,
            "metrics_collected": self.metrics_collected,
            "metrics_written": self.metrics_written,
            "metrics_dropped": self.metrics_dropped,
            "error_counts": self.error_counts,
            "plugin_states": self.plugin_states,
            "plugin_errors": self.plugin_errors,
            "component_counts": self.component_counts,
            "output_write_seconds": self.output_write_seconds,
            "disk_used": self.disk_used,
        }


@dataclass
class Incident:
    """A detected anomaly or system problem."""
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: float = field(default_factory=time.time)
    anomaly_type: AnomalyType = AnomalyType.SPIKE
    severity: Severity = Severity.LOW
    severity_score: float = 0.0
    plugin: str = ""
    metric: str = ""
    description: str = ""
    context: Dict[str, Any] = field(default_factory=dict)   # snapshot at time of detection
    status: IncidentStatus = IncidentStatus.OPEN
    diagnosis: Optional[str] = None
    resolution: Optional[str] = None
    resolved_at: Optional[float] = None
    tags: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "timestamp": self.timestamp,
            "anomaly_type": self.anomaly_type.value,
            "severity": self.severity.value,
            "severity_score": self.severity_score,
            "plugin": self.plugin,
            "metric": self.metric,
            "description": self.description,
            "status": self.status.value,
            "diagnosis": self.diagnosis,
            "resolution": self.resolution,
            "resolved_at": self.resolved_at,
            "tags": self.tags,
        }


@dataclass
class AgentEvent:
    """Internal event passed between agents via the event bus."""
    event_type: str                         # incident.detected | incident.diagnosed | action.taken | query.nl
    payload: Dict[str, Any]
    source_agent: str
    timestamp: float = field(default_factory=time.time)
    correlation_id: str = field(default_factory=lambda: str(uuid.uuid4()))
