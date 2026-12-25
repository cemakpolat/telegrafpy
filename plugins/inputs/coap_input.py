# plugins/inputs/coap_input.py
import asyncio
import json
import time
import logging
from typing import Optional, List
from aiocoap import Context, Message, GET, POST
from aiocoap.error import Error as CoAPError
from base import Metric, InputPlugin

class CoAPInputPlugin(InputPlugin):
    def __init__(self, uri: str, request_interval: int = 5, timeout: int = 10, method: str = "GET",
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.uri = uri
        self.request_interval = request_interval
        self.last_request_time = 0
        self.timeout = timeout
        self.method = method.upper()
        self.context = None
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

    async def _get_context(self):
        """Get or create CoAP context"""
        if self.context is None:
            try:
                self.context = await Context.create_client_context()
            except Exception as e:
                logging.error(f"Failed to create CoAP context: {e}")
                raise
        return self.context

    async def gather(self) -> list[Metric]:
        current_time = time.time()
        if current_time - self.last_request_time < self.request_interval:
            return []  # Skip if the request interval hasn't passed

        self.last_request_time = current_time

        try:
            # Get CoAP context
            protocol = await self._get_context()

            # Create request message
            if self.method == "GET":
                request = Message(code=GET, uri=self.uri)
            elif self.method == "POST":
                request = Message(code=POST, uri=self.uri)
            else:
                request = Message(code=GET, uri=self.uri)

            # Send request with timeout
            try:
                response = await asyncio.wait_for(
                    protocol.request(request).response,
                    timeout=self.timeout
                )
            except asyncio.TimeoutError:
                logging.warning(f"CoAP request timeout for {self.uri}")
                return []

            # Process response
            if response.code.is_successful():
                try:
                    # Try to decode as JSON first
                    payload_str = response.payload.decode("utf-8")
                    try:
                        data = json.loads(payload_str)
                        fields = data if isinstance(data, dict) else {"value": data}
                    except json.JSONDecodeError:
                        fields = {"value": payload_str}

                    metric = Metric(
                        name="coap",
                        tags={
                            "uri": self.uri,
                            "code": str(response.code),
                            "method": self.method
                        },
                        fields=fields
                    )
                    return [metric]

                except UnicodeDecodeError:
                    # Handle binary data
                    fields = {
                        "value": response.payload.hex(),
                        "content_format": str(response.opt.content_format) if response.opt.content_format else "binary"
                    }
                    metric = Metric(
                        name="coap",
                        tags={
                            "uri": self.uri,
                            "code": str(response.code),
                            "method": self.method,
                            "format": "binary"
                        },
                        fields=fields
                    )
                    return [metric]

            else:
                logging.error(f"CoAP request failed with code: {response.code}")
                return []

        except CoAPError as e:
            logging.error(f"CoAP protocol error for {self.uri}: {e}")
            # Reset context on protocol errors
            self.context = None
            return []
        except OSError as e:
            logging.error(f"Network error connecting to CoAP endpoint {self.uri}: {e}")
            return []
        except Exception as e:
            logging.error(f"Error fetching data from CoAP endpoint {self.uri}: {e}")
            return []