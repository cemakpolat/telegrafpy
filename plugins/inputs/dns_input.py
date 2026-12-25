# plugins/inputs/dns_input.py
import os
import socket
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional
from base import InputPlugin, Metric

RECORD_TYPES = {"A": 1, "NS": 2, "CNAME": 5, "SOA": 6, "PTR": 12, "MX": 15, "TXT": 16, "AAAA": 28, "SRV": 33,
                "ANY": 255}
RCODES = {0: "NOERROR", 1: "FORMERR", 2: "SERVFAIL", 3: "NXDOMAIN", 4: "NOTIMP", 5: "REFUSED"}


class DnsInput(InputPlugin):
    """Asks DNS servers for names, and reports how long the answer took and whether there was one"""

    def __init__(self, servers: Optional[List[str]] = None, domains: Optional[List[str]] = None,
                 record_type: str = "A", port: int = 53, timeout: float = 2.0):
        """servers: addresses, by default those of /etc/resolv.conf. domains: by default the root "." with NS"""
        if record_type.upper() not in RECORD_TYPES:
            raise ValueError(f"dns: record_type must be one of {', '.join(RECORD_TYPES)}")
        self.servers = servers or self._system_servers()
        self.domains = domains or ["."]
        self.record_type = record_type.upper() if domains else "NS"
        self.port, self.timeout = port, timeout
        for domain in self.domains:
            self._question(domain)  # complain about a wrong name now

    @staticmethod
    def _system_servers() -> List[str]:
        try:
            with open("/etc/resolv.conf") as f:
                servers = [line.split()[1] for line in f if line.startswith("nameserver") and len(line.split()) > 1]
        except OSError:
            servers = []
        if not servers:
            raise ValueError("dns: no servers given, and none found in /etc/resolv.conf")
        return servers

    def _question(self, domain: str) -> bytes:
        name = b""
        for label in filter(None, domain.split(".")):
            raw = label.encode("idna") if not label.isascii() else label.encode()
            if len(raw) > 63:
                raise ValueError(f"dns: {domain} is not a valid name")
            name += bytes([len(raw)]) + raw
        return name + b"\0" + struct.pack(">HH", RECORD_TYPES[self.record_type], 1)

    def gather(self) -> List[Metric]:
        pairs = [(server, domain) for server in self.servers for domain in self.domains]
        with ThreadPoolExecutor(max_workers=16) as pool:
            return list(pool.map(lambda pair: self._ask(*pair), pairs))

    def _ask(self, server: str, domain: str) -> Metric:
        tags = {"server": server, "domain": domain, "record_type": self.record_type}
        # A server that does not answer is what this plugin is there to report, not a failed read
        try:
            query_id, question = os.urandom(2), self._question(domain)
            family, kind, protocol, _, address = socket.getaddrinfo(server, self.port, type=socket.SOCK_DGRAM)[0]
            with socket.socket(family, kind, protocol) as sock:
                sock.connect(address)  # only accept packets from this server
                start = time.perf_counter()
                sock.send(query_id + struct.pack(">HHHHH", 0x0100, 1, 0, 0, 0) + question)
                while True:
                    left = self.timeout - (time.perf_counter() - start)
                    if left <= 0:
                        raise socket.timeout
                    sock.settimeout(left)
                    answer = sock.recv(4096)
                    if len(answer) >= 12 and answer[:2] == query_id:
                        break
                elapsed = (time.perf_counter() - start) * 1000
        except socket.timeout:
            return Metric("dns_query", {**tags, "result": "timeout"}, {"result_code": 1})
        except OSError as e:
            return Metric("dns_query", {**tags, "result": "error"}, {"result_code": 2, "error": str(e)})
        flags, _, answers = struct.unpack(">HHH", answer[2:8])
        rcode = flags & 15
        return Metric("dns_query", {**tags, "result": "success", "rcode": RCODES.get(rcode, str(rcode))},
                      {"result_code": 0, "rcode_value": rcode, "query_time_ms": elapsed, "answers": answers})
