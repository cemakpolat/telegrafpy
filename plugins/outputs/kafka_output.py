# plugins/outputs/kafka_output.py
from kafka import KafkaProducer
from kafka.errors import KafkaError, KafkaTimeoutError
import json
import logging
from typing import Optional, List
from base import Metric, OutputPlugin


class KafkaOutputPlugin(OutputPlugin):
    def __init__(self, bootstrap_servers: str, topic: str, acks: str = '1',
                 retries: int = 3, batch_size: int = 16384, linger_ms: int = 10,
                 compression_type: str = None,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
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

        try:
            self.producer = KafkaProducer(
                bootstrap_servers=self.bootstrap_servers,
                value_serializer=self._serialize_metric,
                key_serializer=lambda k: k.encode('utf-8') if k else None,
                acks=acks,
                retries=retries,
                batch_size=batch_size,
                linger_ms=linger_ms,
                compression_type=compression_type,
                request_timeout_ms=30000,
                api_version=(0, 10, 1)
            )
            logging.info(f"Kafka producer initialized for topic: {topic}")

        except Exception as e:
            logging.error(f"Failed to initialize Kafka producer: {e}")
            self.producer = None

    def _serialize_metric(self, metric_data):
        """Custom serializer for metrics"""
        try:
            return json.dumps(metric_data, default=str).encode('utf-8')
        except Exception as e:
            logging.error(f"Error serializing metric: {e}")
            return json.dumps({"error": "serialization_failed"}).encode('utf-8')

    def write(self, metrics: list[Metric]):
        if not self.producer:
            logging.warning("Kafka producer not initialized, skipping metrics")
            return

        if not metrics:
            return

        for metric in metrics:
            try:
                # Prepare metric data
                metric_data = {
                    "name": metric.name,
                    "tags": metric.tags,
                    "fields": metric.fields,
                    "timestamp": metric.timestamp
                }

                # Use metric name as key for partitioning
                key = metric.name

                # Send with callback for delivery confirmation
                future = self.producer.send(
                    self.topic,
                    value=metric_data,
                    key=key
                )

                # Add callback for success/error handling
                future.add_callback(self._on_success)
                future.add_errback(self._on_error)

            except KafkaTimeoutError:
                logging.error(f"Kafka timeout sending metric: {metric.name}")
            except KafkaError as e:
                logging.error(f"Kafka error sending metric: {e}")
            except Exception as e:
                logging.error(f"Unexpected error sending metric to Kafka: {e}")

        # Flush to ensure delivery
        try:
            self.producer.flush(timeout=10)
        except Exception as e:
            logging.error(f"Error flushing Kafka producer: {e}")

    def _on_success(self, metadata):
        logging.debug(f"Message sent to topic {metadata.topic} partition {metadata.partition} offset {metadata.offset}")

    def _on_error(self, exception):
        logging.error(f"Failed to send message to Kafka: {exception}")

    def close(self):
        """Close the producer gracefully"""
        if self.producer:
            try:
                self.producer.close(timeout=30)
                logging.info("Kafka producer closed")
            except Exception as e:
                logging.error(f"Error closing Kafka producer: {e}")