# plugins/outputs/kafka_output.py
from kafka import KafkaProducer
from kafka.errors import KafkaError
import json
import logging
from typing import Optional, List
from base import Metric, OutputPlugin
from plugins.kafka_security import kafka_security


class KafkaOutputPlugin(OutputPlugin):
    def __init__(self, bootstrap_servers: str, topic: str, acks: str = '1',
                 retries: int = 3, batch_size: int = 16384, linger_ms: int = 10,
                 compression_type: str = None,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 username: Optional[str] = None,
                 password: Optional[str] = None,
                 sasl_mechanism: str = "PLAIN",
                 tls: bool = False,
                 tls_ca_cert: Optional[str] = None,
                 tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None,
                 tls_insecure: bool = False):
        self.bootstrap_servers = bootstrap_servers
        self.topic = topic
        self.producer = None
        self.retries = retries
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        # kafka-python expects 0, 1 or 'all'; a TOML string such as "1" (and this
        # plugin's own default) must become an int or the produce request cannot be encoded
        if isinstance(acks, str) and acks.lstrip('-').isdigit():
            acks = int(acks)

        self.producer_config = dict(
            bootstrap_servers=self.bootstrap_servers,
            value_serializer=self._serialize_metric,
            key_serializer=lambda k: k.encode('utf-8') if k else None,
            acks=acks,
            retries=retries,
            batch_size=batch_size,
            linger_ms=linger_ms,
            compression_type=compression_type,
            request_timeout_ms=30000,
            bootstrap_timeout_ms=10000,
            **kafka_security(username, password, sasl_mechanism, tls=tls, tls_ca_cert=tls_ca_cert,
                             tls_cert=tls_cert, tls_key=tls_key, tls_insecure=tls_insecure),
        )
        try:
            self._connect()
        except Exception as e:
            # write() tries again, so a broker that is down at startup is picked up later
            logging.error(f"{e}, will retry")

    def _connect(self):
        try:
            self.producer = KafkaProducer(**self.producer_config)
        except Exception as e:
            raise KafkaError(f"No connection to Kafka at {self.bootstrap_servers}: {str(e) or repr(e)}; "
                             f"warnings of kafka.net in the log say why") from e
        logging.info(f"Kafka producer initialized for topic: {self.topic}")

    def _serialize_metric(self, metric_data):
        """Custom serializer for metrics"""
        try:
            return json.dumps(metric_data, default=str).encode('utf-8')
        except Exception as e:
            logging.error(f"Error serializing metric: {e}")
            return json.dumps({"error": "serialization_failed"}).encode('utf-8')

    def write(self, metrics: list[Metric]):
        """Send metrics, keyed by name. Raises when any was not delivered, so that the
        output manager retries and counts the failure."""
        if not metrics:
            return
        if not self.producer:
            self._connect()

        futures = [
            self.producer.send(self.topic, key=metric.name, value={
                "name": metric.name,
                "tags": metric.tags,
                "fields": metric.fields,
                "timestamp": metric.timestamp
            }) for metric in metrics
        ]
        self.producer.flush(timeout=10)
        failed = [f for f in futures if not f.succeeded()]
        if failed:
            raise KafkaError(f"{len(failed)} of {len(metrics)} metrics not delivered to "
                             f"{self.topic}: {failed[0].exception or 'timed out'}")

    def close(self):
        """Close the producer gracefully"""
        if self.producer:
            try:
                self.producer.close(timeout=30)
                logging.info("Kafka producer closed")
            except Exception as e:
                logging.error(f"Error closing Kafka producer: {e}")