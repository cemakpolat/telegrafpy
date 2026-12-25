# plugins/inputs/nginx_input.py
import re
from typing import List, Optional
from urllib.parse import urlsplit
import requests
from base import InputPlugin, Metric, read_result
from plugins.http_tools import http_auth, requests_tls


class NginxInput(InputPlugin):
    """Connections and requests of Nginx servers, from the page of its stub_status module"""

    def __init__(self, urls: List[str], timeout: float = 5, username: Optional[str] = None,
                 password: Optional[str] = None, tls_ca_cert: Optional[str] = None, tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None, tls_insecure: bool = False):
        self.urls, self.timeout = urls, timeout
        self.auth = http_auth(username, password)
        self.options = requests_tls(tls_ca_cert, tls_cert, tls_key, tls_insecure)

    def gather(self) -> List[Metric]:
        metrics, errors = [], []
        for url in self.urls:
            try:
                metrics.append(self._read(url))
            except Exception as e:
                errors.append(f"Nginx {url}: {e}")
        return read_result(metrics, errors)

    def _read(self, url: str) -> Metric:
        response = requests.get(url, timeout=self.timeout, auth=self.auth, **self.options)
        response.raise_for_status()
        numbers = re.fullmatch(r"Active connections:\s*(\d+)\s+server accepts handled requests.*?\n"
                               r"\s*(\d+)\s+(\d+)\s+(\d+).*?\n"
                               r"\s*Reading:\s*(\d+)\s+Writing:\s*(\d+)\s+Waiting:\s*(\d+)\s*", response.text)
        if not numbers:
            raise ValueError("this is not a stub_status page")
        names = ("active", "accepts", "handled", "requests", "reading", "writing", "waiting")
        address = urlsplit(url)
        return Metric("nginx", {"server": address.hostname or "",
                                "port": str(address.port or (443 if address.scheme == "https" else 80))},
                      dict(zip(names, map(int, numbers.groups()))))
