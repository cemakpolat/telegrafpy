# plugins/inputs/kafka_input.py
from kafka import KafkaConsumer
from kafka.errors import KafkaError
import json
import logging
from typing import Optional, List
from base import Metric, InputPlugin

class KafkaInputPlugin(InputPlugin):
    def __init__(self, bootstrap_servers: str, topic: str, group_id: str = "telegrafpy", timeout_ms: int = 1000,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 session_timeout_ms: int = 30000,
                 heartbeat_interval_ms: int = 10000):
        self.session_timeout_ms = session_timeout_ms
        self.heartbeat_interval_ms = heartbeat_interval_ms
        self.bootstrap_servers = bootstrap_servers
        self.topic = topic
        self.group_id = group_id
        self.timeout_ms = timeout_ms
        self.consumer = None
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass
        self._initialize_consumer()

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
                heartbeat_interval_ms=self.heartbeat_interval_ms
            )
            logging.info(f"Kafka consumer initialized for topic: {self.topic}")
        except Exception as e:
            logging.error(f"Failed to initialize Kafka consumer: {e}")
            self.consumer = None

    def _deserialize_value(self, value):
        try:
            if value is None:
                return None
            decoded = value.decode("utf-8")
            return json.loads(decoded)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {"raw_value": value.decode("utf-8", errors='replace')}

    def gather(self) -> list[Metric]:
        if not self.consumer:
            logging.warning("Kafka consumer not initialized")
            return []

        metrics = []
        try:
            # Use poll to get messages with timeout
            message_batch = self.consumer.poll(timeout_ms=self.timeout_ms)

            for topic_partition, messages in message_batch.items():
                for message in messages:
                    try:
                        # Handle different data types
                        data = message.value
                        if data is None:
                            continue

                        # Create metric with comprehensive metadata
                        metric = Metric(
                            name="kafka",
                            tags={
                                "topic": message.topic,
                                "partition": str(message.partition),
                                "offset": str(message.offset)
                            },
                            fields=data if isinstance(data, dict) else {"value": data}
                        )
                        metrics.append(metric)
                    except Exception as e:
                        logging.error(f"Error processing Kafka message: {e}")

        except KafkaError as e:
            logging.error(f"Kafka error: {e}")
            # Try to reinitialize consumer on error
            self._initialize_consumer()
        except Exception as e:
            logging.error(f"Error gathering Kafka metrics: {e}")

        return metrics

    def close(self):
        """Leave the consumer group, so its partitions are reassigned at once"""
        consumer, self.consumer = self.consumer, None
        if consumer:
            consumer.close()
