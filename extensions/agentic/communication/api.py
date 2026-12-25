"""
Agentic REST API — FastAPI app exposing agent status, incidents, audit log,
and an NL query endpoint. Includes an embedded HTML dashboard at GET /.

Phase 4 Enhancements:
- Request/Response Envelope with trace IDs
- API key authentication
- Request validation with structured errors
- Error handling middleware with correlation IDs
- OpenAPI/Swagger documentation
- Request logging middleware
"""

from base import __version__
import hmac
import json
import logging
import threading
import time
import uuid
from typing import Any, Dict, Optional, Callable

logger = logging.getLogger(__name__)

try:
    from fastapi import FastAPI, HTTPException, Header, Depends, status
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
    from pydantic import BaseModel, ValidationError
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.requests import Request
    from starlette.responses import Response
    import uvicorn
    _FASTAPI_AVAILABLE = True
except ImportError:
    _FASTAPI_AVAILABLE = False

_DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <title>TelegrafPy Agent Dashboard</title>
  <style>
    *{box-sizing:border-box;margin:0;padding:0}
    body{font-family:monospace;background:#0f1117;color:#e0e0e0;padding:20px}
    h1{color:#4a6cf7;font-size:18px;margin-bottom:16px}
    .grid{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-bottom:16px}
    .card{background:#1a1d2e;border:1px solid #2a2d3e;border-radius:8px;padding:14px}
    .card h2{font-size:13px;color:#888;margin-bottom:10px;text-transform:uppercase;letter-spacing:1px}
    .stat{display:flex;justify-content:space-between;margin:5px 0;font-size:12px}
    .stat .val{color:#4a6cf7;font-weight:bold}
    .incident{background:#1a1d2e;border:1px solid #333;border-radius:6px;padding:10px;margin:6px 0;font-size:12px}
    .incident .sev{display:inline-block;padding:2px 8px;border-radius:10px;font-size:10px;font-weight:bold;margin-left:6px}
    .sev-critical{background:#7f1d1d;color:#fca5a5}
    .sev-high{background:#78350f;color:#fcd34d}
    .sev-medium{background:#1e3a5f;color:#93c5fd}
    .sev-low{background:#1a2e1a;color:#86efac}
    .audit-entry{font-size:11px;border-bottom:1px solid #222;padding:5px 0;color:#aaa}
    .audit-entry .tool{color:#059669;font-weight:bold}
    .chat{background:#1a1d2e;border:1px solid #2a2d3e;border-radius:8px;padding:14px;margin-top:16px}
    .chat-log{height:200px;overflow-y:auto;margin-bottom:10px;font-size:12px;line-height:1.6}
    .chat-log .human{color:#93c5fd} .chat-log .agent{color:#86efac}
    .chat-input{display:flex;gap:8px}
    .chat-input input{flex:1;background:#0f1117;border:1px solid #333;border-radius:4px;padding:8px;color:#e0e0e0;font-family:monospace;font-size:12px}
    .chat-input button{background:#4a6cf7;border:none;border-radius:4px;padding:8px 16px;color:#fff;cursor:pointer;font-family:monospace}
    .badge{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px}
    .badge-ok{background:#059669} .badge-warn{background:#d97706} .badge-err{background:#dc2626}
  </style>
</head>
<body>
  <h1>⬡ TelegrafPy Agent Dashboard</h1>
  <div class="grid">
    <div class="card" id="pipeline-card">
      <h2>Pipeline</h2>
      <div id="pipeline-stats"><div class="stat"><span>Loading…</span></div></div>
    </div>
    <div class="card">
      <h2>Agent Memory</h2>
      <div id="memory-stats"><div class="stat"><span>Loading…</span></div></div>
    </div>
  </div>
  <div class="card" style="margin-bottom:16px">
    <h2>Open Incidents</h2>
    <div id="incidents">Loading…</div>
  </div>
  <div class="card" style="margin-bottom:16px">
    <h2>Recent Audit Log</h2>
    <div id="audit">Loading…</div>
  </div>
  <div class="chat">
    <h2 style="margin-bottom:10px;font-size:13px;color:#888;text-transform:uppercase;letter-spacing:1px">
      Ask the Agent
    </h2>
    <div class="chat-log" id="chat-log"></div>
    <div class="chat-input">
      <input id="chat-input" placeholder="Ask anything: 'What is the pipeline throughput?'" onkeydown="if(event.key==='Enter')sendQuery()"/>
      <button onclick="sendQuery()">Send</button>
    </div>
  </div>

<script>
const BASE = '';

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
let askedForKey = false;

// Calls the API and returns the `data` of its {success, data, error} envelope
async function api(path, opts = {}) {
  const key = sessionStorage.getItem('apiKey');
  const r = await fetch(BASE + path, {...opts, headers: {...opts.headers, ...(key ? {'X-API-Key': key} : {})}});
  if (r.status === 401 && !askedForKey) {
    askedForKey = true;
    const entered = prompt('API key');
    if (entered) { sessionStorage.setItem('apiKey', entered); return api(path, opts); }
  }
  const d = await r.json();
  if (!r.ok || !d.success) throw new Error(d.error || d.detail || r.statusText);
  return d.data;
}

async function refresh() {
  try {
    const d = await api('/api/status');
    renderPipeline(d.pipeline || {});
    renderMemory(d.memory || {});
  } catch(e) {}
  try {
    renderIncidents((await api('/api/incidents?limit=5')).incidents || []);
  } catch(e) {}
  try {
    renderAudit((await api('/api/audit?limit=8')).entries || []);
  } catch(e) {}
}

function renderPipeline(p) {
  const el = document.getElementById('pipeline-stats');
  if (!p.throughput_per_second && p.throughput_per_second !== 0) { el.innerHTML='<div class="stat"><span>No data</span></div>'; return; }
  el.innerHTML = `
    <div class="stat"><span>State</span><span class="val">${esc(p.state || '?')}</span></div>
    <div class="stat"><span>Throughput</span><span class="val">${(p.throughput_per_second||0).toFixed(1)}/s</span></div>
    <div class="stat"><span>Collected</span><span class="val">${(p.metrics_collected||0).toLocaleString()}</span></div>
    <div class="stat"><span>Written</span><span class="val">${(p.metrics_written||0).toLocaleString()}</span></div>
    <div class="stat"><span>Errors</span><span class="val">${p.errors?.total || 0}</span></div>
    <div class="stat"><span>Queue</span><span class="val">${p.queue_size || 0}</span></div>
  `;
}

function renderMemory(m) {
  const el = document.getElementById('memory-stats');
  el.innerHTML = `
    <div class="stat"><span>Total incidents</span><span class="val">${m.total || 0}</span></div>
    <div class="stat"><span>Resolved</span><span class="val">${m.resolved || 0}</span></div>
    <div class="stat"><span>Open</span><span class="val">${m.open || 0}</span></div>
    <div class="stat"><span>Playbooks</span><span class="val">${m.playbooks || 0}</span></div>
    <div class="stat"><span>Tools registered</span><span class="val">${m.tools || 0}</span></div>
  `;
}

function renderIncidents(list) {
  const el = document.getElementById('incidents');
  if (!list.length) { el.innerHTML = '<div style="color:#555;font-size:12px">No open incidents</div>'; return; }
  el.innerHTML = list.map(i => `
    <div class="incident">
      <span class="sev sev-${esc(i.severity)}">${esc(i.severity).toUpperCase()}</span>
      <strong>${esc(i.plugin)}</strong> — ${esc(i.description)}
      <div style="color:#555;font-size:10px;margin-top:4px">${esc(i.anomaly_type)} · ${new Date(i.timestamp*1000).toLocaleTimeString()} · ${esc(i.status)}</div>
    </div>
  `).join('');
}

function renderAudit(list) {
  const el = document.getElementById('audit');
  if (!list.length) { el.innerHTML = '<div style="color:#555;font-size:12px">No entries yet</div>'; return; }
  el.innerHTML = list.map(e => `
    <div class="audit-entry">
      <span class="tool">${esc(e.tool)}</span>
      <span style="color:#555"> by ${esc(e.agent)}</span>
      <span style="float:right;color:#555">${esc(e.duration_ms)}ms ${e.dry_run ? '(dry)':''}</span>
    </div>
  `).join('');
}

async function sendQuery() {
  const input = document.getElementById('chat-input');
  const log = document.getElementById('chat-log');
  const q = input.value.trim();
  if (!q) return;
  input.value = '';
  log.innerHTML += `<div class="human">You: ${esc(q)}</div>`;
  log.scrollTop = log.scrollHeight;
  try {
    const d = await api('/api/query', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({question: q})});
    log.innerHTML += `<div class="agent">Agent: ${esc(d.answer)}</div>`;
  } catch(e) {
    log.innerHTML += `<div class="agent" style="color:#dc2626">Error: ${esc(e.message)}</div>`;
  }
  log.scrollTop = log.scrollHeight;
}

refresh();
setInterval(refresh, 5000);
</script>
</body>
</html>"""


# ── Response Envelope ─────────────────────────────────────────────────────────
class ApiResponse(BaseModel):
    """Standard API response envelope with metadata."""
    success: bool
    data: Any = None
    error: Optional[str] = None
    trace_id: Optional[str] = None
    timestamp: float = 0.0

    def __init__(self, **data):
        if "timestamp" not in data:
            data["timestamp"] = time.time()
        super().__init__(**data)


# ── Request Models ─────────────────────────────────────────────────────────────
class QueryRequest(BaseModel):
    """Natural language query to the agent."""
    question: str
    context: str = ""

    class Config:
        json_schema_extra = {
            "example": {
                "question": "What is the current pipeline throughput?",
                "context": "Last 5 minutes"
            }
        }


class GateDecision(BaseModel):
    """Approve/reject a pending gate request."""
    incident_id: str
    tool: str
    approved: bool

    class Config:
        json_schema_extra = {
            "example": {
                "incident_id": "inc-12345",
                "tool": "restart_service",
                "approved": True
            }
        }


# ── Utility Functions ──────────────────────────────────────────────────────────
def new_trace_id() -> str:
    """Generate a correlation ID for request tracing."""
    return str(uuid.uuid4())[:8]


def get_client_ip(request: Request) -> str:
    """Extract client IP from request, handling proxies."""
    if request.headers.get("x-forwarded-for"):
        return request.headers["x-forwarded-for"].split(",")[0].strip()
    if request.client:
        return request.client.host
    return "unknown"


# ── Middleware ─────────────────────────────────────────────────────────────────
class ErrorHandlerMiddleware(BaseHTTPMiddleware):
    """Catch exceptions and return structured error responses with trace IDs."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        trace_id = new_trace_id()
        request.state.trace_id = trace_id
        try:
            response = await call_next(request)
            return response
        except ValidationError as e:
            logger.warning(
                "Validation error",
                extra={
                    "trace_id": trace_id,
                    "path": request.url.path,
                    "errors": e.errors(),
                },
            )
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content=ApiResponse(
                    success=False,
                    error=f"Validation error: {e.error_count()} field(s) invalid",
                    trace_id=trace_id,
                ).model_dump(),
            )
        except HTTPException as e:
            logger.warning(
                "HTTP exception",
                extra={"trace_id": trace_id, "status": e.status_code, "detail": e.detail},
            )
            return JSONResponse(
                status_code=e.status_code,
                content=ApiResponse(
                    success=False,
                    error=str(e.detail),
                    trace_id=trace_id,
                ).model_dump(),
            )
        except Exception as e:
            logger.exception(
                "Unhandled exception",
                extra={
                    "trace_id": trace_id,
                    "path": request.url.path,
                    "method": request.method,
                },
            )
            return JSONResponse(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                content=ApiResponse(
                    success=False,
                    error="Internal server error",
                    trace_id=trace_id,
                ).model_dump(),
            )


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Log all requests with method, path, status, duration, user_agent, client_ip."""

    def __init__(self, app, skip_paths=None):
        super().__init__(app)
        self.skip_paths = skip_paths or {"/health", "/metrics"}

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # Skip noisy endpoints
        if any(request.url.path.startswith(p) for p in self.skip_paths):
            return await call_next(request)

        start_time = time.time()
        trace_id = getattr(request.state, "trace_id", "unknown")
        client_ip = get_client_ip(request)
        user_agent = request.headers.get("user-agent", "unknown")

        response = await call_next(request)

        duration_ms = (time.time() - start_time) * 1000
        logger.info(
            "HTTP request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": round(duration_ms, 2),
                "user_agent": user_agent,
                "client_ip": client_ip,
                "trace_id": trace_id,
            },
        )
        return response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add security headers to all responses."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        return response


# ── Dependencies ───────────────────────────────────────────────────────────────
def make_api_key_dep(expected_key: str) -> Callable:
    """Create a dependency that validates API key from X-API-Key header."""

    async def verify_api_key(x_api_key: str = Header(default="")) -> None:
        if not hmac.compare_digest(x_api_key.encode(), expected_key.encode()):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing X-API-Key header",
            )

    return verify_api_key


async def verify_api_key_optional(x_api_key: str = Header(default="")) -> Optional[str]:
    """Optional API key validation (always succeeds, returns key or None)."""
    return x_api_key if x_api_key else None


def create_api_app(agentic_ext) -> "FastAPI":
    """Create and return a FastAPI app wired to an AgenticExtension instance.

    Adds:
    - Request/response envelope with trace IDs
    - API key authentication
    - Structured error handling
    - Request logging middleware
    - OpenAPI documentation
    """

    app = FastAPI(
        title="TelegrafPy Agentic API",
        version=__version__,
        description="LLM-driven agent API for autonomous pipeline monitoring and remediation",
    )

    cfg = agentic_ext.config

    # ── Middleware Stack (bottom-up order) ──────────────────────────────────
    # 1. Error handler (outermost — catches all exceptions)
    app.add_middleware(ErrorHandlerMiddleware)

    # 2. Request logging
    app.add_middleware(RequestLoggingMiddleware, skip_paths={"/health", "/metrics"})

    # 3. Security headers
    app.add_middleware(SecurityHeadersMiddleware)

    # 4. Rate limiter
    from extensions.agentic.security.rate_limiter import RateLimitMiddleware

    app.add_middleware(
        RateLimitMiddleware,
        rate=cfg.api_rate_limit_rps,
        burst=cfg.api_rate_limit_burst,
    )

    # 5. CORS (innermost — handles preflight)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.api_allowed_origins,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-API-Key"],
    )

    # ── API Key Dependency ─────────────────────────────────────────────────────
    if cfg.api_key_required and not cfg.api_key:
        raise ValueError("api_key_required is set but no api_key is configured "
                         "(set api_key or TELEGRAFPY_API_KEY)")

    _api_key_dep = None    # read endpoints
    _write_dep = None      # /api/query and /api/gate, which make the agent act
    if cfg.api_key_required:
        _api_key_dep = _write_dep = Depends(make_api_key_dep(cfg.api_key))
        logger.info("API key authentication enabled")
    elif cfg.needs_key(cfg.api_host):
        async def _refuse() -> None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Disabled: the API is reachable from the network without an API key. "
                       "Set api_key_required = true and api_key.",
            )
        _write_dep = Depends(_refuse)
        logger.warning("Agent API on %s has no API key: /api/query and /api/gate are disabled",
                       cfg.api_host)

    # ── Dashboard ──────────────────────────────────────────────────────────────
    @app.get("/", response_class=HTMLResponse, tags=["Dashboard"])
    async def dashboard():
        """Serve the interactive agent dashboard."""
        return HTMLResponse(content=_DASHBOARD_HTML)

    # ── Agent Status & Monitoring ──────────────────────────────────────────────
    @app.get("/api/status", response_model=ApiResponse, tags=["Status"])
    async def get_status(api_key_dep=_api_key_dep) -> ApiResponse:
        """Get current pipeline and agent status.

        Returns pipeline metrics, agent memory stats, and configuration.
        Requires API key if `api_key_required=true`.
        """
        trace_id = new_trace_id()
        snap = agentic_ext.observer.snapshot()
        mem_stats = agentic_ext.episodic_memory.stats()

        data = {
            "pipeline": snap.to_dict(),
            "memory": {
                **mem_stats,
                "playbooks": len(agentic_ext.playbook_store.get_all()),
                "tools": len(agentic_ext.tool_registry.list_names()),
            },
            "agents": {
                "model": agentic_ext.config.model,
                "max_react_steps": agentic_ext.config.max_react_steps,
            },
        }
        return ApiResponse(success=True, data=data, trace_id=trace_id)

    @app.get("/api/incidents", response_model=ApiResponse, tags=["Incidents"])
    async def get_incidents(
        limit: int = 20, status: str = "", api_key_dep=_api_key_dep
    ) -> ApiResponse:
        """List open incidents, or those with a given status.

        Query parameters:
        - `limit`: Maximum incidents to return (default 20)
        - `status`: Only this status, e.g. `resolved` (empty = all open ones)

        Returns incidents list and total count.
        """
        trace_id = new_trace_id()
        memory = agentic_ext.episodic_memory
        incidents = memory.list_by_status(status) if status else memory.list_open()

        data = {
            "incidents": incidents[:limit],
            "total": len(incidents),
            "limit": limit,
        }
        return ApiResponse(success=True, data=data, trace_id=trace_id)

    @app.get("/api/audit", response_model=ApiResponse, tags=["Audit"])
    async def get_audit(limit: int = 50, api_key_dep=_api_key_dep) -> ApiResponse:
        """Get audit log entries.

        Query parameters:
        - `limit`: Maximum entries to return (default 50)

        Returns recent tool executions with timing and dry-run status.
        """
        trace_id = new_trace_id()
        entries = agentic_ext.audit_log.tail(limit)

        data = {"entries": entries, "count": len(entries), "limit": limit}
        return ApiResponse(success=True, data=data, trace_id=trace_id)

    # ── Agent Interface ────────────────────────────────────────────────────────
    @app.post("/api/query", response_model=ApiResponse, tags=["Query"])
    def query(  # not async: it blocks for as long as the agent works, so it needs its own thread
        req: QueryRequest, api_key_dep=_write_dep
    ) -> ApiResponse:
        """Ask the agent a natural-language question.

        Request body:
        - `question` (required): The question to ask the agent
        - `context` (optional): Additional context for the query

        Returns the agent's answer and trace ID for debugging; 500 if the agent failed.
        """
        trace_id = new_trace_id()
        result = agentic_ext.orchestrator.handle_query(req.question, req.context)
        if not result.success:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=result.conclusion
            )

        data = {
            "question": req.question,
            "answer": result.conclusion,
            "context_provided": bool(req.context),
        }
        return ApiResponse(success=True, data=data, trace_id=trace_id)

    @app.post("/api/gate", response_model=ApiResponse, tags=["Gate"])
    async def gate_decision(
        decision: GateDecision, api_key_dep=_write_dep
    ) -> ApiResponse:
        """Approve or reject a pending human gate request.

        Request body:
        - `incident_id`: The incident ID requiring approval
        - `tool`: The tool being approved
        - `approved`: Boolean decision

        Emits a gate decision event to the agent for processing.
        404 if no agent waits for this decision (any more).
        """
        trace_id = new_trace_id()
        from extensions.agentic.observation.models import AgentEvent

        event = AgentEvent(
            event_type="human.gate.decision",
            payload={
                "incident_id": decision.incident_id,
                "tool": decision.tool,
                "approved": decision.approved,
            },
            source_agent="Human/API",
        )
        agentic_ext.event_bus.emit(event)
        if not event.payload.get("accepted"):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No agent is waiting for this decision: wrong incident or tool, "
                       "already decided, or the time was up",
            )

        data = {
            "incident_id": decision.incident_id,
            "tool": decision.tool,
            "verdict": "approved" if decision.approved else "rejected",
        }
        return ApiResponse(success=True, data=data, trace_id=trace_id)

    # ── Registry & Configuration ───────────────────────────────────────────────
    @app.get("/api/tools", response_model=ApiResponse, tags=["Tools"])
    async def list_tools(
        category: str = "", api_key_dep=_api_key_dep
    ) -> ApiResponse:
        """List registered tools.

        Query parameters:
        - `category`: Filter by tool category (empty = all)

        Returns tools with risk levels and categories.
        """
        trace_id = new_trace_id()
        names = agentic_ext.tool_registry.list_names(category or None)
        tools = [
            {
                "name": n,
                "risk": agentic_ext.tool_registry.get_risk(n).value,
                "category": agentic_ext.tool_registry.get(n).category,
            }
            for n in names
        ]

        data = {"tools": tools, "count": len(tools)}
        return ApiResponse(success=True, data=data, trace_id=trace_id)

    @app.get("/api/playbooks", response_model=ApiResponse, tags=["Playbooks"])
    async def list_playbooks(api_key_dep=_api_key_dep) -> ApiResponse:
        """List configured playbooks.

        Returns playbook names and match rules.
        """
        trace_id = new_trace_id()
        pbs = agentic_ext.playbook_store.get_all()

        data = {
            "playbooks": [{"name": p.get("name"), "match": p.get("match")} for p in pbs],
            "count": len(pbs),
        }
        return ApiResponse(success=True, data=data, trace_id=trace_id)

    # ── Observability ─────────────────────────────────────────────────────────
    @app.get("/metrics", tags=["Metrics"])
    async def prometheus_metrics():
        """Export Prometheus metrics in text format.

        Returns metrics in OpenMetrics format (Prometheus 0.0.4+).
        """
        from extensions.agentic.communication.metrics import metrics as agent_metrics

        return PlainTextResponse(
            content=agent_metrics.render_prometheus(),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    from extensions.agentic.observability.health import HealthChecker

    checker = HealthChecker(agentic_ext)  # one for all requests: it knows since when the agent runs

    @app.get("/health", tags=["Health"])
    async def health():
        """Health check endpoint for liveness/readiness probes.

        Returns 200 if healthy, 503 if unhealthy.
        Skipped from request logging to reduce noise.
        """
        result = checker.check()
        status_code = 503 if result["status"] == "unhealthy" else 200
        return JSONResponse(content=result, status_code=status_code)

    @app.get("/api/metrics/summary", response_model=ApiResponse, tags=["Metrics"])
    async def metrics_summary(api_key_dep=_api_key_dep) -> ApiResponse:
        """Get a summary of agent metrics.

        Returns metrics as a structured object (not Prometheus format).
        """
        trace_id = new_trace_id()
        from extensions.agentic.communication.metrics import metrics as agent_metrics

        return ApiResponse(
            success=True, data=agent_metrics.as_dict(), trace_id=trace_id
        )

    @app.get("/api/traces/{trace_id}", response_model=ApiResponse, tags=["Tracing"])
    async def get_trace(trace_id: str, api_key_dep=_api_key_dep) -> ApiResponse:
        """Retrieve trace spans by trace ID.

        Returns all spans associated with a trace for debugging request flows.
        Returns 404 if trace not found.
        """
        from extensions.agentic.observability.tracing import tracer

        spans = tracer.export_trace(trace_id)
        if not spans:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Trace {trace_id} not found",
            )

        data = {"trace_id": trace_id, "spans": spans, "count": len(spans)}
        return ApiResponse(success=True, data=data, trace_id=new_trace_id())

    return app


class AgentAPI:
    """Runs the FastAPI app in a background daemon thread."""

    def __init__(self, agentic_ext, host: str = "0.0.0.0", port: int = 8080):
        self._host = host
        self._port = port
        self._agentic_ext = agentic_ext
        self._thread: Optional[threading.Thread] = None
        self._app = None

    def start(self) -> None:
        if not _FASTAPI_AVAILABLE:
            logger.warning("FastAPI/uvicorn not installed — REST API disabled. pip install fastapi uvicorn")
            return
        try:
            self._app = create_api_app(self._agentic_ext)
        except ValueError as e:
            logger.error("Agent REST API not started: %s", e)
            return
        self._thread = threading.Thread(target=self._serve, name="AgentAPI", daemon=True)
        self._thread.start()
        logger.info("Agent REST API started: http://%s:%d", self._host, self._port)

    def _serve(self) -> None:
        uvicorn.run(self._app, host=self._host, port=self._port, log_level="warning")

    def stop(self) -> None:
        # uvicorn in a daemon thread stops when main exits
        logger.info("Agent REST API stopped")
