"""Tool-call safety: schema validation, per-agent tool lists, dry run, the human
gate, config-backup paths, and API key enforcement."""

import asyncio
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from extensions.agentic.agents import diagnosis_agent, remediation_agent, reporting_agent
from extensions.agentic.agents.base_agent import AgentResult, BaseAgent
from extensions.agentic.communication.audit_log import AuditLog
from extensions.agentic.config import AgenticConfig
from extensions.agentic.memory.working import WorkingMemory
from extensions.agentic.tools.config_tools import build_config_tools
from extensions.agentic.tools.metric_tools import build_metric_tools
from extensions.agentic.tools.output_tools import build_output_tools
from extensions.agentic.tools.pipeline_tools import build_pipeline_tools
from extensions.agentic.tools.plugin_tools import build_plugin_tools
from extensions.agentic.tools.registry import RiskLevel, ToolRegistry


@pytest.fixture
def registry(mock_pipeline, mock_plugin_mgr, tmp_path):
    config_file = tmp_path / "agent.toml"
    config_file.write_text("[global]\n")
    reg = ToolRegistry()
    for tools in (
        build_pipeline_tools(mock_pipeline, mock_plugin_mgr, MagicMock()),
        build_metric_tools(MagicMock(), MagicMock()),
        build_plugin_tools(mock_pipeline, mock_plugin_mgr),
        build_config_tools(str(config_file), backup_dir=str(tmp_path / "backups")),
        build_output_tools(MagicMock()),
    ):
        reg.register_all(tools)
    return reg


def make_agent(registry, event_bus, tmp_path, **config):
    cfg = AgenticConfig(enabled=True, anthropic_api_key="x", gate_timeout_secs=0, **config)
    return BaseAgent(cfg, registry, MagicMock(), event_bus, AuditLog(str(tmp_path / "audit.jsonl")))


def call(agent, name, args, allowed=None):
    block = SimpleNamespace(type="tool_use", id="t1", name=name, input=args)
    return agent._handle_tool_calls([block], WorkingMemory(incident_id="i1", goal="g"), allowed)[0]["content"]


def test_every_agent_tool_is_registered_and_callable(registry):
    for module in (diagnosis_agent, remediation_agent, reporting_agent):
        for name in module._ALLOWED_TOOLS:
            tool = registry.get(name)
            assert tool is not None, f"{module.__name__} offers unregistered tool {name}"
            required = {a: "x" for a in tool.input_schema.get("required", [])}
            assert registry.validate(name, required) is None


def test_validate_rejects_bad_calls(registry):
    assert "Unknown tool" in registry.validate("rm_rf", {})
    assert "requires" in registry.validate("pause_plugin", {})
    assert "unexpected" in registry.validate("pause_plugin", {"name": "cpu", "force": True})


def test_agent_cannot_call_a_tool_it_was_not_offered(registry, event_bus, tmp_path):
    agent = make_agent(registry, event_bus, tmp_path)
    assert "not available" in call(agent, "pause_plugin", {"name": "cpu"}, allowed=["list_plugins"])


def test_dry_run_always_executes_nothing(registry, event_bus, tmp_path, mock_plugin_mgr):
    mock_plugin_mgr.pause_plugin = MagicMock()
    agent = make_agent(registry, event_bus, tmp_path, dry_run_always=True)
    assert "'dry_run': True" in call(agent, "pause_plugin", {"name": "cpu"})
    assert "'dry_run': True" in call(agent, "backup_config", {})  # writes a file
    mock_plugin_mgr.pause_plugin.assert_not_called()
    assert "'success': True" in call(agent, "list_plugins", {})  # READ tools still run


def test_reconfigure_is_gated_but_its_preview_is_not(registry, event_bus, tmp_path, mock_plugin_mgr):
    assert registry.get_risk("reconfigure_plugin") is RiskLevel.HIGH
    name, info = next(iter(mock_plugin_mgr.get_all_plugins().items()))
    info.instance = SimpleNamespace(interval=5, _secret=1, gather=lambda: [])  # the mock has no instance
    agent = make_agent(registry, event_bus, tmp_path)
    change = {"interval": 10, "_secret": 2, "gather": "x"}
    assert "timed out" in call(agent, "reconfigure_plugin", {"name": name, "params": change})
    assert info.instance.interval == 5
    preview = call(agent, "reconfigure_plugin", {"name": name, "params": change, "dry_run": True})
    assert "'interval': {'old': 5, 'new': 10}" in preview
    assert "'unsupported': ['_secret', 'gather']" in preview  # private state and methods are off limits


def test_config_backup_paths_stay_in_backup_dir(registry, tmp_path):
    backup = registry.execute("backup_config", {"label": "../../evil"}).data
    assert backup["success"] and (tmp_path / "backups") in __import__("pathlib").Path(backup["backup_path"]).parents
    assert ".." not in backup["backup_path"]
    assert not registry.execute("rollback_config", {"backup_filename": "../agent.toml"}).data["success"]


def test_only_a_clear_yes_in_time_approves(registry, event_bus, tmp_path, mock_plugin_mgr):
    from extensions.agentic.communication.nl_interface import NLInterface

    ws = NLInterface("127.0.0.1", 0, None, event_bus)
    base, server = serve(event_bus)
    agent = make_agent(registry, event_bus, tmp_path)
    decision = {"incident_id": "i1", "tool": "reconfigure_plugin"}
    interval = mock_plugin_mgr.get_plugin_info("input_cpu").instance

    def decide(approved):
        sent = []

        async def send(text):
            sent.append(json.loads(text)["verdict"])
        asyncio.run(ws._handle_message(SimpleNamespace(send=send),
                                       {"type": "gate_decision", **decision, "approved": approved}, "c"))
        return sent[0]

    def run(answer, value):
        """Let the agent ask for approval; returns its tool result and what `answer` returned."""
        replies = []
        on_request = lambda event: replies.append(answer())
        event_bus.subscribe("human.gate.request", on_request)
        try:
            return call(agent, "reconfigure_plugin", {"name": "input_cpu", "params": {"interval": value}}), replies[0]
        finally:
            event_bus.unsubscribe("human.gate.request", on_request)

    try:
        for no in (None, "no", 1, False):
            text, reply = run(lambda: decide(no), 99)
            assert "rejected" in text and reply == "rejected" and interval.interval == 10
        text, reply = run(lambda: (decide(True), decide(False)), 20)  # the first one counts
        assert "'success': True" in text and reply == ("approved", "not_waiting") and interval.interval == 20
        text, reply = run(lambda: status_of(base + "/api/gate", {**decision, "approved": True}), 30)
        assert "'success': True" in text and reply == 200 and interval.interval == 30
        # Nobody waits any more
        assert decide(True) == "not_waiting"
        assert status_of(base + "/api/gate", {**decision, "approved": True}) == 404
    finally:
        server.should_exit = True


# ── API key enforcement ───────────────────────────────────────────────────────

def serve(event_bus=None, answer=None, **config):
    """Run the API on a free local port; returns (base_url, server)."""
    uvicorn = pytest.importorskip("uvicorn")
    from extensions.agentic.communication.api import create_api_app

    ext = MagicMock()
    ext.config = AgenticConfig(enabled=True, anthropic_api_key="x", **config)
    ext.audit_log.tail.return_value = []
    ext.event_bus = event_bus or ext.event_bus
    ext.orchestrator.handle_query = answer or (lambda q, c: AgentResult(success=True, conclusion="ok"))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_api_app(ext), host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.01)
    return f"http://127.0.0.1:{port}", server


def status_of(url, body=None, key=None):
    headers = {"Content-Type": "application/json", **({"X-API-Key": key} if key else {})}
    data = json.dumps(body).encode() if body is not None else None
    try:
        return urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers)).status
    except urllib.error.HTTPError as e:
        return e.code


def test_api_key_is_enforced():
    base, server = serve(api_key_required=True, api_key="secret")
    try:
        assert status_of(base + "/api/audit") == 401
        assert status_of(base + "/api/audit", key="wrong") == 401
        assert status_of(base + "/api/audit", key="secret") == 200
        assert status_of(base + "/api/query", {"question": "q"}) == 401
        assert status_of(base + "/api/query", {"question": "q"}, key="secret") == 200
    finally:
        server.should_exit = True


def test_network_exposed_api_without_key_cannot_act():
    base, server = serve(api_host="0.0.0.0")
    try:
        assert status_of(base + "/api/audit") == 200
        assert status_of(base + "/api/query", {"question": "q"}) == 403
        assert status_of(base + "/api/gate", {"incident_id": "i", "tool": "t", "approved": True}) == 403
    finally:
        server.should_exit = True


def test_required_key_that_is_missing_refuses_to_start(monkeypatch):
    pytest.importorskip("fastapi")
    from extensions.agentic.communication.api import create_api_app

    monkeypatch.delenv("TELEGRAFPY_API_KEY", raising=False)
    ext = MagicMock()
    ext.config = AgenticConfig(enabled=True, anthropic_api_key="x", api_key_required=True)
    with pytest.raises(ValueError):
        create_api_app(ext)


# ── NL WebSocket ──────────────────────────────────────────────────────────────

def test_websocket_checks_key_and_origin(event_bus):
    pytest.importorskip("websockets.sync.client")
    from websockets.exceptions import ConnectionClosed, InvalidStatus
    from websockets.sync.client import connect

    from extensions.agentic.communication.nl_interface import NLInterface

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    nl = NLInterface("127.0.0.1", port, lambda q, c: "ok", event_bus,
                     api_key="secret", allowed_origins=["https://ok.example"])
    nl.start()
    deadline = time.time() + 5
    while nl._server is None and time.time() < deadline:
        time.sleep(0.01)
    url, good = f"ws://127.0.0.1:{port}", {"X-API-Key": "secret"}

    for origin in (None, "https://ok.example"):
        with connect(url, additional_headers=good, origin=origin) as ws:
            assert json.loads(ws.recv())["type"] == "welcome"
    with pytest.raises(InvalidStatus):
        connect(url, additional_headers=good, origin="https://evil.example")
    with connect(url) as ws, pytest.raises(ConnectionClosed):
        ws.recv()
    nl.stop()


def test_a_question_blocks_nothing_and_its_failure_is_reported(event_bus):
    pytest.importorskip("websockets.sync.client")
    from websockets.sync.client import connect

    from extensions.agentic.communication.nl_interface import NLInterface

    asked, go_on = threading.Event(), threading.Event()

    def answer(question, context):
        asked.set()
        assert go_on.wait(10)
        return AgentResult(success=question == "good", conclusion="the reason")

    base, server = serve(event_bus, answer)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    nl = NLInterface("127.0.0.1", port, answer, event_bus)
    nl.start()
    deadline = time.time() + 5
    while nl._server is None and time.time() < deadline:
        time.sleep(0.01)
    try:
        statuses = []
        question = threading.Thread(target=lambda: statuses.append(status_of(base + "/api/query", {"question": "bad"})))
        question.start()
        assert asked.wait(5)
        assert status_of(base + "/api/gate", {"incident_id": "i", "tool": "t", "approved": True}) == 404
        assert question.is_alive()                                     # answered while the question waits
        with connect(f"ws://127.0.0.1:{port}") as ws:
            def receive():
                return json.loads(ws.recv(timeout=5))
            assert receive()["type"] == "welcome"
            ws.send(json.dumps({"type": "query", "text": "good", "id": "1"}))
            ws.send(json.dumps({"type": "gate_decision", "incident_id": "i", "tool": "t", "approved": True}))
            assert receive()["type"] == "gate_ack"
            go_on.set()
            assert receive() == {"type": "response", "id": "1", "text": "the reason", "success": True}
            ws.send(json.dumps({"type": "query", "question": "bad", "request_id": "2"}))  # as documented before
            assert receive() == {"type": "response", "id": "2", "text": "the reason", "success": False}
            for bad in ("5", "no json", '{"type": "query"}'):
                ws.send(bad)
                assert receive()["type"] == "error"
        question.join(5)
        assert statuses == [500]
    finally:
        go_on.set()
        server.should_exit = True
        nl.stop()


def test_health_sees_the_monitoring_agent():
    from extensions.agentic.observability.health import HealthChecker

    ext = MagicMock()
    for thread, expected in ((None, "stopped"), (threading.current_thread(), "ok"), (threading.Thread(), "stopped")):
        ext.monitoring_agent = SimpleNamespace(_thread=thread)
        assert HealthChecker(ext).check()["checks"]["monitoring_agent"]["status"] == expected


def test_exposed_listener_needs_a_key():
    assert AgenticConfig().needs_key("0.0.0.0")
    assert not AgenticConfig().needs_key("localhost")
    assert not AgenticConfig(api_key_required=True).needs_key("0.0.0.0")
