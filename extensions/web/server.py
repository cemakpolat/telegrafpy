"""
Web API Server for TelegrafPy
Provides REST API for monitoring and management
"""

import asyncio
import logging
import threading
import time
from typing import Dict, Any, Optional
from contextlib import asynccontextmanager

try:
    import fastapi
    from fastapi import FastAPI, HTTPException, BackgroundTasks
    from fastapi.middleware.cors import CORSMiddleware
    import uvicorn
    WEB_DEPENDENCIES_AVAILABLE = True
except ImportError:
    WEB_DEPENDENCIES_AVAILABLE = False


class WebAPIServer:
    """
    Web API server for TelegrafPy management and monitoring

    Provides REST endpoints for:
    - Health monitoring
    - Metrics access
    - Configuration management
    - Plugin status
    - Extension management
    """

    def __init__(self,
                 port: int = 8080,
                 host: str = "0.0.0.0",
                 enable_cors: bool = True,
                 api_key: Optional[str] = None,
                 telegraf_instance=None):
        """
        Initialize Web API Server

        Args:
            port: Server port
            host: Server host
            enable_cors: Enable CORS middleware
            api_key: Optional API key for authentication
            telegraf_instance: Reference to main TelegrafPy instance
        """
        if not WEB_DEPENDENCIES_AVAILABLE:
            raise ImportError("Web dependencies not available. Install: pip install fastapi uvicorn")

        self.port = port
        self.host = host
        self.enable_cors = enable_cors
        self.api_key = api_key
        self.telegraf_instance = telegraf_instance

        # Server state
        self._server_thread: Optional[threading.Thread] = None
        self._server_task: Optional[asyncio.Task] = None
        self._running = False
        self._startup_time = time.time()

        # Create FastAPI app
        self.app = self._create_app()

        logging.info(f"Web API server initialized on {host}:{port}")

    def _create_app(self) -> FastAPI:
        """Create and configure FastAPI application"""

        @asynccontextmanager
        async def lifespan(app: FastAPI):
            # Startup
            logging.info("Web API server starting up")
            yield
            # Shutdown
            logging.info("Web API server shutting down")

        app = FastAPI(
            title="TelegrafPy API",
            description="REST API for TelegrafPy monitoring and management",
            version="2.0.0",
            lifespan=lifespan
        )

        # Add CORS middleware if enabled
        if self.enable_cors:
            app.add_middleware(
                CORSMiddleware,
                allow_origins=["*"],
                allow_credentials=True,
                allow_methods=["*"],
                allow_headers=["*"],
            )

        # Add authentication middleware if API key is set
        if self.api_key:
            @app.middleware("http")
            async def auth_middleware(request, call_next):
                if request.url.path.startswith("/api/"):
                    auth_header = request.headers.get("Authorization")
                    if not auth_header or auth_header != f"Bearer {self.api_key}":
                        raise HTTPException(status_code=401, detail="Invalid API key")

                response = await call_next(request)
                return response

        # Register routes
        self._register_routes(app)

        return app

    def _register_routes(self, app: FastAPI):
        """Register API routes"""

        # Health endpoints
        @app.get("/health")
        async def health_check():
            """Basic health check"""
            return {
                "status": "healthy",
                "uptime_seconds": time.time() - self._startup_time,
                "timestamp": time.time()
            }

        @app.get("/health/detailed")
        async def detailed_health():
            """Detailed health information"""
            health_data = {
                "status": "healthy",
                "uptime_seconds": time.time() - self._startup_time,
                "timestamp": time.time(),
                "server": {
                    "host": self.host,
                    "port": self.port,
                    "running": self._running
                }
            }

            if self.telegraf_instance:
                try:
                    # Get TelegrafPy status
                    telegraf_status = self._get_telegraf_status()
                    health_data["telegraf"] = telegraf_status
                except Exception as e:
                    health_data["telegraf"] = {"error": str(e)}

            return health_data

        # Metrics endpoints
        @app.get("/api/metrics/status")
        async def metrics_status():
            """Get metrics processing status"""
            if not self.telegraf_instance:
                raise HTTPException(status_code=503, detail="TelegrafPy instance not available")

            try:
                return self._get_metrics_status()
            except Exception as e:
                raise HTTPException(status_code=500, detail=str(e))

        @app.get("/api/metrics/recent")
        async def recent_metrics(limit: int = 100):
            """Get recent metrics (if buffered)"""
            if not self.telegraf_instance:
                raise HTTPException(status_code=503, detail="TelegrafPy instance not available")

            try:
                return self._get_recent_metrics(limit)
            except Exception as e:
                raise HTTPException(status_code=500, detail=str(e))

        # Plugin endpoints
        @app.get("/api/plugins/status")
        async def plugins_status():
            """Get plugin status information"""
            if not self.telegraf_instance:
                raise HTTPException(status_code=503, detail="TelegrafPy instance not available")

            try:
                return self._get_plugins_status()
            except Exception as e:
                raise HTTPException(status_code=500, detail=str(e))

        @app.post("/api/plugins/{plugin_name}/restart")
        async def restart_plugin(plugin_name: str):
            """Restart a specific plugin"""
            if not self.telegraf_instance:
                raise HTTPException(status_code=503, detail="TelegrafPy instance not available")

            try:
                result = self._restart_plugin(plugin_name)
                return {"status": "success", "plugin": plugin_name, "result": result}
            except Exception as e:
                raise HTTPException(status_code=500, detail=str(e))

        # Extension endpoints
        @app.get("/api/extensions/status")
        async def extensions_status():
            """Get extension status"""
            if not self.telegraf_instance:
                raise HTTPException(status_code=503, detail="TelegrafPy instance not available")

            try:
                return self._get_extensions_status()
            except Exception as e:
                raise HTTPException(status_code=500, detail=str(e))

        # Configuration endpoints
        @app.get("/api/config/summary")
        async def config_summary():
            """Get configuration summary"""
            if not self.telegraf_instance:
                raise HTTPException(status_code=503, detail="TelegrafPy instance not available")

            try:
                return self._get_config_summary()
            except Exception as e:
                raise HTTPException(status_code=500, detail=str(e))

        @app.post("/api/config/reload")
        async def reload_config():
            """Reload configuration"""
            if not self.telegraf_instance:
                raise HTTPException(status_code=503, detail="TelegrafPy instance not available")

            try:
                result = self._reload_config()
                return {"status": "success", "result": result}
            except Exception as e:
                raise HTTPException(status_code=500, detail=str(e))

    def _get_telegraf_status(self) -> Dict[str, Any]:
        """Get TelegrafPy instance status"""
        if not self.telegraf_instance:
            return {"error": "Instance not available"}

        try:
            status = {
                "running": getattr(self.telegraf_instance, '_running', False),
                "start_time": getattr(self.telegraf_instance, '_start_time', None),
                "buffer_size": 0,
                "total_metrics_processed": 0
            }

            # Get buffer status if available
            if hasattr(self.telegraf_instance, 'buffer_manager'):
                buffer_stats = self.telegraf_instance.buffer_manager.get_statistics()
                status["buffer_size"] = buffer_stats.get("current_size", 0)
                status["total_metrics_processed"] = buffer_stats.get("total_processed", 0)

            return status

        except Exception as e:
            return {"error": str(e)}

    def _get_metrics_status(self) -> Dict[str, Any]:
        """Get metrics processing status"""
        return {
            "message": "Metrics status endpoint - implementation depends on TelegrafPy instance structure"
        }

    def _get_recent_metrics(self, limit: int) -> Dict[str, Any]:
        """Get recent metrics"""
        return {
            "message": f"Recent {limit} metrics - implementation depends on buffer access"
        }

    def _get_plugins_status(self) -> Dict[str, Any]:
        """Get plugin status"""
        status = {
            "inputs": {},
            "processors": {},
            "aggregators": {},
            "outputs": {}
        }

        if hasattr(self.telegraf_instance, 'plugin_manager'):
            try:
                plugin_stats = self.telegraf_instance.plugin_manager.get_statistics()
                status.update(plugin_stats)
            except Exception as e:
                status["error"] = str(e)

        return status

    def _get_extensions_status(self) -> Dict[str, Any]:
        """Get extension status"""
        if hasattr(self.telegraf_instance, 'extension_manager'):
            try:
                return self.telegraf_instance.extension_manager.get_extension_status()
            except Exception as e:
                return {"error": str(e)}

        return {"extensions": "not available"}

    def _get_config_summary(self) -> Dict[str, Any]:
        """Get configuration summary"""
        return {
            "message": "Configuration summary - implementation depends on config access"
        }

    def _restart_plugin(self, plugin_name: str) -> str:
        """Restart a plugin"""
        return f"Plugin {plugin_name} restart requested"

    def _reload_config(self) -> str:
        """Reload configuration"""
        return "Configuration reload requested"

    async def start_server(self):
        """Start the web API server"""
        if self._running:
            logging.warning("Web API server already running")
            return

        self._running = True

        config = uvicorn.Config(
            self.app,
            host=self.host,
            port=self.port,
            log_level="info"
        )

        server = uvicorn.Server(config)

        try:
            logging.info(f"Starting Web API server on {self.host}:{self.port}")
            await server.serve()
        except Exception as e:
            logging.error(f"Web API server error: {e}")
            self._running = False
            raise

    def start_server_background(self):
        """Start server in background thread"""
        if self._server_thread and self._server_thread.is_alive():
            logging.warning("Web API server already running in background")
            return

        def run_server():
            try:
                asyncio.run(self.start_server())
            except Exception as e:
                logging.error(f"Background web server error: {e}")

        self._server_thread = threading.Thread(target=run_server, daemon=True)
        self._server_thread.start()

        logging.info("Web API server started in background")

    def stop_server(self):
        """Stop the web API server"""
        self._running = False

        if self._server_thread:
            logging.info("Stopping Web API server")
            # Server will stop when the event loop completes

    def is_running(self) -> bool:
        """Check if server is running"""
        return self._running and (
            self._server_thread is None or self._server_thread.is_alive()
        )