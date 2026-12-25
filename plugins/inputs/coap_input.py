# plugins/inputs/coap_input.py
import asyncio
import json
import time
import logging
from typing import Optional, List
from aiocoap import Context, Message, GET, POST
from aiocoap.error import Error as CoAPError
from base import Metric, InputPlugin, ReadError, hide_secrets
from plugins.tls import tls_context


class CoAPInputPlugin(InputPlugin):
    def __init__(self, uri: str, request_interval: int = 5, timeout: int = 10, method: str = "GET",
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 tls_ca_cert: Optional[str] = None, tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None, tls_insecure: bool = False,
                 psk_identity: Optional[str] = None, psk: Optional[str] = None):
        """uri: coap://, coaps+tcp:// (TLS, with the tls_* settings) or coaps:// (DTLS, with a
        shared key: psk_identity and psk, and needs pip install DTLSSocket)"""
        scheme = uri.partition("://")[0]
        if (tls_ca_cert or tls_cert or tls_key or tls_insecure) and scheme != "coaps+tcp":
            raise ValueError("coap: the tls_* settings need a coaps+tcp:// address")
        if (scheme == "coaps") != bool(psk_identity and psk):
            raise ValueError("coap: a coaps:// address needs psk_identity and psk, and other addresses do not take them")
        self.tls = tls_context(scheme == "coaps+tcp", tls_ca_cert, tls_cert, tls_key, tls_insecure)
        if psk:
            try:
                import DTLSSocket  # noqa: F401
            except ImportError as e:
                raise ImportError("coaps:// needs DTLSSocket: pip install DTLSSocket") from e
        self.psk = (psk_identity, psk)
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
                context = await Context.create_client_context()
                if self.tls:
                    context.client_credentials.ssl_client_context = lambda scheme, host: self.tls
                if self.psk[1]:
                    context.client_credentials.load_from_dict({f"coaps://{self.uri.split('/')[2]}/*": {
                        "dtls": {"client-identity": {"ascii": self.psk[0]}, "psk": {"ascii": self.psk[1]}}}})
                self.context = context
            except Exception as e:
                logging.error(f"Failed to create CoAP context: {e}")
                raise
        return self.context

    async def gather(self) -> list[Metric]:
        current_time = time.time()
        if current_time - self.last_request_time < self.request_interval:
            return None  # not due yet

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
                raise ReadError(f"CoAP request to {self.uri} timed out") from None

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
                            "uri": hide_secrets(self.uri),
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
                            "uri": hide_secrets(self.uri),
                            "code": str(response.code),
                            "method": self.method,
                            "format": "binary"
                        },
                        fields=fields
                    )
                    return [metric]

            else:
                raise ReadError(f"CoAP request to {self.uri} failed with code {response.code}")

        except CoAPError as e:
            # Start over with a new context
            context, self.context = self.context, None
            if context:
                await context.shutdown()
            raise ReadError(f"CoAP request to {self.uri} failed: {str(e) or repr(e)}") from e
