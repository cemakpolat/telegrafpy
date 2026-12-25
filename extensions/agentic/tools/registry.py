"""Tool registry — the complete set of actions agents can take."""

import logging
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class RiskLevel(Enum):
    READ = "READ"
    LOW = "LOW"
    MED = "MED"
    HIGH = "HIGH"

    def __ge__(self, other: "RiskLevel") -> bool:
        order = [RiskLevel.READ, RiskLevel.LOW, RiskLevel.MED, RiskLevel.HIGH]
        return order.index(self) >= order.index(other)

    def __gt__(self, other: "RiskLevel") -> bool:
        order = [RiskLevel.READ, RiskLevel.LOW, RiskLevel.MED, RiskLevel.HIGH]
        return order.index(self) > order.index(other)


@dataclass
class ToolDefinition:
    name: str
    description: str
    input_schema: Dict[str, Any]    # JSON Schema for Anthropic tool_use
    risk_level: RiskLevel
    handler: Callable[..., Any]
    category: str = "general"


@dataclass
class ToolResult:
    success: bool
    data: Any
    error: Optional[str] = None
    duration_ms: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "data": self.data,
            "error": self.error,
            "duration_ms": round(self.duration_ms, 2),
        }


class ToolRegistry:
    """
    Central registry for all tools available to agents.

    Responsibilities:
    - Register tool definitions with metadata (name, schema, risk level)
    - Produce the Anthropic API-compatible tools list for LLM calls
    - Execute tools with timing and error isolation
    - Enforce human gate threshold (caller decides whether to block)
    """

    def __init__(self):
        self._tools: Dict[str, ToolDefinition] = {}

    # ── Registration ───────────────────────────────────────────────────────────

    def register(self, tool: ToolDefinition) -> None:
        self._tools[tool.name] = tool
        logger.debug("Registered tool: %s [%s]", tool.name, tool.risk_level.value)

    def register_all(self, tools: List[ToolDefinition]) -> None:
        for t in tools:
            self.register(t)

    # ── Query ──────────────────────────────────────────────────────────────────

    def get(self, name: str) -> Optional[ToolDefinition]:
        return self._tools.get(name)

    def get_risk(self, name: str) -> RiskLevel:
        t = self._tools.get(name)
        return t.risk_level if t else RiskLevel.HIGH

    def list_names(self, category: Optional[str] = None) -> List[str]:
        if category:
            return [n for n, t in self._tools.items() if t.category == category]
        return list(self._tools.keys())

    def as_anthropic_tools(self, names: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        """Return tools in the format expected by the Anthropic messages API."""
        tools = [t for n, t in self._tools.items() if names is None or n in names]
        return [
            {
                "name": t.name,
                "description": t.description,
                "input_schema": t.input_schema,
            }
            for t in tools
        ]

    def validate(self, name: str, args: Dict[str, Any]) -> Optional[str]:
        """Why a call must be rejected (unknown tool, or arguments that do not match
        the tool's input schema), or None if it may run."""
        tool = self._tools.get(name)
        if tool is None:
            return f"Unknown tool: {name}"
        missing = [a for a in tool.input_schema.get("required", []) if a not in args]
        if missing:
            return f"Tool '{name}' requires parameter(s): {', '.join(missing)}"
        unexpected = [a for a in args if a not in tool.input_schema.get("properties", {})]
        if unexpected:
            return f"Tool '{name}' has unexpected parameter(s): {', '.join(unexpected)}"
        return None

    # ── Execution ──────────────────────────────────────────────────────────────

    def execute(self, name: str, args: Dict[str, Any]) -> ToolResult:
        """
        Execute a registered tool.  Returns ToolResult — never raises.
        Caller is responsible for checking risk level before calling this.
        """
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(success=False, data=None, error=f"Unknown tool: {name}")

        t0 = time.time()
        try:
            result = tool.handler(**args)
            duration_ms = (time.time() - t0) * 1000
            return ToolResult(success=True, data=result, duration_ms=duration_ms)
        except TypeError as e:
            duration_ms = (time.time() - t0) * 1000
            return ToolResult(success=False, data=None, error=f"Bad arguments: {e}", duration_ms=duration_ms)
        except Exception as e:
            duration_ms = (time.time() - t0) * 1000
            logger.exception("Tool %s raised an error", name)
            return ToolResult(success=False, data=None, error=str(e), duration_ms=duration_ms)
