import paho.mqtt.client as mqtt
import json
import logging
from typing import Optional, List
from base import Metric, OutputPlugin, WriteError
from plugins.tls import tls_context

class MQTTOutputPlugin(OutputPlugin):
    def __init__(self, broker: str, port: int, topic: str, qos: int = 0, keepalive: int = 60,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 username: Optional[str] = None,
                 password: Optional[str] = None,
                 tls: bool = False,
                 tls_ca_cert: Optional[str] = None,
                 tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None,
                 tls_insecure: bool = False):
        self.broker = broker
        self.port = port
        self.topic = topic
        self.qos = qos
        self.keepalive = keepalive
        self.connected = False
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        # Set up MQTT client
        self.client = mqtt.Client()
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.on_publish = self.on_publish
        if username:
            self.client.username_pw_set(username, password)
        context = tls_context(tls, tls_ca_cert, tls_cert, tls_key, tls_insecure)
        if context:
            self.client.tls_set_context(context)

        try:
            # connect_async + loop_start: the network loop connects and keeps
            # retrying, so a broker that is down at startup is picked up later
            self.client.connect_async(self.broker, self.port, self.keepalive)
            self.client.loop_start()
        except Exception as e:
            logging.error(f"Failed to connect to MQTT broker {self.broker}:{self.port}: {e}")

    def on_connect(self, client, userdata, flags, rc):
        if rc == 0:
            self.connected = True
            logging.info(f"Connected to MQTT broker for publishing")
        else:
            logging.error(f"Failed to connect to MQTT broker, return code {rc}")

    def on_disconnect(self, client, userdata, rc):
        self.connected = False
        logging.warning("Disconnected from MQTT broker")

    def on_publish(self, client, userdata, mid):
        logging.debug(f"Message {mid} published successfully")

    def write(self, metrics: list[Metric]):
        """Publish metrics; raises when there is no connection. With qos 0 that is the only
        failure MQTT can report, with qos 1 and 2 the client itself sees to the delivery."""
        if not self.connected:
            raise WriteError(f"not connected to MQTT broker {self.broker}:{self.port}")

        for i, metric in enumerate(metrics):
            try:
                message = json.dumps({
                    "name": metric.name,
                    "tags": metric.tags,
                    "fields": metric.fields,
                    "timestamp": metric.timestamp
                })
            except (TypeError, ValueError) as e:
                logging.error(f"Metric {metric.name} cannot be sent as JSON, skipped: {e}")
                continue

            result = self.client.publish(self.topic, message, qos=self.qos)
            if result.rc == mqtt.MQTT_ERR_NO_CONN and self.qos > 0:
                continue  # queued by the client, which sends it after reconnecting
            if result.rc != mqtt.MQTT_ERR_SUCCESS:
                raise WriteError(f"MQTT publish failed: {mqtt.error_string(result.rc)}", metrics[i:])

    def close(self):
        """Disconnect and stop the network thread"""
        self.client.disconnect()
        self.client.loop_stop()
