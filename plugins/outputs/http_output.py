# plugins/outputs/http_output.py
import requests
import json
import logging
from typing import Optional, List
from base import Metric, OutputPlugin, REJECTED_STATUS, WriteError, write_in_batches
from plugins.http_tools import http_auth, requests_tls

class HTTPOutputPlugin(OutputPlugin):
    def __init__(self, url: str, headers: dict = None, timeout: int = 30,
                 retries: int = 3, auth: tuple = None, verify_ssl: bool = True,
                 batch_size: int = 100,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 token_url: Optional[str] = None,
                 client_id: Optional[str] = None,
                 client_secret: Optional[str] = None,
                 scopes: Optional[List[str]] = None,
                 tls_ca_cert: Optional[str] = None,
                 tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None,
                 tls_insecure: bool = False,
                 oauth2: Optional[dict] = None):
        self.url = url
        self.timeout = timeout
        self.retries = retries
        self.options = requests_tls(tls_ca_cert, tls_cert, tls_key, tls_insecure or not verify_ssl)
        # token_url, client_id, client_secret, scopes: OAuth2 login. oauth2: a table with more settings, see OAuth2
        self.auth = tuple(auth) if auth else http_auth(
            token_url=token_url, client_id=client_id, client_secret=client_secret, scopes=scopes, oauth2=oauth2,
            **self.options)
        self.verify_ssl = verify_ssl
        self.batch_size = batch_size
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        # Set default headers
        self.headers = {
            "Content-Type": "application/json",
            "User-Agent": "TelegrafPy/1.0"
        }
        if headers:
            self.headers.update(headers)

        # Configure session for connection pooling
        self.session = requests.Session()
        self.session.headers.update(self.headers)
        if self.auth:
            self.session.auth = self.auth

        # Test connection
        try:
            test_response = self.session.get(self.url, timeout=5, **self.options)
            logging.info(f"HTTP output endpoint accessible: {self.url}")
        except Exception as e:
            logging.warning(f"Could not verify HTTP endpoint {self.url}: {e}")

    def _prepare_payload(self, metrics: list[Metric]):
        """Prepare metrics for HTTP transmission"""
        payload = []
        for metric in metrics:
            try:
                metric_data = {
                    "name": metric.name,
                    "tags": metric.tags,
                    "fields": metric.fields,
                    "timestamp": metric.timestamp
                }
                json.dumps(metric_data, allow_nan=False)  # one bad metric must not fail its batch
                payload.append(metric_data)
            except Exception as e:
                logging.error(f"Error preparing metric for HTTP: {e}")

        return payload

    def write(self, metrics: list[Metric]):
        """Send metrics, batch_size per request; raises when some were not delivered"""
        write_in_batches(metrics, self.batch_size, self._send_batch, self.retries, wait=0.5)

    def _send_batch(self, metrics: list[Metric]) -> int:
        """Send one request; raises unless the endpoint took the metrics or refused them for good"""
        payload = self._prepare_payload(metrics)
        if not payload:
            return 0
        response = self.session.post(self.url, json=payload, timeout=self.timeout, **self.options)
        if response.status_code < 300:
            logging.debug(f"Successfully sent {len(payload)} metrics (status: {response.status_code})")
            return len(payload)
        error = f"HTTP endpoint {self.url} answered {response.status_code}: {response.text[:200]}"
        if response.status_code in REJECTED_STATUS:
            logging.error(f"{error}; {len(payload)} metrics skipped")
            return 0
        raise WriteError(error)

    def close(self):
        """Close the HTTP session"""
        if hasattr(self, 'session'):
            self.session.close()
            logging.info("HTTP output session closed")