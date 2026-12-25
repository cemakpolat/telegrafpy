"""MCP server: lets external agents (Claude Code, Claude Desktop, any MCP client)
query this agent's live state. Requires: pip install "mcp>=2,<3"

Read-only on purpose. Only RiskLevel.READ tools are listed or callable, because the
human gate and dry-run checks live in BaseAgent, not in ToolRegistry.execute().
Move those into one shared path before exposing anything above READ here.
"""

import asyncio
import hmac
import json
import logging
import threading
from typing import Optional

from extensions.agentic.communication.audit_log import AuditLog
from extensions.agentic.communication.metrics import metrics as agent_metrics
from extensions.agentic.config import AgenticConfig
from extensions.agentic.security.sanitizer import sanitizer
from extensions.agentic.tools.registry import RiskLevel, ToolRegistry

logger = logging.getLogger(__name__)

try:
    import uvicorn
    import mcp_types as types
    from mcp.server.lowlevel import Server
    MCP_AVAILABLE = True
except ImportError:
    MCP_AVAILABLE = False

CALLER = "mcp"


def build_server(registry: ToolRegistry, audit_log: AuditLog) -> "Server":
    """An MCP server offering the registry's READ tools."""

    def error(message: str) -> "types.CallToolResult":
        return types.CallToolResult(content=[types.TextContent(type="text", text=message)], is_error=True)

    async def list_tools(ctx, params):
        return types.ListToolsResult(tools=[
            types.Tool(
                name=t["name"],
                description=t["description"],
                input_schema=t["input_schema"],
                annotations=types.ToolAnnotations(read_only_hint=True),
            )
            for t in registry.as_anthropic_tools()
            if registry.get_risk(t["name"]) == RiskLevel.READ
        ])

    async def call_tool(ctx, params):
        name, args = params.name, params.arguments or {}
        problem = registry.validate(name, args)
        if not problem and registry.get_risk(name) != RiskLevel.READ:
            problem = f"Tool '{name}' changes state and is not available over MCP"
        if problem:
            audit_log.record(CALLER, name, args, {"error": f"Tool call rejected: {problem}"})
            return error(problem)

        result = await asyncio.to_thread(registry.execute, name, args)
        audit_log.record(CALLER, name, args, result.to_dict(), result.duration_ms)
        agent_metrics.record_tool_call(name, CALLER, result.success, result.duration_ms / 1000.0)
        if not result.success:
            return error(sanitizer.scrub_string(result.error or "Tool failed"))
        text = json.dumps(sanitizer.sanitize(result.data, keep_numbers=True), default=str)
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)])

    return Server(
        "telegrafpy",
        instructions="Read-only view of a running telegrafpy metrics agent: pipeline and plugin "
                     "health, output status, the latest collected metrics, described devices with "
                     "their readings, and past incidents.",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


def require_key(app, key: str):
    """ASGI wrapper: HTTP requests need `Authorization: Bearer <key>` or `X-API-Key: <key>`."""

    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            given = headers.get(b"x-api-key", b"")
            scheme, _, token = headers.get(b"authorization", b"").partition(b" ")
            if scheme.lower() == b"bearer":
                given = token.strip()
            if not hmac.compare_digest(given, key.encode()):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"www-authenticate", b"Bearer")]})
                await send({"type": "http.response.body", "body": b"Invalid or missing API key"})
                return
        await app(scope, receive, send)

    return wrapped


class MCPServer:
    """Serves build_server() over streamable HTTP at /mcp, in a daemon thread."""

    def __init__(self, config: AgenticConfig, registry: ToolRegistry, audit_log: AuditLog):
        self._config = config
        self._registry = registry
        self._audit_log = audit_log
        self._server: Optional["uvicorn.Server"] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        cfg = self._config
        if not MCP_AVAILABLE:
            logger.error('MCP server not started: pip install "mcp>=2,<3"')
            return
        if cfg.needs_key(cfg.mcp_host):
            logger.error("MCP server not started: %s is reachable from the network. "
                         "Set api_key_required = true and api_key.", cfg.mcp_host)
            return
        if cfg.api_key_required and not cfg.api_key:
            logger.error("MCP server not started: api_key_required is set but no api_key is "
                         "configured (set api_key or TELEGRAFPY_API_KEY)")
            return

        # On loopback the SDK also checks Host/Origin, which stops DNS rebinding from a browser.
        app = build_server(self._registry, self._audit_log).streamable_http_app(
            host=cfg.mcp_host, stateless_http=True, json_response=True)
        if cfg.api_key_required:
            app = require_key(app, cfg.api_key)
        self._server = uvicorn.Server(uvicorn.Config(
            app, host=cfg.mcp_host, port=cfg.mcp_port, log_level="warning"))
        self._thread = threading.Thread(target=self._server.run, name="MCPServer", daemon=True)
        self._thread.start()
        logger.info("MCP server starting on http://%s:%d/mcp", cfg.mcp_host, cfg.mcp_port)

    def stop(self) -> None:
        if self._server:
            self._server.should_exit = True
            self._thread.join(timeout=5)
