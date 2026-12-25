# plugins/outputs/http_output.py
import requests
import json
import logging
from typing import Optional, List
from base import Metric, OutputPlugin

class HTTPOutputPlugin(OutputPlugin):
    def __init__(self, url: str, headers: dict = None, timeout: int = 30,
                 retries: int = 3, auth: tuple = None, verify_ssl: bool = True,
                 batch_size: int = 100,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.url = url
        self.timeout = timeout
        self.retries = retries
        self.auth = tuple(auth) if auth else None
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
        if auth:
            self.session.auth = self.auth

        # Test connection
        try:
            test_response = self.session.get(self.url, timeout=5, verify=self.verify_ssl)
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
                payload.append(metric_data)
            except Exception as e:
                logging.error(f"Error preparing metric for HTTP: {e}")

        return payload

    def write(self, metrics: list[Metric]):
        if not metrics:
            return

        # Process metrics in batches
        for i in range(0, len(metrics), self.batch_size):
            batch = metrics[i:i + self.batch_size]
            self._send_batch(batch)

    def _send_batch(self, metrics: list[Metric]):
        """Send a batch of metrics to the HTTP endpoint"""
        payload = self._prepare_payload(metrics)
        if not payload:
            return

        for attempt in range(self.retries):
            try:
                # Send metrics to the HTTP endpoint
                response = self.session.post(
                    self.url,
                    json=payload,
                    timeout=self.timeout,
                    verify=self.verify_ssl
                )

                # Check response status
                if response.status_code == 200:
                    logging.debug(f"Successfully sent {len(payload)} metrics to HTTP endpoint")
                    return
                elif response.status_code in [201, 202, 204]:
                    logging.debug(f"Successfully sent {len(payload)} metrics (status: {response.status_code})")
                    return
                else:
                    response.raise_for_status()

            except requests.exceptions.ConnectionError as e:
                logging.error(f"Connection error sending to HTTP endpoint (attempt {attempt + 1}): {e}")
                if attempt == self.retries - 1:
                    logging.error(f"Failed to send metrics after {self.retries} attempts")

            except requests.exceptions.Timeout as e:
                logging.error(f"Timeout sending to HTTP endpoint (attempt {attempt + 1}): {e}")
                if attempt == self.retries - 1:
                    logging.error(f"Failed to send metrics after {self.retries} attempts")

            except requests.exceptions.HTTPError as e:
                logging.error(f"HTTP error sending metrics (attempt {attempt + 1}): {e}")
                # Don't retry on client errors (4xx)
                if 400 <= response.status_code < 500:
                    logging.error(f"Client error {response.status_code}, not retrying")
                    break
                if attempt == self.retries - 1:
                    logging.error(f"Failed to send metrics after {self.retries} attempts")

            except Exception as e:
                logging.error(f"Unexpected error sending metrics to HTTP endpoint (attempt {attempt + 1}): {e}")
                if attempt == self.retries - 1:
                    logging.error(f"Failed to send metrics after {self.retries} attempts")

    def close(self):
        """Close the HTTP session"""
        if hasattr(self, 'session'):
            self.session.close()
            logging.info("HTTP output session closed")