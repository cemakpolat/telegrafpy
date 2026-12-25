# plugins/inputs/websocket_input.py
import asyncio
import websockets
import json
import logging
import threading
from typing import Optional, List
from base import Metric, InputPlugin, ReadError
from plugins.tls import tls_context

logger = logging.getLogger(__name__)


class WebSocketInputPlugin(InputPlugin):
    def __init__(self, uri: str,
                 timeout: int = 10,
                 ping_interval: int = 20,
                 ping_timeout: int = 10,
                 max_size: int = 2**20,  # 1MB default
                 auth_token: Optional[str] = None,
                 headers: Optional[dict] = None,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 max_message_size: Optional[int] = None,  # config alias of max_size
                 tls_ca_cert: Optional[str] = None, tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None, tls_insecure: bool = False):
        self.tls = tls_context(uri.startswith("wss://"), tls_ca_cert, tls_cert, tls_key, tls_insecure)
        if self.tls and not uri.startswith("wss://"):
            raise ValueError("websocket: the tls_* settings need a wss:// address")
        self.uri = uri
        self.timeout = timeout
        self.ping_interval = ping_interval
        self.ping_timeout = ping_timeout
        self.max_size = max_size if max_message_size is None else max_message_size
        self.auth_token = auth_token
        self.headers = headers or {}
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        # Message buffer and connection state
        self.message_buffer = []
        self.buffer_lock = threading.Lock()
        self.connection = None
        self.connected = False
        self.error = ""  # why there is no connection, set once connecting failed
        self.reconnect_attempts = 0
        self.max_reconnect_attempts = 5
        self._closing = False
        self._loop = None  # event loop of the background thread, used by close()

        # Start connection in background
        self._start_connection_loop()

    def _start_connection_loop(self):
        """Start the WebSocket connection loop in a background thread"""
        def run_loop():
            try:
                asyncio.run(self._connection_loop())
            except Exception as e:
                logger.error(f"WebSocket connection loop error: {e}")

        thread = threading.Thread(target=run_loop, daemon=True)
        thread.start()

    async def _connection_loop(self):
        """Maintain persistent WebSocket connection and buffer messages"""
        self._loop = asyncio.get_running_loop()
        while not self._closing and self.reconnect_attempts < self.max_reconnect_attempts:
            try:
                # Prepare headers
                additional_headers = self.headers.copy()
                if self.auth_token:
                    additional_headers['Authorization'] = f'Bearer {self.auth_token}'

                # Connect to WebSocket
                async with websockets.connect(
                    self.uri,
                    ping_interval=self.ping_interval,
                    ping_timeout=self.ping_timeout,
                    close_timeout=self.timeout,
                    max_size=self.max_size,
                    ssl=self.tls,
                    additional_headers=additional_headers if additional_headers else None
                ) as websocket:
                    self.connection = websocket
                    self.connected = True
                    self.error = ""
                    self.reconnect_attempts = 0
                    logger.info(f"Connected to WebSocket: {self.uri}")

                    # Continuously receive messages
                    while True:
                        try:
                            message = await asyncio.wait_for(
                                websocket.recv(),
                                timeout=self.timeout
                            )

                            # Parse and buffer the message
                            metric = self._parse_message(message)
                            if metric:
                                with self.buffer_lock:
                                    self.message_buffer.append(metric)

                        except asyncio.TimeoutError:
                            # Timeout is normal, continue listening
                            continue
                        except websockets.exceptions.ConnectionClosed:
                            logger.warning(f"WebSocket connection closed: {self.uri}")
                            break

                if not self._closing:
                    # ponytail: fixed 1s pause so a server that accepts then closes
                    # can't make us spin; make it exponential if servers flap for long.
                    await asyncio.sleep(1.0)

            except websockets.exceptions.InvalidURI:
                self.error = "invalid URI"
                logger.error(f"Invalid WebSocket URI: {self.uri}")
                break  # Don't retry invalid URI
            except websockets.exceptions.WebSocketException as e:
                self.error = str(e) or repr(e)
                logger.error(f"WebSocket error: {e}")
                self.reconnect_attempts += 1
                if self.reconnect_attempts < self.max_reconnect_attempts:
                    wait_time = min(2 ** self.reconnect_attempts, 60)
                    logger.info(f"Reconnecting in {wait_time} seconds...")
                    await asyncio.sleep(wait_time)
            except OSError as e:
                self.error = str(e) or repr(e)
                logger.error(f"Network error: {e}")
                self.reconnect_attempts += 1
                if self.reconnect_attempts < self.max_reconnect_attempts:
                    wait_time = min(2 ** self.reconnect_attempts, 60)
                    await asyncio.sleep(wait_time)
            except Exception as e:
                self.error = str(e) or repr(e)
                logger.error(f"Unexpected error in WebSocket connection: {e}")
                self.reconnect_attempts += 1
                await asyncio.sleep(5)
            finally:
                self.connected = False
                self.connection = None

        if not self._closing:
            logger.error(f"Max reconnection attempts reached for {self.uri}")

    def _parse_message(self, message) -> Optional[Metric]:
        """Parse WebSocket message into a Metric"""
        try:
            # Handle binary data
            if isinstance(message, bytes):
                try:
                    message = message.decode('utf-8')
                except UnicodeDecodeError:
                    logger.warning("Failed to decode binary WebSocket message")
                    return None

            # Try to parse as JSON
            try:
                parsed_data = json.loads(message)
            except json.JSONDecodeError:
                # If not JSON, treat as plain text
                parsed_data = {"value": message}

            # Create metric
            if isinstance(parsed_data, dict):
                fields = parsed_data
            elif isinstance(parsed_data, list):
                fields = {"value": json.dumps(parsed_data)}
            else:
                fields = {"value": parsed_data}

            return Metric(
                name="websocket",
                tags={"uri": self.uri, "state": "connected" if self.connected else "disconnected"},
                fields=fields
            )

        except Exception as e:
            logger.error(f"Error parsing WebSocket message: {e}")
            return None

    def _apply_filters(self, metrics: List[Metric]) -> List[Metric]:
        """Apply namespace, namedrop, fielddrop, fieldpass filters"""
        filtered = []
        for metric in metrics:
            # namespace filter
            if self.namespace and not metric.name.startswith(self.namespace):
                continue

            # namedrop filter (exclude these metric names)
            if self.namedrop and metric.name in self.namedrop:
                continue

            # fielddrop filter (remove these fields)
            if self.fielddrop:
                metric.fields = {k: v for k, v in metric.fields.items() if k not in self.fielddrop}

            # fieldpass filter (keep only these fields)
            if self.fieldpass:
                metric.fields = {k: v for k, v in metric.fields.items() if k in self.fieldpass}

            # Skip metrics with no fields after filtering
            if metric.fields:
                filtered.append(metric)

        return filtered

    def gather(self) -> list[Metric]:
        """Synchronous gather method - returns buffered metrics"""
        with self.buffer_lock:
            metrics = self.message_buffer.copy()
            self.message_buffer.clear()

        metrics = self._apply_filters(metrics)
        if self.error:
            raise ReadError(f"No connection to WebSocket {self.uri}: {self.error}", metrics)
        return metrics if metrics or self.connected else None  # None: still connecting

    def close(self):
        """Clean shutdown of WebSocket connection"""
        try:
            self._closing = True
            connection, loop = self.connection, self._loop
            if connection and loop and not loop.is_closed():
                # The connection lives on the background thread's loop
                asyncio.run_coroutine_threadsafe(connection.close(), loop).result(timeout=self.timeout)
            logger.info("WebSocket connection closed")
        except Exception as e:
            logger.error(f"Error closing WebSocket connection: {e}")