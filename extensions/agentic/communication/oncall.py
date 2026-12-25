"""On-call notification — fires when a HIGH-risk human gate request is raised.

Two backends:
  - PagerDuty Events API v2 (routing_key required)
  - Generic webhook POST (Slack-compatible payload; works with Teams, PagerDuty webhooks, etc.)

Both are best-effort: a failure to notify is logged but never blocks agent execution.

Usage (called automatically from AgenticExtension.start()):
    notifier = OnCallNotifier(config)
    event_bus.subscribe("human.gate.request", notifier.on_gate_request)
"""

import json
import logging
import socket
import time
import urllib.error
import urllib.request
from typing import Any, Dict

from extensions.agentic.config import AgenticConfig
from extensions.agentic.observation.models import AgentEvent

logger = logging.getLogger(__name__)

_PAGERDUTY_EVENTS_V2 = "https://events.pagerduty.com/v2/enqueue"


class OnCallNotifier:
    """Listens for human.gate.request events and fires on-call notifications."""

    def __init__(self, config: AgenticConfig):
        self.config = config
        self._hostname = socket.gethostname()

    # ── Event bus subscriber ───────────────────────────────────────────────────

    def on_gate_request(self, event: AgentEvent) -> None:
        """Called by the event bus whenever a gate request is emitted."""
        payload = event.payload
        tool      = payload.get("tool", "unknown")
        risk      = payload.get("risk", "HIGH")
        incident  = payload.get("incident_id", "—")
        agent     = payload.get("agent", "RemediationAgent")
        args      = payload.get("args", {})

        summary = (
            f"[TelegrafPy] Human approval required — {agent} wants to call `{tool}` "
            f"(risk={risk}) for incident {incident} on {self._hostname}"
        )
        detail = {
            "host":        self._hostname,
            "incident_id": incident,
            "agent":       agent,
            "tool":        tool,
            "risk":        risk,
            "args":        args,
            "approve_url": f"POST /api/gate {{incident_id: '{incident}', tool: '{tool}', approved: true}}",
        }

        if self.config.oncall_pagerduty_routing_key:
            self._fire_pagerduty(summary, detail, incident)

        if self.config.oncall_webhook_url:
            self._fire_webhook(summary, detail)

    # ── PagerDuty ─────────────────────────────────────────────────────────────

    def _fire_pagerduty(self, summary: str, detail: Dict[str, Any], dedup_key: str) -> None:
        """Send a PagerDuty Events API v2 trigger."""
        body = {
            "routing_key": self.config.oncall_pagerduty_routing_key,
            "event_action": "trigger",
            "dedup_key": f"telegrafpy-gate-{dedup_key}",
            "payload": {
                "summary":   summary,
                "source":    self._hostname,
                "severity":  "warning",
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "custom_details": detail,
            },
            "links": [],
        }
        self._post(_PAGERDUTY_EVENTS_V2, body, timeout=self.config.oncall_webhook_timeout_secs)
        logger.info("PagerDuty alert triggered for gate request (incident=%s)", dedup_key)

    # ── Generic webhook (Slack-compatible) ────────────────────────────────────

    def _fire_webhook(self, summary: str, detail: Dict[str, Any]) -> None:
        """POST a Slack-compatible JSON payload to the configured webhook URL."""
        # Slack incoming webhook format — also accepted by Teams connectors and most
        # generic alerting receivers.
        args_text = "\n".join(f"  • `{k}`: `{v}`" for k, v in detail.get("args", {}).items())
        body = {
            "text": summary,
            "attachments": [
                {
                    "color": "#ff9900",
                    "fields": [
                        {"title": "Tool",        "value": detail.get("tool"),        "short": True},
                        {"title": "Risk",        "value": detail.get("risk"),        "short": True},
                        {"title": "Agent",       "value": detail.get("agent"),       "short": True},
                        {"title": "Incident",    "value": detail.get("incident_id"), "short": True},
                        {"title": "Host",        "value": detail.get("host"),        "short": True},
                        {"title": "Args",        "value": args_text or "—",         "short": False},
                        {"title": "Approve via", "value": f"`{detail.get('approve_url')}`", "short": False},
                    ],
                    "footer": "TelegrafPy On-Call",
                }
            ],
        }
        self._post(self.config.oncall_webhook_url, body, timeout=self.config.oncall_webhook_timeout_secs)
        logger.info("On-call webhook fired for gate request")

    # ── HTTP helper ───────────────────────────────────────────────────────────

    def _post(self, url: str, body: Dict[str, Any], timeout: float) -> None:
        """POST JSON to a URL. Never raises — logs errors instead."""
        try:
            data = json.dumps(body).encode()
            req = urllib.request.Request(
                url, data=data, method="POST",
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = resp.status
                if status not in (200, 201, 202):
                    logger.warning("On-call webhook returned unexpected status %s", status)
        except urllib.error.HTTPError as exc:
            logger.warning("On-call POST HTTP error %s → %s", exc.code, url)
        except Exception as exc:
            logger.warning("On-call POST failed (%s) → %s", exc, url)
