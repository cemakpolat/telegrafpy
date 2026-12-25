# plugins/inputs/syslog_input.py
import logging
import queue
import re
import socket
import socketserver
import ssl
import sys
import threading
from typing import Optional, List
from base import Metric, InputPlugin, ReadError
from plugins.udp import UdpReceiver


MAX_MESSAGE = 64 * 1024
MAX_CONNECTIONS = 500


class _Connection(socketserver.StreamRequestHandler):
    """One TCP connection: messages end with a line break, or start with their length (RFC 5425, 6587)"""

    def handle(self):
        while message := self._read():
            self.server.receive(message, self.client_address)

    def _read(self) -> bytes:
        first = self.rfile.read(1)
        while first in (b"\n", b"\r", b"\0"):
            first = self.rfile.read(1)
        if not first.isdigit():
            rest = self.rfile.readline(MAX_MESSAGE)
            if len(rest) == MAX_MESSAGE and not rest.endswith(b"\n"):
                raise ValueError("message is too long")
            return first + rest
        while not first.endswith(b" "):
            digit = self.rfile.read(1)
            if len(first) > 6 or not (digit.isdigit() or digit == b" "):
                raise ValueError("not a syslog message")
            first += digit
        if int(first) > MAX_MESSAGE:
            raise ValueError("message is too long")
        return self.rfile.read(int(first))


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, tls, receive):
        self.tls, self.receive = tls, receive
        self.connections = set()
        super().__init__(address, _Connection)

    def verify_request(self, request, client_address):
        # ponytail: a thread per connection; use asyncio if more devices keep one open
        if len(self.connections) >= MAX_CONNECTIONS:
            logging.warning(f"Syslog: connection from {client_address[0]} refused, {MAX_CONNECTIONS} are open")
            return False
        self.connections.add(request)
        return True

    def process_request_thread(self, request, client_address):
        plain = request
        try:
            request.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            if self.tls:  # here, in the thread of this connection: a silent client blocks only itself
                request.settimeout(10)
                request = self.tls.wrap_socket(request, server_side=True)
                request.settimeout(None)
                self.connections.add(request)
            super().process_request_thread(request, client_address)
        except OSError:
            self.handle_error(request, client_address)
            request.close()
        finally:
            self.connections -= {plain, request}

    def handle_error(self, request, client_address):
        logging.warning(f"Syslog: connection from {client_address[0]} ended: {sys.exc_info()[1]}")


class SyslogInputPlugin(InputPlugin):
    collects_between_reads = True

    def __init__(self, host: str = "0.0.0.0", port: int = 514, buffer_size: int = 4096, timeout: float = 1.0,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 protocol: str = "udp",
                 tls_cert: Optional[str] = None, tls_key: Optional[str] = None,
                 tls_client_ca: Optional[str] = None):
        """protocol: "udp" or "tcp". With tcp, tls_cert and tls_key turn on encryption (usually
        port 6514), and tls_client_ca accepts only clients with a certificate of that CA."""
        if protocol not in ("udp", "tcp"):
            raise ValueError("syslog: protocol must be udp or tcp")
        if (tls_cert or tls_key or tls_client_ca) and not (protocol == "tcp" and tls_cert):
            raise ValueError("syslog: encryption needs protocol = \"tcp\" and tls_cert")
        self.tls = None
        if tls_cert:
            self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self.tls.load_cert_chain(tls_cert, tls_key)
            if tls_client_ca:
                self.tls.load_verify_locations(tls_client_ca)
                self.tls.verify_mode = ssl.CERT_REQUIRED
        self.protocol = protocol
        self.server = None
        self._received: queue.Queue = queue.Queue(maxsize=10000)  # when full, senders have to wait
        self.host = host
        self.port = port
        self.buffer_size = buffer_size
        self.timeout = timeout  # without effect since a thread receives; older configurations have it
        self.sock = None
        self.closed = False
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass
        # RFC3164 syslog pattern for parsing
        self.syslog_pattern = re.compile(
            r'^<(\d+)>(\w+\s+\d+\s+\d+:\d+:\d+)\s+(\S+)\s+(.+)$'
        )
        # RFC5424: <priority>1 time host app process message-id structured-data message
        self.rfc5424_pattern = re.compile(
            r'^<(\d+)>1 (\S+) (\S+) (\S+) (\S+) (\S+) '
            r'(-|(?:\[(?:[^\]\\"]|\\.|"(?:[^"\\]|\\.)*")*\])+)(?: (.*))?$', re.DOTALL)

        try:
            self._initialize_socket()
        except ReadError as e:
            logging.error(f"{e}; trying again at every interval")

    def _initialize_socket(self):
        """Start to listen"""
        if self.protocol == "tcp":
            try:
                self.server = _Server((self.host, self.port), self.tls, self._receive)
            except OSError as e:
                raise ReadError(f"Syslog input cannot listen on {self.host}:{self.port}: {e}") from e
            threading.Thread(target=self.server.serve_forever, daemon=True, name="syslog").start()
            logging.info(f"Syslog input listening on {self.host}:{self.port} ({'TLS' if self.tls else 'TCP'})")
            return
        try:
            self.sock = UdpReceiver(self.host, self.port, self.buffer_size)
        except OSError as e:
            raise ReadError(f"Syslog input cannot listen on {self.host}:{self.port}: {e}") from e
        logging.info(f"Syslog input listening on {self.host}:{self.port}")

    def _parse_syslog_message(self, message: str, source_ip: str):
        """Parse RFC3164 and RFC5424 messages"""
        match = self.rfc5424_pattern.match(message.strip())
        if match:
            priority, time_text, hostname, app, process, message_id, data, text = match.groups()
            parsed = {"message": (text or "").lstrip("\ufeff"), "priority": int(priority),
                      "facility": int(priority) >> 3, "severity": int(priority) & 7, "timestamp_str": time_text,
                      "hostname": hostname, "app_name": app, "proc_id": process, "msg_id": message_id,
                      "structured_data": data, "raw_message": message}
            return {k: v for k, v in parsed.items() if v != "-"}

        match = self.syslog_pattern.match(message.strip())

        if match:
            priority = int(match.group(1))
            timestamp = match.group(2)
            hostname = match.group(3)
            message_text = match.group(4)

            # Calculate facility and severity from priority
            facility = priority >> 3
            severity = priority & 7

            return {
                "message": message_text,
                "priority": priority,
                "facility": facility,
                "severity": severity,
                "timestamp_str": timestamp,
                "hostname": hostname,
                "raw_message": message
            }
        else:
            # If parsing fails, return raw message
            return {
                "message": message.strip(),
                "raw_message": message,
                "parse_error": True
            }

    def _receive(self, data: bytes, addr):
        while not self.closed:
            try:
                return self._received.put(self._metric(data, addr), timeout=1)
            except queue.Full:
                pass

    def _metric(self, data: bytes, addr) -> Metric:
        message = data.decode("utf-8", errors="replace")
        if "\ufffd" in message:
            logging.warning(f"Non-UTF8 syslog message from {addr[0]}")
        parsed = self._parse_syslog_message(message, addr[0])
        tags = {"source": addr[0], "source_port": str(addr[1])}
        for key in ("hostname", "facility", "severity", "app_name"):
            if key in parsed:
                tags[key] = str(parsed[key])
        return Metric(name="syslog", tags=tags, fields=parsed)

    def gather(self) -> list[Metric]:
        if self.closed:
            return []
        if self.protocol == "tcp":
            if not self.server:
                self._initialize_socket()
            return [self._received.get_nowait() for _ in range(self._received.qsize())]
        if not self.sock:
            self._initialize_socket()

        metrics = []
        lost = self.sock.take_lost()
        try:
            for data, addr, arrived in self.sock.read():
                metrics.append(self._metric(data, addr))
                metrics[-1].timestamp = arrived

        except Exception as e:
            # Start over with a new socket at the next interval
            sock, self.sock = self.sock, None
            if sock:
                sock.close()
            if not self.closed:
                raise ReadError(f"Error receiving syslog messages: {e}", metrics) from e

        if lost:
            raise ReadError(f"{lost} syslog messages lost, they arrive faster than they are read: "
                            f"use a shorter interval", metrics)
        return metrics

    def close(self):
        """Release the port"""
        self.closed = True
        server, self.server = self.server, None
        if server:
            server.shutdown()
            server.server_close()
            for connection in list(server.connections):
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass  # already closed
        sock, self.sock = self.sock, None
        if sock:
            sock.close()
