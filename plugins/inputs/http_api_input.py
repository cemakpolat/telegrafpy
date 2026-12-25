# plugins/inputs/http_api_input.py
import requests
import logging
from typing import Optional, List
from base import Metric, InputPlugin

class Http_apiInputPlugin(InputPlugin):
    def __init__(self, url: str, interval: int = 5, timeout: int = 10, headers: dict = None, auth: tuple = None,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 method: str = "GET"):
        self.method = method.lower()
        if self.method not in ("get", "post", "put", "patch", "delete", "head"):
            raise ValueError(f"Unsupported HTTP method: {method}")
        self.url = url
        self.interval = interval
        self.timeout = timeout
        self.headers = headers or {"Content-Type": "application/json"}
        # requests only treats a tuple as basic auth; config (YAML) delivers a list
        self.auth = tuple(auth) if auth else None
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

    def gather(self) -> list[Metric]:
        try:
            # requests.get / requests.post / ... chosen by the configured method
            response = getattr(requests, self.method)(
                self.url,
                timeout=self.timeout,
                headers=self.headers,
                auth=self.auth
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
                        tags={"url": self.url, "index": str(i)},
                        fields=item if isinstance(item, dict) else {"value": item}
                    ))
            else:
                metrics.append(Metric(
                    name="http_api",
                    tags={"url": self.url, "status_code": str(response.status_code)},
                    fields=data if isinstance(data, dict) else {"value": data}
                ))

            return metrics
        except requests.exceptions.Timeout:
            logging.error(f"Timeout fetching data from HTTP API: {self.url}")
            return []
        except requests.exceptions.ConnectionError:
            logging.error(f"Connection error fetching data from HTTP API: {self.url}")
            return []
        except requests.exceptions.HTTPError as e:
            logging.error(f"HTTP error fetching data from API: {e}")
            return []
        except Exception as e:
            logging.error(f"Error fetching data from HTTP API: {e}")
            return []