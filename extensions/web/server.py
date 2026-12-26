"""
Web API Server for TelegrafPy
REST API for monitoring a running agent and, only with an admin_key, for controlling it
"""

from base import __version__
from core.secret_manager import unresolved
import asyncio
import hmac
import logging
import threading
import time
from typing import Any, Dict, Optional

try:
    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import JSONResponse
    import uvicorn
    WEB_DEPENDENCIES_AVAILABLE = True
except ImportError:
    WEB_DEPENDENCIES_AVAILABLE = False


class WebAPIServer:
    """
    Web API server for TelegrafPy monitoring

    GET /health, /health/detailed   liveness + component health (never needs a key)
    GET /status                     TelegrafPyV2.get_status()   (alias /api/metrics/status)
    GET /plugins                    configured plugins + state  (alias /api/plugins/status)
    GET /metrics                    internal counters, Prometheus text format
    GET /api/extensions/status      extension status
    GET /api/config/summary         config section and plugin names

    Only if admin_key is set, and only with that key (see routes/control.py):
    POST /api/plugins/{name}/restart | pause | resume
    PUT  /api/config                new configuration; also needs allow_config_changes
    """

    def __init__(self,
                 port: int = 8080,
                 host: str = "0.0.0.0",
                 enable_cors: bool = True,
                 api_key: Optional[str] = None,
                 telegraf_instance=None,
                 max_connections: Optional[int] = None,
                 security: Optional[Dict[str, Any]] = None,
                 request_timeout: Optional[float] = None,
                 admin_key: Optional[str] = None,
                 allow_config_changes: bool = False):
        """
        Initialize Web API Server

        Args:
            port: Server port
            host: Server host
            enable_cors: Enable CORS middleware
            api_key: API key; sent as `Authorization: Bearer <key>` or `X-API-Key: <key>`
            telegraf_instance: Reference to main TelegrafPy instance
            max_connections: Maximum concurrent connections (503 beyond that)
            security: [extensions.web.security] table:
                require_api_key (default: true when api_key is set),
                allowed_origins (CORS, default any),
                rate_limiting + max_requests_per_minute (per client address)
            request_timeout: Seconds before a request is answered with 504 (default: no limit)
            admin_key: Enables restarting, pausing and resuming plugins, for requests with this key
            allow_config_changes: With admin_key, also accept a new configuration. A configuration
                can name programs to run, so whoever has the key can then run any program
        """
        if not WEB_DEPENDENCIES_AVAILABLE:
            raise ImportError("Web dependencies not available. Install: pip install fastapi uvicorn")

        security = security or {}
        self.port = port
        self.host = host
        self.enable_cors = enable_cors
        self.api_key = api_key
        self.telegraf_instance = telegraf_instance
        self.max_connections = max_connections
        self.request_timeout = request_timeout
        self.require_api_key = security.get("require_api_key", bool(api_key))
        self.allowed_origins = security.get("allowed_origins") or ["*"]
        self.max_requests_per_minute = (
            security.get("max_requests_per_minute", 1000) if security.get("rate_limiting") else None)

        if self.require_api_key and not api_key:
            raise ValueError("web: require_api_key is set but no api_key is configured")
        if unresolved(api_key):
            # An unresolved reference would make its own text, public in the config, the key
            raise ValueError(f"web: the secret for api_key was not found: {api_key}")

        if admin_key is not None:
            if unresolved(admin_key):
                raise ValueError(f"web: the secret for admin_key was not found: {admin_key}")
            if len(admin_key) < 16 or admin_key == api_key:
                raise ValueError("web: admin_key needs at least 16 characters and must differ from api_key")
        elif allow_config_changes:
            raise ValueError("web: allow_config_changes needs an admin_key")
        self.admin_key = admin_key
        self.allow_config_changes = allow_config_changes

        # Server state
        self._server: Optional["uvicorn.Server"] = None
        self._server_thread: Optional[threading.Thread] = None
        self._rate_window: Dict[str, list] = {}  # client -> [window start, request count]

        # Create FastAPI app
        self.app = self._create_app()

        logging.info(f"Web API server initialized on {host}:{port}")

    def _create_app(self) -> "FastAPI":
        """Create and configure FastAPI application"""
        from .routes import health, metrics, config, control

        app = FastAPI(
            title="TelegrafPy API",
            description="REST API for TelegrafPy monitoring",
            version=__version__,
        )
        app.state.agent = self.telegraf_instance

        @app.middleware("http")
        async def guard(request, call_next):
            if self._rate_limited(request.client.host if request.client else "unknown"):
                return JSONResponse({"detail": "Rate limit exceeded"}, status_code=429)
            is_admin = self._key_matches(request.headers, self.admin_key)
            if request.method not in ("GET", "HEAD", "OPTIONS") and not is_admin:
                return JSONResponse({"detail": "This needs the admin key"}, status_code=403)
            if self.require_api_key and not request.url.path.startswith("/health"):
                if not is_admin and not self._key_matches(request.headers, self.api_key):
                    return JSONResponse({"detail": "Invalid or missing API key"}, status_code=401,
                                        headers={"WWW-Authenticate": "Bearer"})
            try:
                return await asyncio.wait_for(call_next(request), self.request_timeout)
            except asyncio.TimeoutError:
                return JSONResponse({"detail": "Request timed out"}, status_code=504)

        # Added last so it wraps the guard: CORS preflight requests carry no key
        if self.enable_cors:
            app.add_middleware(
                CORSMiddleware,
                allow_origins=self.allowed_origins,
                allow_methods=["GET"],
                allow_headers=["Authorization", "X-API-Key"],
            )

        for module in (health, metrics, config):
            app.include_router(module.router)
        if self.admin_key:
            app.include_router(control.router)
        if self.allow_config_changes:
            app.include_router(control.config_router)

        return app

    @staticmethod
    def _key_matches(headers, key: Optional[str]) -> bool:
        if not key:
            return False
        authorization = headers.get("Authorization", "")
        supplied = authorization[7:] if authorization.startswith("Bearer ") else headers.get("X-API-Key", "")
        return hmac.compare_digest(supplied.encode(), key.encode())

    def _rate_limited(self, client: str) -> bool:
        # ponytail: fixed one-minute window per client address, in memory; put a
        # reverse proxy in front if smoother limiting or a shared limit is needed.
        if not self.max_requests_per_minute:
            return False
        now = time.monotonic()
        if len(self._rate_window) > 10000:  # bound memory under address churn
            self._rate_window.clear()
        window = self._rate_window.setdefault(client, [now, 0])
        if now - window[0] >= 60:
            window[:] = [now, 0]
        window[1] += 1
        return window[1] > self.max_requests_per_minute

    def start_server_background(self, startup_timeout: float = 5.0) -> bool:
        """Serve from a daemon thread; returns True once the socket is listening."""
        if self.is_running():
            logging.warning("Web API server already running in background")
            return True

        # uvicorn only installs signal handlers on the main thread, so in this
        # thread it leaves the agent's SIGINT/SIGTERM handling alone.
        self._server = uvicorn.Server(uvicorn.Config(
            self.app,
            host=self.host,
            port=self.port,
            limit_concurrency=self.max_connections,
            log_level="warning",
        ))

        def run_server():
            try:
                self._server.run()
            except BaseException as e:  # uvicorn exits via SystemExit when it cannot bind
                logging.error(f"Web API server on {self.host}:{self.port} stopped: {e!r}")

        self._server_thread = threading.Thread(target=run_server, name="web-api", daemon=True)
        self._server_thread.start()

        deadline = time.monotonic() + startup_timeout
        while time.monotonic() < deadline and self._server_thread.is_alive():
            if self._server.started:
                logging.info(f"Web API server listening on http://{self.host}:{self.port}")
                return True
            time.sleep(0.02)

        logging.error(f"Web API server failed to start on {self.host}:{self.port} "
                      f"(is the port already in use?)")
        self.stop_server()
        return False

    def stop_server(self, timeout: float = 5.0):
        """Stop the web API server and wait for its thread to finish"""
        if self._server:
            self._server.should_exit = True
        if self._server_thread and self._server_thread.is_alive():
            self._server_thread.join(timeout)
            if self._server_thread.is_alive():
                logging.warning("Web API server did not stop in time")
            else:
                logging.info("Web API server stopped")
        self._server = None
        self._server_thread = None

    def is_running(self) -> bool:
        """Check if server is running"""
        return bool(self._server and self._server.started
                    and self._server_thread and self._server_thread.is_alive())
