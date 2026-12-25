# plugins/inputs/kafka_input.py
from kafka import KafkaConsumer
import json
import logging
from typing import Optional, List
from base import Metric, InputPlugin, ReadError
from plugins.kafka_security import kafka_security

class KafkaInputPlugin(InputPlugin):
    def __init__(self, bootstrap_servers: str, topic: str, group_id: str = "telegrafpy", timeout_ms: int = 1000,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 session_timeout_ms: int = 30000,
                 heartbeat_interval_ms: int = 10000,
                 username: Optional[str] = None,
                 password: Optional[str] = None,
                 sasl_mechanism: str = "PLAIN",
                 tls: bool = False,
                 tls_ca_cert: Optional[str] = None,
                 tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None,
                 tls_insecure: bool = False):
        self.session_timeout_ms = session_timeout_ms
        self.heartbeat_interval_ms = heartbeat_interval_ms
        self.bootstrap_servers = bootstrap_servers
        self.topic = topic
        self.group_id = group_id
        self.timeout_ms = timeout_ms
        self.consumer = None
        self.security = kafka_security(username, password, sasl_mechanism, tls=tls, tls_ca_cert=tls_ca_cert,
                                       tls_cert=tls_cert, tls_key=tls_key, tls_insecure=tls_insecure)
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass
        try:
            self._initialize_consumer()
        except ReadError as e:
            logging.error(f"{e}, will retry")  # gather() connects again

    def _initialize_consumer(self):
        try:
            self.consumer = KafkaConsumer(
                self.topic,
                bootstrap_servers=self.bootstrap_servers,
                group_id=self.group_id,
                consumer_timeout_ms=self.timeout_ms,
                value_deserializer=self._deserialize_value,
                auto_offset_reset='latest',  # Start from latest messages
                enable_auto_commit=True,
                session_timeout_ms=self.session_timeout_ms,
                heartbeat_interval_ms=self.heartbeat_interval_ms,
                bootstrap_timeout_ms=10000,
                **self.security
            )
            logging.info(f"Kafka consumer initialized for topic: {self.topic}")
        except Exception as e:
            self.consumer = None
            raise ReadError(f"No connection to Kafka at {self.bootstrap_servers}: {str(e) or repr(e)}; "
                            f"warnings of kafka.net in the log say why") from e

    def _deserialize_value(self, value):
        try:
            if value is None:
                return None
            decoded = value.decode("utf-8")
            return json.loads(decoded)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {"raw_value": value.decode("utf-8", errors='replace')}

    def gather(self) -> List[Metric]:
        """Read the messages that arrived since the last call, reconnecting first if needed"""
        if not self.consumer:
            self._initialize_consumer()

        try:
            batches = self.consumer.poll(timeout_ms=self.timeout_ms)
        except Exception as e:
            # Keep the consumer: it reconnects by itself and continues where it stopped
            raise ReadError(f"Error reading Kafka topic {self.topic}: {str(e) or repr(e)}") from e

        return [
            Metric(
                name="kafka",
                tags={"topic": message.topic, "partition": str(message.partition)},
                fields=message.value if isinstance(message.value, dict) else {"value": message.value}
            )
            for messages in batches.values() for message in messages if message.value is not None
        ]

    def close(self):
        """Leave the consumer group, so its partitions are reassigned at once"""
        consumer, self.consumer = self.consumer, None
        if consumer:
            consumer.close()
