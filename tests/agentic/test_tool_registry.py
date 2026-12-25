"""Unit tests for ToolRegistry."""

import time

import pytest
from extensions.agentic.tools.registry import RiskLevel, ToolDefinition, ToolRegistry


def _make_tool(name="my_tool", handler=None, risk=RiskLevel.READ, category="test"):
    return ToolDefinition(
        name=name,
        description="A test tool",
        input_schema={"type": "object", "properties": {}, "required": []},
        risk_level=risk,
        handler=handler or (lambda: {"ok": True}),
        category=category,
    )


def test_register_and_get(tool_registry):
    td = _make_tool()
    tool_registry.register(td)
    assert tool_registry.get("my_tool") is not None


def test_execute_success(tool_registry):
    tool_registry.register(_make_tool(handler=lambda: {"result": 42}))
    result = tool_registry.execute("my_tool", {})
    assert result.success is True
    assert result.data == {"result": 42}


def test_execute_unknown_tool(tool_registry):
    result = tool_registry.execute("nonexistent_xyz", {})
    assert result.success is False
    assert "Unknown" in (result.error or "")


def test_execute_bad_args(tool_registry):
    tool_registry.register(_make_tool(
        name="typed_tool",
        handler=lambda foo: foo * 2,
    ))
    result = tool_registry.execute("typed_tool", {"wrong_key": 1})
    assert result.success is False


def test_list_names_all(tool_registry):
    for name in ("tool_a", "tool_b", "tool_c"):
        tool_registry.register(_make_tool(name=name))
    names = tool_registry.list_names()
    assert set(["tool_a", "tool_b", "tool_c"]).issubset(set(names))


def test_list_names_by_category(tool_registry):
    tool_registry.register(_make_tool(name="alpha_1", category="alpha"))
    tool_registry.register(_make_tool(name="alpha_2", category="alpha"))
    tool_registry.register(_make_tool(name="beta_1", category="beta"))
    alpha = tool_registry.list_names("alpha")
    assert set(alpha) == {"alpha_1", "alpha_2"}


def test_get_risk(tool_registry):
    tool_registry.register(_make_tool(name="med_tool", risk=RiskLevel.MED))
    assert tool_registry.get_risk("med_tool") == RiskLevel.MED


def test_get_risk_unknown_defaults_high(tool_registry):
    assert tool_registry.get_risk("unknown_tool_xyz") == RiskLevel.HIGH


def test_as_anthropic_tools(tool_registry):
    tool_registry.register(_make_tool())
    tools = tool_registry.as_anthropic_tools()
    assert len(tools) >= 1
    t = tools[0]
    assert "name" in t
    assert "description" in t
    assert "input_schema" in t


def test_execution_timing(tool_registry):
    def slow():
        time.sleep(0.015)
        return "done"

    tool_registry.register(_make_tool(name="slow_tool", handler=slow))
    result = tool_registry.execute("slow_tool", {})
    assert result.success is True
    assert result.duration_ms >= 10.0


def test_risk_level_ordering():
    assert RiskLevel.HIGH >= RiskLevel.MED
    assert RiskLevel.MED >= RiskLevel.LOW
    assert RiskLevel.LOW >= RiskLevel.READ
    assert not (RiskLevel.READ >= RiskLevel.HIGH)


def test_execute_returns_tool_result_with_error_on_exception(tool_registry):
    def failing():
        raise ValueError("something went wrong")

    tool_registry.register(_make_tool(name="fail_tool", handler=failing))
    result = tool_registry.execute("fail_tool", {})
    assert result.success is False
    assert "something went wrong" in result.error
