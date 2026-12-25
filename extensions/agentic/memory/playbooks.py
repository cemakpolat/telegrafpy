"""YAML-based remediation playbooks — fast-path for known incident patterns."""

import logging
import os
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

try:
    import yaml
    _YAML_AVAILABLE = True
except ImportError:
    _YAML_AVAILABLE = False


class PlaybookStore:
    """
    Loads YAML playbooks from a directory and matches them against incidents.

    Playbook format:
        name: plugin_down
        match:
          anomaly_type: plugin_down   # a value of AnomalyType
          operator: ">="              # >=, <=, >, <, ==
          threshold: 0.5              # compared with the severity score, 0 to 1
        diagnosis_hints: |            # for the DiagnosisAgent
          How long has it been down?
        remediation_steps:            # for the RemediationAgent: text or {tool, args}
          - Attempt a restart

    Playbooks are advice. Approval depends only on each tool's risk level and
    human_gate_risk_level: human_gate and confidence_required are not read.
    """

    def __init__(self, playbooks_dir: str):
        self._dir = playbooks_dir
        self._playbooks: List[Dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if not _YAML_AVAILABLE:
            logger.warning("PyYAML not installed — playbooks disabled")
            return
        if not os.path.isdir(self._dir):
            logger.warning("Playbooks dir not found: %s", self._dir)
            return
        for fname in os.listdir(self._dir):
            if not fname.endswith((".yaml", ".yml")):
                continue
            path = os.path.join(self._dir, fname)
            try:
                with open(path) as fh:
                    pb = yaml.safe_load(fh)
                if pb and isinstance(pb, dict):
                    self._playbooks.append(pb)
                    logger.info("Loaded playbook: %s", pb.get("name", fname))
            except Exception:
                logger.exception("Failed to load playbook %s", path)

    def match(self, incident_dict: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Return the first matching playbook for an incident, or None.
        Matching is done against incident.metric and the playbook's operator/threshold.
        """
        metric_val = incident_dict.get("severity_score", 0.0)
        incident_metric = incident_dict.get("metric", "")

        for pb in self._playbooks:
            m = pb.get("match", {})
            if m.get("metric") and m["metric"] != incident_metric:
                continue
            if m.get("anomaly_type") and m["anomaly_type"] != incident_dict.get("anomaly_type"):
                continue
            if m.get("operator") and m.get("threshold") is not None:
                if not self._eval_operator(metric_val, m["operator"], float(m["threshold"])):
                    continue
            return pb
        return None

    @staticmethod
    def _eval_operator(value: float, op: str, threshold: float) -> bool:
        return {
            ">=": value >= threshold,
            "<=": value <= threshold,
            ">": value > threshold,
            "<": value < threshold,
            "==": value == threshold,
        }.get(op, False)

    def get_all(self) -> List[Dict[str, Any]]:
        return list(self._playbooks)

    def reload(self) -> None:
        self._playbooks.clear()
        self._load()
