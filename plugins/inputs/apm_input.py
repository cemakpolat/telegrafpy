# plugins/inputs/apm_input.py
"""
Application Performance Monitoring (APM) Listener Input Plugin
Generic HTTP listener for receiving metrics from external sources
"""

import logging
import ssl
import threading
import time
from typing import Optional, List, Dict, Any
from base import Metric, InputPlugin

logger = logging.getLogger(__name__)


class APMInput(InputPlugin):
    """
    Generic APM metrics listener plugin.

    Features:
    - HTTP POST listener for incoming metrics
    - JSON payload format: {"metric_name": "...", "value": ..., "tags": {...}}
    - Rate limiting to prevent abuse
    - Per-client quota tracking
    - Thread-safe operation
    - Graceful error handling
    - Configurable listen address and port
    """
    collects_between_reads = True

    def __init__(self,
                 listen_addr: str = "0.0.0.0",
                 listen_port: int = 8888,
                 max_requests_per_second: int = 1000,
                 max_burst_size: int = 10000,
                 max_payload_size: int = 1024 * 1024,  # 1MB
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 tls_cert: Optional[str] = None, tls_key: Optional[str] = None):
        """
        Initialize APM input plugin.

        Args:
            listen_addr: Address to listen on (default 0.0.0.0)
            listen_port: Port to listen on (default 8888)
            max_requests_per_second: Rate limit (requests per second)
            max_burst_size: Maximum burst of metrics allowed
            max_payload_size: Maximum HTTP payload size in bytes
            namespace: Optional namespace for metrics
            namedrop: Optional name drop filter
            fielddrop: Optional field drop filter
            fieldpass: Optional field pass filter
            tls_cert, tls_key: Listen with HTTPS and this certificate
        """
        self.listen_addr = listen_addr
        self.listen_port = listen_port
        self.max_requests_per_second = max_requests_per_second
        self.max_burst_size = max_burst_size
        self.max_payload_size = max_payload_size
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass
        self.tls = None
        if tls_cert:
            self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self.tls.load_cert_chain(tls_cert, tls_key)

        self._lock = threading.RLock()
        self._server = None
        self._server_thread = None

        # Rate limiting state
        self._rate_limiter: Dict[str, Dict[str, Any]] = {}
        self._metrics_queue: List[Metric] = []
        self._max_queue_size = 100000

        logger.info(f"APMInput configured on {listen_addr}:{listen_port}")

    def _check_rate_limit(self, client_id: str) -> bool:
        """Check if client is within rate limit."""
        with self._lock:
            current_time = time.time()

            if client_id not in self._rate_limiter:
                self._rate_limiter[client_id] = {
                    'last_time': current_time,
                    'tokens': self.max_burst_size,
                }
                return True

            client_state = self._rate_limiter[client_id]
            time_since_last = current_time - client_state['last_time']

            # Refill tokens
            tokens_to_add = time_since_last * self.max_requests_per_second
            client_state['tokens'] = min(
                self.max_burst_size,
                client_state['tokens'] + tokens_to_add
            )
            client_state['last_time'] = current_time

            # Check if we have tokens
            if client_state['tokens'] >= 1:
                client_state['tokens'] -= 1
                return True

            return False

    def _validate_metric(self, data: Dict[str, Any]) -> Optional[Metric]:
        """Validate and create metric from incoming data."""
        try:
            metric_name = data.get('metric_name') or data.get('name')
            if not metric_name or not isinstance(metric_name, str):
                logger.warning("Invalid metric_name in request")
                return None

            value = data.get('value')
            if value is None:
                logger.warning(f"Missing value for metric {metric_name}")
                return None

            # Try to convert value to number
            try:
                if isinstance(value, (int, float)):
                    numeric_value = value
                else:
                    numeric_value = float(value)
            except (ValueError, TypeError):
                logger.warning(f"Invalid numeric value for metric {metric_name}: {value}")
                return None

            # Extract tags
            tags = data.get('tags', {})
            if not isinstance(tags, dict):
                logger.warning("Invalid tags format, expected dict")
                tags = {}

            # Create metric
            fields = {'value': numeric_value}

            # Add any additional numeric fields
            for key, val in data.items():
                if key not in ('metric_name', 'name', 'value', 'tags', 'timestamp'):
                    try:
                        if isinstance(val, (int, float)):
                            fields[key] = val
                        else:
                            fields[key] = float(val)
                    except (ValueError, TypeError):
                        pass

            timestamp = data.get('timestamp')
            if timestamp:
                try:
                    timestamp = float(timestamp)
                except (ValueError, TypeError):
                    timestamp = None

            metric = Metric(
                name=metric_name,
                tags=tags,
                fields=fields,
                timestamp=timestamp
            )

            return metric

        except Exception as e:
            logger.error(f"Error validating metric: {e}")
            return None

    def enqueue_metric(self, metric: Metric) -> bool:
        """Enqueue a metric for gathering."""
        with self._lock:
            if len(self._metrics_queue) >= self._max_queue_size:
                logger.warning("Metrics queue is full, dropping metric")
                return False

            self._metrics_queue.append(metric)
            return True

    def add_metric_from_request(self, data: Dict[str, Any], client_ip: str) -> bool:
        """Add a metric from HTTP request (with rate limiting)."""
        # Check rate limit
        if not self._check_rate_limit(client_ip):
            logger.warning(f"Rate limit exceeded for client {client_ip}")
            return False

        # Validate metric
        metric = self._validate_metric(data)
        if not metric:
            return False

        # Enqueue
        return self.enqueue_metric(metric)

    def gather(self) -> List[Metric]:
        """Gather metrics from the queue."""
        with self._lock:
            metrics = self._metrics_queue[:]
            self._metrics_queue.clear()
            return metrics

    def initialize(self, config: Optional[Dict[str, Any]] = None) -> None:
        """Lifecycle hook (PluginLifecycle.initialize_plugin): start listening."""
        if not self.start_server():
            raise RuntimeError(f"APM listener could not start on {self.listen_addr}:{self.listen_port}")

    def close(self) -> None:
        """Lifecycle hook (PluginManager stop): stop listening."""
        self.stop_server()

    def start_server(self) -> bool:
        """Start the HTTP listener server."""
        try:
            from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
            from socketserver import TCPServer
            import json

            apm_input = self

            class APMHandler(BaseHTTPRequestHandler):
                """HTTP request handler for APM metrics."""

                def do_POST(self):
                    """Handle POST requests."""
                    try:
                        # Check path
                        if self.path != '/metrics' and self.path != '/':
                            self.send_response(404)
                            self.end_headers()
                            return

                        # Check content length
                        content_length = int(self.headers.get('Content-Length', 0))
                        if content_length > apm_input.max_payload_size:
                            self.send_response(413)  # Payload too large
                            self.end_headers()
                            return

                        # Read body
                        body = self.rfile.read(content_length)
                        data = json.loads(body.decode('utf-8'))

                        # Get client IP
                        client_ip = self.client_address[0]

                        # Process metric
                        if isinstance(data, list):
                            # Handle batch requests
                            success_count = 0
                            for item in data:
                                if apm_input.add_metric_from_request(item, client_ip):
                                    success_count += 1
                            if success_count > 0:
                                self.send_response(202)  # Accepted
                            else:
                                self.send_response(400)  # Bad request
                        else:
                            # Handle single metric
                            if apm_input.add_metric_from_request(data, client_ip):
                                self.send_response(202)  # Accepted
                            else:
                                self.send_response(400)  # Bad request

                        self.end_headers()

                    except json.JSONDecodeError:
                        self.send_response(400)
                        self.end_headers()
                    except Exception as e:
                        logger.error(f"Error handling request: {e}")
                        self.send_response(500)
                        self.end_headers()

                def log_message(self, format, *args):
                    """Suppress default logging."""
                    pass

            class Server(ThreadingHTTPServer):
                def server_bind(self):
                    # HTTPServer also looks up the name of the address, which can take many seconds
                    TCPServer.server_bind(self)
                    self.server_name, self.server_port = self.server_address[:2]

            # Create and start server
            server_address = (self.listen_addr, self.listen_port)
            self._server = Server(server_address, APMHandler)
            if self.tls:
                # The handshake happens in the thread of the request: a silent client blocks only itself
                self._server.socket = self.tls.wrap_socket(self._server.socket, server_side=True,
                                                           do_handshake_on_connect=False)

            # Run in background thread
            self._server_thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._server_thread.start()

            logger.info(f"APM listener started on {self.listen_addr}:{self.listen_port}")
            return True

        except Exception as e:
            logger.error(f"Failed to start APM listener: {e}")
            return False

    def stop_server(self) -> None:
        """Stop the HTTP listener server."""
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
            logger.info("APM listener stopped")
