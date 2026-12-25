import paho.mqtt.client as mqtt
import json
import logging
from typing import Optional, List
from base import Metric, OutputPlugin

class MQTTOutputPlugin(OutputPlugin):
    def __init__(self, broker: str, port: int, topic: str, qos: int = 0, keepalive: int = 60,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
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
        if not self.connected:
            logging.warning("MQTT client not connected, skipping metrics")
            return

        for metric in metrics:
            try:
                # Create proper JSON payload
                payload = {
                    "name": metric.name,
                    "tags": metric.tags,
                    "fields": metric.fields,
                    "timestamp": metric.timestamp
                }
                message = json.dumps(payload)

                result = self.client.publish(self.topic, message, qos=self.qos)
                if result.rc != mqtt.MQTT_ERR_SUCCESS:
                    logging.error(f"Failed to publish metric: {result.rc}")
            except Exception as e:
                logging.error(f"Error publishing metric to MQTT: {e}")