"""BaseAgent — the ReAct loop using Anthropic tool_use."""

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from extensions.agentic.communication.audit_log import AuditLog
from extensions.agentic.communication.event_bus import AgentEventBus
from extensions.agentic.config import AgenticConfig
from extensions.agentic.memory.episodic import EpisodicMemory
from extensions.agentic.memory.working import WorkingMemory
from extensions.agentic.observation.models import AgentEvent
from extensions.agentic.tools.registry import RiskLevel, ToolRegistry
from extensions.agentic.communication.metrics import metrics as agent_metrics

logger = logging.getLogger(__name__)

# Human gate timeout signal (returned when gate times out)
_GATE_TIMEOUT = "__gate_timeout__"

# Limit for one answer, thinking included
_MAX_TOKENS = 16000

# Times of the model calls of the last hour. Shared by all agents: the limit is on the total.
_recent_calls: deque = deque()
_recent_calls_lock = threading.Lock()


def _may_call_model(limit: int) -> bool:
    """Count one model call, or refuse it if `limit` calls were made within the last hour."""
    now = time.monotonic()
    with _recent_calls_lock:
        while _recent_calls and now - _recent_calls[0] >= 3600:
            _recent_calls.popleft()
        if limit and len(_recent_calls) >= limit:
            return False
        _recent_calls.append(now)
        return True


@dataclass
class AgentResult:
    success: bool
    conclusion: str
    steps_taken: int = 0
    tools_called: List[str] = None
    error: Optional[str] = None
    trace_id: Optional[str] = None

    def __post_init__(self):
        if self.tools_called is None:
            self.tools_called = []


class BaseAgent:
    """
    Implements the ReAct (Reason + Act) loop against the Anthropic messages API.

    Each subclass provides:
    - self.system_prompt  (str)
    - self.model          (str, defaults to config.model)
    - optionally override _pre_run() and _post_run()
    """

    name: str = "BaseAgent"

    def __init__(
        self,
        config: AgenticConfig,
        tool_registry: ToolRegistry,
        episodic_memory: EpisodicMemory,
        event_bus: AgentEventBus,
        audit_log: AuditLog,
    ):
        self.config = config
        self.tool_registry = tool_registry
        self.episodic_memory = episodic_memory
        self.event_bus = event_bus
        self.audit_log = audit_log
        self.model = config.model
        self.system_prompt = "You are a TelegrafPy agent."

        # lazy import so module loads without anthropic installed
        self._client = None

    def _get_client(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic(api_key=self.config.anthropic_api_key)
        return self._client

    # ── Public entry point ─────────────────────────────────────────────────────

    def run(
        self,
        goal: str,
        working_memory: Optional[WorkingMemory] = None,
        tool_names: Optional[List[str]] = None,
    ) -> AgentResult:
        """
        Execute the ReAct loop for a given goal.

        Args:
            goal:          The objective for this agent run.
            working_memory: Existing session context (created fresh if None).
            tool_names:    Subset of tool registry to expose (all tools if None).
        """
        from extensions.agentic.observability.tracing import tracer, new_trace_id
        trace_id = new_trace_id()
        span = tracer.start_span(f"{self.name}.run", trace_id=trace_id, tags={"goal": goal[:80]})

        wm = working_memory or WorkingMemory(incident_id="adhoc", goal=goal)
        wm.trace_id = trace_id  # type: ignore[attr-defined]
        tools = self.tool_registry.as_anthropic_tools(tool_names)
        messages: List[Dict[str, Any]] = [{"role": "user", "content": goal}]

        # Fixed for the whole run: newer models reject a conversation whose earlier parts changed.
        # What the tools return is in the messages.
        system = self._build_system(wm)
        tools_called: List[str] = []

        for step in range(self.config.max_react_steps):
            if not _may_call_model(self.config.max_llm_calls_per_hour):
                error = (f"Limit of {self.config.max_llm_calls_per_hour} model calls per hour reached "
                         "(max_llm_calls_per_hour)")
                logger.warning("%s: %s", self.name, error)
                span.finish(error=error)
                return AgentResult(success=False, conclusion=error, steps_taken=step,
                                   tools_called=tools_called, error=error, trace_id=trace_id)
            wm.step_count = step + 1
            agent_metrics.record_react_step(self.name)
            try:
                response = self._get_client().messages.create(
                    model=self.model,
                    max_tokens=_MAX_TOKENS,
                    system=system,
                    tools=tools,
                    messages=messages,
                )
            except Exception as e:
                logger.exception("%s: LLM call failed at step %d", self.name, step)
                span.finish(error=str(e))
                return AgentResult(
                    success=False,
                    conclusion=f"LLM call failed: {e}",
                    steps_taken=step,
                    tools_called=tools_called,
                    error=str(e),
                    trace_id=trace_id,
                )

            if response.stop_reason == "end_turn":
                text = self._extract_text(response.content)
                logger.info("%s: finished in %d steps — %s", self.name, step + 1, text[:120])
                span.finish()
                return AgentResult(
                    success=True,
                    conclusion=text,
                    steps_taken=step + 1,
                    tools_called=tools_called,
                    trace_id=trace_id,
                )

            if response.stop_reason == "tool_use":
                tool_results = self._handle_tool_calls(response.content, wm, tool_names)
                tools_called.extend(
                    b.name for b in response.content if hasattr(b, "name")
                )
                messages.append({"role": "assistant", "content": response.content})
                messages.append({"role": "user", "content": tool_results})
                continue

            if response.stop_reason == "refusal":
                category = getattr(getattr(response, "stop_details", None), "category", None)
                error = "The model declined the request" + (f" ({category})" if category else "")
            elif response.stop_reason == "max_tokens":
                error = f"The model's answer was cut off at {_MAX_TOKENS} tokens"
            else:
                error = f"The model stopped unexpectedly ({response.stop_reason})"
            break
        else:
            step = self.config.max_react_steps - 1
            error = f"Reached max steps ({self.config.max_react_steps}) without resolution"

        logger.warning("%s: %s", self.name, error)
        span.finish(error=error)
        return AgentResult(success=False, conclusion=error, steps_taken=step + 1,
                           tools_called=tools_called, error=error, trace_id=trace_id)

    # ── Tool execution ─────────────────────────────────────────────────────────

    def _handle_tool_calls(self, content: list, wm: WorkingMemory,
                           allowed: Optional[List[str]] = None) -> list:
        results = []
        for block in content:
            if not hasattr(block, "type") or block.type != "tool_use":
                continue

            tool_name = block.name
            tool_args = block.input or {}

            # Only tools this agent was offered, with arguments matching the tool's schema
            if allowed is not None and tool_name not in allowed:
                error_msg = f"Tool '{tool_name}' is not available to {self.name}"
            else:
                error_msg = self.tool_registry.validate(tool_name, tool_args)
            if error_msg:
                logger.warning(f"Tool call validation failed: {tool_name} — {error_msg}")
                result_data = {"error": f"Tool call rejected: {error_msg}"}
                result_text = str(result_data)
                self.audit_log.record(self.name, tool_name, tool_args, result_data, 0.0, wm.incident_id)
                agent_metrics.record_tool_call(tool_name, self.name, False, 0.0)
                results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": result_text,
                })
                continue

            risk = self.tool_registry.get_risk(tool_name)
            if tool_name == "reconfigure_plugin" and tool_args.get("dry_run") is True:
                risk = RiskLevel.READ  # a preview changes nothing

            gate_level = RiskLevel[self.config.human_gate_risk_level]
            if self.config.dry_run_always and risk > RiskLevel.READ:
                result_data = {
                    "dry_run": True,
                    "would_call": tool_name,
                    "args": tool_args,
                    "note": "dry_run_always is set: nothing was executed",
                }
                result_text = str(result_data)
                self.audit_log.record(self.name, tool_name, tool_args, result_data, 0.0, wm.incident_id, dry_run=True)
            elif risk >= gate_level:
                outcome = self._request_human_gate(tool_name, tool_args, wm)
                agent_metrics.record_gate_request(
                    "timeout" if outcome == _GATE_TIMEOUT else ("approved" if outcome else "rejected")
                )
                if outcome == _GATE_TIMEOUT:
                    result_data = {"error": "Human approval timed out — action discarded"}
                    result_text = str(result_data)
                    agent_metrics.record_tool_call(tool_name, self.name, False, 0.0)
                elif outcome is False:
                    result_data = {"error": "Human rejected this action"}
                    result_text = str(result_data)
                    agent_metrics.record_tool_call(tool_name, self.name, False, 0.0)
                else:
                    tr = self.tool_registry.execute(tool_name, tool_args)
                    result_data = tr.to_dict()
                    result_text = str(result_data)
                    wm.add_tool_result(tool_name, tool_args, result_data, tr.duration_ms)
                    self.audit_log.record(self.name, tool_name, tool_args, result_data, tr.duration_ms, wm.incident_id)
                    agent_metrics.record_tool_call(tool_name, self.name, tr.success, tr.duration_ms / 1000.0)
            else:
                tr = self.tool_registry.execute(tool_name, tool_args)
                result_data = tr.to_dict()
                result_text = str(result_data)
                wm.add_tool_result(tool_name, tool_args, result_data, tr.duration_ms)
                self.audit_log.record(self.name, tool_name, tool_args, result_data, tr.duration_ms, wm.incident_id)
                agent_metrics.record_tool_call(tool_name, self.name, tr.success, tr.duration_ms / 1000.0)

            results.append({
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": result_text,
            })
        return results

    def _request_human_gate(self, tool_name: str, args: Dict, wm: WorkingMemory) -> Any:
        """Emit a human approval request event and wait for a response on the event bus."""
        decisions: List[Optional[AgentEvent]] = []  # only the first one counts; None: time is up
        ready = threading.Event()

        def on_decision(event: AgentEvent):
            if event.payload.get("tool") == tool_name and event.payload.get("incident_id") == wm.incident_id:
                decisions.append(event)
                if decisions[0] is event:
                    event.payload["accepted"] = True  # tells the sender that an action was waiting
                ready.set()

        self.event_bus.subscribe("human.gate.decision", on_decision)
        self.event_bus.emit(AgentEvent(
            event_type="human.gate.request",
            payload={
                "tool": tool_name,
                "args": args,
                "risk": self.tool_registry.get_risk(tool_name).value,
                "incident_id": wm.incident_id,
                "agent": self.name,
            },
            source_agent=self.name,
        ))

        ready.wait(timeout=self.config.gate_timeout_secs)
        decisions.append(None)
        self.event_bus.unsubscribe("human.gate.decision", on_decision)

        if decisions[0] is None:
            return _GATE_TIMEOUT
        return decisions[0].payload.get("approved") is True  # nothing else is a yes

    # ── Helpers ────────────────────────────────────────────────────────────────

    def _build_system(self, wm: WorkingMemory) -> str:
        return f"{self.system_prompt}\n\n--- WORKING MEMORY ---\n{wm.to_context_string()}"

    @staticmethod
    def _extract_text(content: list) -> str:
        for block in content:
            if hasattr(block, "type") and block.type == "text":
                return block.text
        return ""
