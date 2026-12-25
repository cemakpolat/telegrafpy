# plugins/inputs/http_api_input.py
import requests
import logging
from typing import Optional, List
from base import Metric, InputPlugin, hide_secrets
from plugins.http_tools import http_auth, requests_tls

class Http_apiInputPlugin(InputPlugin):
    def __init__(self, url: str, interval: int = 5, timeout: int = 10, headers: dict = None, auth: tuple = None,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 method: str = "GET",
                 token_url: Optional[str] = None,
                 client_id: Optional[str] = None,
                 client_secret: Optional[str] = None,
                 scopes: Optional[List[str]] = None,
                 tls_ca_cert: Optional[str] = None,
                 tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None,
                 tls_insecure: bool = False,
                 oauth2: Optional[dict] = None):
        self.method = method.lower()
        if self.method not in ("get", "post", "put", "patch", "delete", "head"):
            raise ValueError(f"Unsupported HTTP method: {method}")
        self.url = url
        self.interval = interval
        self.timeout = timeout
        self.headers = headers or {"Content-Type": "application/json"}
        # requests only treats a tuple as basic auth; config (YAML) delivers a list
        self.options = requests_tls(tls_ca_cert, tls_cert, tls_key, tls_insecure)
        # token_url, client_id, client_secret, scopes: OAuth2 login. oauth2: a table with more settings, see OAuth2
        self.auth = tuple(auth) if auth else http_auth(
            token_url=token_url, client_id=client_id, client_secret=client_secret, scopes=scopes, oauth2=oauth2,
            **self.options)
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

    def gather(self) -> list[Metric]:
        # requests.get / requests.post / ... chosen by the configured method
        response = getattr(requests, self.method)(
            self.url,
            timeout=self.timeout,
            headers=self.headers,
            auth=self.auth,
            **self.options
        )
        response.raise_for_status()

        # Handle different content types
        content_type = response.headers.get('content-type', '').lower()

        if 'text/plain' in content_type:
            data = {"value": response.text.strip()}
        else:
            # Try JSON first (even when declared as JSON it may be malformed), fall back to text
            try:
                data = response.json()
            except ValueError:
                data = {"value": response.text}

        # Create metrics - handle both single metrics and arrays
        metrics = []
        if isinstance(data, list):
            for i, item in enumerate(data):
                metrics.append(Metric(
                    name="http_api",
                    tags={"url": hide_secrets(self.url), "index": str(i)},
                    fields=item if isinstance(item, dict) else {"value": item}
                ))
        else:
            metrics.append(Metric(
                name="http_api",
                tags={"url": hide_secrets(self.url), "status_code": str(response.status_code)},
                fields=data if isinstance(data, dict) else {"value": data}
            ))

        return metrics