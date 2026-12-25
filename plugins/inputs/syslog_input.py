# plugins/inputs/syslog_input.py
import socket
import re
import logging
from typing import Optional, List
from base import Metric, InputPlugin, ReadError


class SyslogInputPlugin(InputPlugin):
    def __init__(self, host: str = "0.0.0.0", port: int = 514, buffer_size: int = 4096, timeout: float = 1.0,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.host = host
        self.port = port
        self.buffer_size = buffer_size
        self.timeout = timeout
        self.sock = None
        self.closed = False
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass
        try:
            self._initialize_socket()
        except ReadError as e:
            logging.error(f"{e}; trying again at every interval")

        # RFC3164 syslog pattern for parsing
        self.syslog_pattern = re.compile(
            r'^<(\d+)>(\w+\s+\d+\s+\d+:\d+:\d+)\s+(\S+)\s+(.+)$'
        )

    def _initialize_socket(self):
        """Initialize UDP socket for syslog reception"""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.settimeout(self.timeout)

            # Allow socket reuse
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

            sock.bind((self.host, self.port))
        except Exception as e:
            sock.close()
            raise ReadError(f"Syslog input cannot listen on {self.host}:{self.port}: {e}") from e
        self.sock = sock
        logging.info(f"Syslog input listening on {self.host}:{self.port}")

    def _parse_syslog_message(self, message: str, source_ip: str):
        """Parse RFC3164 syslog message format"""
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

    def gather(self) -> list[Metric]:
        if self.closed:
            return []
        if not self.sock:
            self._initialize_socket()

        metrics = []
        # ponytail: one gather drains up to max_messages datagrams; a dedicated
        # receiver thread is the upgrade if the kernel buffer still overflows.
        max_messages = 10000
        try:
            while len(metrics) < max_messages:
                # Receive data with timeout
                data, addr = self.sock.recvfrom(self.buffer_size)

                try:
                    message = data.decode("utf-8")
                except UnicodeDecodeError:
                    message = data.decode("utf-8", errors='replace')
                    logging.warning(f"Non-UTF8 syslog message from {addr[0]}")

                # Parse syslog message
                parsed = self._parse_syslog_message(message, addr[0])

                # Create metric with comprehensive tags
                tags = {
                    "source": addr[0],
                    "source_port": str(addr[1])
                }

                if "hostname" in parsed:
                    tags["hostname"] = parsed["hostname"]
                if "facility" in parsed:
                    tags["facility"] = str(parsed["facility"])
                if "severity" in parsed:
                    tags["severity"] = str(parsed["severity"])

                metrics.append(Metric(
                    name="syslog",
                    tags=tags,
                    fields=parsed
                ))

        except socket.timeout:
            # Timeout is normal: nothing (more) to read
            pass
        except Exception as e:
            # Start over with a new socket at the next interval
            sock, self.sock = self.sock, None
            if sock:
                sock.close()
            if not self.closed:
                raise ReadError(f"Error receiving syslog messages: {e}", metrics) from e

        return metrics

    def close(self):
        """Release the port"""
        self.closed = True
        sock, self.sock = self.sock, None
        if sock:
            sock.close()
