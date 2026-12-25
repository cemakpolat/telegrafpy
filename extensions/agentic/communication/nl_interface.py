"""WebSocket-based natural language interface for human ↔ agent conversation."""

import asyncio
import hmac
import json
import logging
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional

from extensions.agentic.observation.models import AgentEvent

logger = logging.getLogger(__name__)

try:
    import websockets
    _WS_AVAILABLE = True
except ImportError:
    _WS_AVAILABLE = False


class NLInterface:
    """
    Exposes a WebSocket endpoint where humans can:
    - Ask free-form questions ("why is latency high?")
    - Approve/reject human gate requests
    - Receive incident notifications in real time

    Protocol (JSON over WebSocket):
    Client → Server:
      {"type": "query", "text": "...", "id": "..."}
      {"type": "gate_decision", "incident_id": "...", "tool": "...", "approved": true}

    Server → Client:
      {"type": "response", "id": "...", "text": "...", "success": true}
      {"type": "incident", "data": {...}}
      {"type": "gate_request", "incident_id": "...", "tool": "...", "args": {...}, "risk": "HIGH"}
    """

    def __init__(
        self,
        host: str,
        port: int,
        query_handler: Callable[[str, str], Any],  # returns an AgentResult
        event_bus,
        api_key: Optional[str] = None,
        allowed_origins: Optional[List[str]] = None,
    ):
        """
        api_key:         when set, clients must send it as an X-API-Key header.
        allowed_origins: web origins that may connect ("*" for any). Browsers do not
                         apply CORS to WebSockets, so without this check any web page
                         could approve gates on a localhost server. Clients that send
                         no Origin header (CLI tools) are not affected.
        """
        self._host = host
        self._port = port
        self._query_handler = query_handler
        self._api_key = api_key
        origins = allowed_origins or []
        self._origins = None if "*" in origins else [None, *origins]
        self._event_bus = event_bus
        self._clients: Dict[str, Any] = {}  # conn_id → websocket
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._server = None

        # Subscribe to events that should be pushed to connected clients
        event_bus.subscribe("incident.detected", self._forward_to_clients("incident"))
        event_bus.subscribe("incident.resolved", self._forward_to_clients("incident_resolved"))
        event_bus.subscribe("human.gate.request", self._forward_gate_request)

    # ── Lifecycle ──────────────────────────────────────────────────────────────

    def start(self) -> None:
        if not _WS_AVAILABLE:
            logger.warning("websockets not installed — NL interface disabled")
            return
        self._thread = threading.Thread(target=self._run_loop, name="NLInterface", daemon=True)
        self._thread.start()
        logger.info("NL WebSocket interface starting on ws://%s:%d", self._host, self._port)

    def stop(self) -> None:
        if self._loop and self._server:
            self._loop.call_soon_threadsafe(self._server.close)
        logger.info("NL interface stopped")

    # ── Asyncio loop ───────────────────────────────────────────────────────────

    def _run_loop(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._serve())

    async def _serve(self) -> None:
        async with websockets.serve(
            self._handle_client, self._host, self._port, origins=self._origins
        ) as server:
            self._server = server
            await asyncio.Future()  # run forever

    async def _handle_client(self, websocket, path: str = "/") -> None:
        if self._api_key:
            # websockets >= 14 has .request.headers, older versions .request_headers
            request = getattr(websocket, "request", None)
            headers = request.headers if request else websocket.request_headers
            if not hmac.compare_digest(headers.get("X-API-Key", "").encode(), self._api_key.encode()):
                await websocket.close(1008, "Invalid or missing X-API-Key header")
                return

        conn_id = str(uuid.uuid4())[:8]
        self._clients[conn_id] = websocket
        logger.info("NL client connected: %s", conn_id)

        await websocket.send(json.dumps({
            "type": "welcome",
            "text": "Connected to TelegrafPy Agent. Ask me anything about the pipeline.",
        }))

        tasks: set = set()

        def done(task) -> None:
            tasks.discard(task)
            if not task.cancelled() and task.exception():
                logger.error("NL client %s error", conn_id, exc_info=task.exception())

        try:
            async for raw in websocket:
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    msg = None
                if not isinstance(msg, dict):
                    await websocket.send(json.dumps({"type": "error", "text": "Invalid JSON"}))
                    continue
                # As a task: an approval must not wait until a question is answered
                task = asyncio.create_task(self._handle_message(websocket, msg, conn_id))
                tasks.add(task)
                task.add_done_callback(done)
        except Exception:
            logger.exception("NL client %s error", conn_id)
        finally:
            for task in list(tasks):
                task.cancel()
            del self._clients[conn_id]
            logger.info("NL client disconnected: %s", conn_id)

    async def _handle_message(self, websocket, msg: Dict, conn_id: str) -> None:
        msg_type = msg.get("type", "query")
        # request_id and question: names that the documentation used up to 1.2.1
        msg_id = msg.get("id") or msg.get("request_id") or str(uuid.uuid4())[:8]

        if msg_type == "query":
            question = msg.get("text") or msg.get("question")
            if not isinstance(question, str) or not question.strip():
                await websocket.send(json.dumps({"type": "error", "id": msg_id, "text": "The question is empty"}))
                return
            # Run in executor to avoid blocking the event loop
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(None, self._query_handler, question, "")
            await websocket.send(json.dumps({
                "type": "response",
                "id": msg_id,
                "text": result.conclusion,
                "success": result.success,
            }))

        elif msg_type == "gate_decision":
            event = AgentEvent(
                event_type="human.gate.decision",
                payload={
                    "incident_id": msg.get("incident_id"),
                    "tool": msg.get("tool"),
                    "approved": msg.get("approved") is True,
                },
                source_agent="Human",
            )
            self._event_bus.emit(event)
            if event.payload.get("accepted"):
                verdict = "approved" if event.payload["approved"] else "rejected"
            else:
                verdict = "not_waiting"  # wrong incident or tool, already decided, or the time was up
            await websocket.send(json.dumps({
                "type": "gate_ack",
                "tool": msg.get("tool"),
                "verdict": verdict,
            }))

    # ── Push events to clients ─────────────────────────────────────────────────

    def _forward_to_clients(self, event_type: str) -> Callable:
        def handler(event):
            if not self._clients or self._loop is None:
                return
            payload = json.dumps({"type": event_type, "data": event.payload})
            for ws in list(self._clients.values()):
                asyncio.run_coroutine_threadsafe(ws.send(payload), self._loop)
        return handler

    def _forward_gate_request(self, event) -> None:
        if not self._clients or self._loop is None:
            return
        payload = json.dumps({
            "type": "gate_request",
            "incident_id": event.payload.get("incident_id"),
            "tool": event.payload.get("tool"),
            "args": event.payload.get("args"),
            "risk": event.payload.get("risk"),
            "agent": event.payload.get("agent"),
        })
        for ws in list(self._clients.values()):
            asyncio.run_coroutine_threadsafe(ws.send(payload), self._loop)
