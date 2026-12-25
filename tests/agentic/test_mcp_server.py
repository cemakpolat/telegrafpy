"""MCP server: read-only tool exposure, key enforcement, and running without an LLM."""

import asyncio
import json
import socket
import time
import urllib.error
import urllib.request

import pytest

pytest.importorskip("mcp")
from mcp.client.client import Client  # noqa: E402

from base import Metric  # noqa: E402
from extensions.agentic.communication.audit_log import AuditLog  # noqa: E402
from extensions.agentic.communication.mcp_server import MCPServer, build_server  # noqa: E402
from extensions.agentic.config import AgenticConfig  # noqa: E402
from extensions.agentic.main import AgenticExtension  # noqa: E402
from extensions.agentic.tools.registry import RiskLevel  # noqa: E402


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for(port):
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            return
        except OSError:
            time.sleep(0.05)
    pytest.fail("MCP server did not start")


@pytest.fixture
def ext(monkeypatch, tmp_path, mock_pipeline, mock_plugin_mgr):
    """The extension with MCP on and no Anthropic key."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    config_file = tmp_path / "agent.toml"
    config_file.write_text("[global]\n")
    return AgenticExtension({
        "enabled": True, "mcp_enabled": True, "mcp_port": _free_port(),
        "poll_interval_secs": 0.05,
        "episodic_db_path": str(tmp_path / "i.db"), "audit_log_path": str(tmp_path / "a.jsonl"),
    }, mock_pipeline, mock_plugin_mgr, config_path=str(config_file))


def test_only_read_tools_are_exposed(ext):
    async def run():
        async with Client(build_server(ext.tool_registry, ext.audit_log)) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            assert names == {n for n in ext.tool_registry.list_names()
                             if ext.tool_registry.get_risk(n) == RiskLevel.READ}
            assert "get_pipeline_stats" in names
            assert not names & {"backup_config", "pause_plugin", "reconfigure_plugin"}

            # Unlisted is not enough: a direct call must be refused too
            plugin = next(iter(ext.tool_registry.get("list_plugins").handler()))
            refused = await c.call_tool("pause_plugin", {"name": plugin})
            assert refused.is_error
            assert ext.tool_registry.get("list_plugins").handler()[plugin]["state"] == "running"
            assert (await c.call_tool("query_metrics", {})).is_error  # missing argument
    asyncio.run(run())
    assert [e["tool"] for e in ext.audit_log.tail()] == ["pause_plugin", "query_metrics"]


def test_latest_metrics_over_mcp(ext):
    ext.observer.record_metrics([
        Metric("temp", {"room": "a"}, {"value": 20.5}), Metric("redis", {}, {"keyspace_hits": 7})])

    async def run():
        async with Client(build_server(ext.tool_registry, ext.audit_log)) as c:
            async def fields(**args):
                result = await c.call_tool("get_latest_metrics", args)
                return [m["fields"] for m in json.loads(result.content[0].text)["metrics"]]
            assert await fields(name="temp", tags={"room": "a"}) == [{"value": 20.5}]
            assert await fields(name="redis") == [{"keyspace_hits": 7}]
            assert (await c.call_tool("get_latest_metrics", {"limit": "x"})).is_error
    asyncio.run(run())


def test_serves_live_history_over_http_without_an_anthropic_key(ext):
    async def run():
        async with Client(f"http://127.0.0.1:{ext.config.mcp_port}/mcp") as c:
            result = await c.call_tool("query_metrics", {"field": "throughput_per_second"})
            assert not result.is_error
            return json.loads(result.content[0].text)
    ext.start()
    try:
        _wait_for(ext.config.mcp_port)
        time.sleep(0.3)
        assert asyncio.run(run())["count"] > 0
    finally:
        ext.stop()


def _post(port, headers):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/mcp", body, {
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream", **headers})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_key_and_host_are_checked(ext, tmp_path):
    port = _free_port()
    cfg = AgenticConfig(mcp_port=port, api_key_required=True, api_key="s3cret")
    server = MCPServer(cfg, ext.tool_registry, AuditLog(str(tmp_path / "b.jsonl")))
    server.start()
    try:
        _wait_for(port)
        assert _post(port, {}) == 401
        assert _post(port, {"Authorization": "Bearer wrong"}) == 401
        assert _post(port, {"Authorization": "Bearer s3cret"}) == 200
        assert _post(port, {"X-API-Key": "s3cret"}) == 200
        assert _post(port, {"X-API-Key": "s3cret", "Host": "evil.example"}) == 421
    finally:
        server.stop()


@pytest.mark.parametrize("cfg", [
    {"mcp_host": "0.0.0.0"},
    {"api_key_required": True},
])
def test_refuses_to_start_unprotected(ext, monkeypatch, cfg):
    monkeypatch.delenv("TELEGRAFPY_API_KEY", raising=False)
    server = MCPServer(AgenticConfig(mcp_port=_free_port(), **cfg), ext.tool_registry, ext.audit_log)
    server.start()
    assert server._thread is None
