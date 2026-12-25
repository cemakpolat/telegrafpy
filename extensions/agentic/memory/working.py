"""In-process working memory for a single agent investigation session."""

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class ToolResult:
    tool: str
    args: Dict[str, Any]
    result: Any
    ts: float = field(default_factory=time.time)
    duration_ms: float = 0.0


@dataclass
class Hypothesis:
    text: str
    confidence: float = 0.0
    evidence: List[str] = field(default_factory=list)
    refuted: bool = False


@dataclass
class WorkingMemory:
    """
    Ephemeral context for one investigation session (one incident).

    Passed as structured context to the LLM on each ReAct step.
    Pruned automatically when approaching token limit — oldest tool results dropped first.
    """

    incident_id: str
    goal: str
    hypothesis_stack: List[Hypothesis] = field(default_factory=list)
    tool_results: List[ToolResult] = field(default_factory=list)
    current_plan: Optional[str] = None
    human_context: str = ""            # any text the human has added via NL interface
    step_count: int = 0

    # Soft cap: prune oldest tool_results when len > max_results
    max_tool_results: int = 20

    def add_tool_result(self, tool: str, args: Dict[str, Any], result: Any, duration_ms: float = 0.0) -> None:
        self.tool_results.append(ToolResult(tool=tool, args=args, result=result, duration_ms=duration_ms))
        if len(self.tool_results) > self.max_tool_results:
            self.tool_results.pop(0)

    def add_hypothesis(self, text: str, confidence: float = 0.5) -> Hypothesis:
        h = Hypothesis(text=text, confidence=confidence)
        self.hypothesis_stack.append(h)
        return h

    def to_context_string(self) -> str:
        """Render working memory as a compact string for the LLM system prompt."""
        lines = [
            f"INCIDENT: {self.incident_id}",
            f"GOAL: {self.goal}",
            f"STEP: {self.step_count}",
        ]
        if self.human_context:
            lines.append(f"HUMAN NOTE: {self.human_context}")
        if self.hypothesis_stack:
            lines.append("HYPOTHESES:")
            for h in self.hypothesis_stack:
                tag = "✗" if h.refuted else f"{h.confidence:.0%}"
                lines.append(f"  [{tag}] {h.text}")
        if self.tool_results:
            lines.append(f"RECENT TOOL RESULTS (last {len(self.tool_results)}):")
            for tr in self.tool_results[-8:]:
                result_str = str(tr.result)
                if len(result_str) > 300:
                    result_str = result_str[:300] + "…"
                lines.append(f"  {tr.tool}({tr.args}) → {result_str}")
        return "\n".join(lines)
