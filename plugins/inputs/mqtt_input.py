import paho.mqtt.client as mqtt
import json
import threading
import logging
import ssl
from typing import Optional, List
from base import Metric, InputPlugin, ReadError

logger = logging.getLogger(__name__)


class MQTTInputPlugin(InputPlugin):
    def __init__(self, broker: str, port: int, topic: str,
                 qos: int = 0,
                 keepalive: int = 60,
                 client_id: Optional[str] = None,
                 username: Optional[str] = None,
                 password: Optional[str] = None,
                 tls_ca_cert: Optional[str] = None,
                 tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None,
                 tls_insecure: bool = False,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.broker = broker
        self.port = port
        self.topic = topic
        self.qos = qos
        self.keepalive = keepalive
        self.username = username
        self.password = password
        self.tls_ca_cert = tls_ca_cert
        self.tls_cert = tls_cert
        self.tls_key = tls_key
        self.tls_insecure = tls_insecure
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        self.metrics = []
        self.metrics_lock = threading.Lock()
        self.connected = False
        self.error = ""  # why there is no connection, set once connecting failed

        # Set up MQTT client with optional client_id
        if client_id:
            self.client = mqtt.Client(client_id=client_id)
        else:
            self.client = mqtt.Client()

        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.on_message = self.on_message

        # Set up authentication if provided
        if self.username and self.password:
            self.client.username_pw_set(self.username, self.password)
            logger.info("MQTT authentication configured")

        # Set up TLS/SSL if provided
        if self.tls_ca_cert or self.tls_cert or self.tls_key:
            try:
                tls_context = ssl.create_default_context()

                if self.tls_ca_cert:
                    tls_context.load_verify_locations(cafile=self.tls_ca_cert)

                if self.tls_cert and self.tls_key:
                    tls_context.load_cert_chain(certfile=self.tls_cert, keyfile=self.tls_key)

                if self.tls_insecure:
                    tls_context.check_hostname = False
                    tls_context.verify_mode = ssl.CERT_NONE

                self.client.tls_set_context(tls_context)
                logger.info("MQTT TLS/SSL configured")
            except Exception as e:
                logger.error(f"Failed to configure MQTT TLS: {e}")
                raise

        # Connect to broker
        try:
            self.client.connect(self.broker, self.port, self.keepalive)
            logger.info(f"MQTT client connecting to {self.broker}:{self.port}")
        except Exception as e:
            self.error = str(e) or repr(e)
            logger.error(f"Failed to connect to MQTT broker {self.broker}:{self.port}, will keep retrying: {e}")
        # Started even when the first connect failed: paho's loop thread reconnects with backoff
        self.client.loop_start()

    def on_connect(self, client, userdata, flags, rc):
        if rc == 0:
            self.connected = True
            self.error = ""
            # Support wildcards in topic (+ for single level, # for multi-level)
            client.subscribe(self.topic, self.qos)
            logger.info(f"Connected to MQTT broker, subscribed to {self.topic}")
        else:
            self.connected = False
            self.error = mqtt.connack_string(rc)
            logger.error(f"Failed to connect to MQTT broker, return code {rc}")

    def on_disconnect(self, client, userdata, rc):
        self.connected = False
        if rc != 0:
            self.error = self.error or "connection lost"
            logger.warning(f"Unexpected disconnection from MQTT broker, return code {rc}")
        else:
            logger.info("Disconnected from MQTT broker")

    def on_message(self, client, userdata, msg):
        try:
            # Try to parse as JSON first, fall back to string
            try:
                payload = json.loads(msg.payload.decode())
                if isinstance(payload, dict):
                    fields = payload
                else:
                    fields = {"value": payload}
            except (json.JSONDecodeError, UnicodeDecodeError):
                try:
                    fields = {"value": msg.payload.decode('utf-8', errors='replace')}
                except:
                    fields = {"value": str(msg.payload)}

            metric = Metric(
                name="mqtt",
                tags={"topic": msg.topic, "qos": str(msg.qos), "broker": self.broker},
                fields=fields,
            )

            with self.metrics_lock:
                self.metrics.append(metric)

        except Exception as e:
            logger.error(f"Error processing MQTT message: {e}")

    def _apply_filters(self, metrics: List[Metric]) -> List[Metric]:
        """Apply namespace, namedrop, fielddrop, fieldpass filters"""
        filtered = []
        for metric in metrics:
            # namespace filter
            if self.namespace and not metric.name.startswith(self.namespace):
                continue

            # namedrop filter (exclude these metric names)
            if self.namedrop and metric.name in self.namedrop:
                continue

            # fielddrop filter (remove these fields)
            if self.fielddrop:
                metric.fields = {k: v for k, v in metric.fields.items() if k not in self.fielddrop}

            # fieldpass filter (keep only these fields)
            if self.fieldpass:
                metric.fields = {k: v for k, v in metric.fields.items() if k in self.fieldpass}

            # Skip metrics with no fields after filtering
            if metric.fields:
                filtered.append(metric)

        return filtered

    def gather(self) -> list[Metric]:
        """Synchronous gather method - collects metrics received since last call"""
        with self.metrics_lock:
            metrics = self.metrics.copy()
            self.metrics.clear()

        metrics = self._apply_filters(metrics)
        if self.error:
            raise ReadError(f"No connection to MQTT broker {self.broker}:{self.port}: {self.error}", metrics)
        return metrics if metrics or self.connected else None  # None: still connecting

    def close(self):
        """Clean shutdown of MQTT client"""
        try:
            self.client.loop_stop()
            self.client.disconnect()
            logger.info("MQTT client disconnected")
        except Exception as e:
            logger.error(f"Error closing MQTT client: {e}")