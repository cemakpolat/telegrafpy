# plugins/inputs/amqp_input.py
import pika
import json
import logging
from typing import Optional, List
from base import Metric, InputPlugin

class AMQPInputPlugin(InputPlugin):
    def __init__(self, queue: str, host: str = "localhost", port: int = 5672,
                 username: str = None, password: str = None, vhost: str = "/",
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.queue = queue
        self.host = host
        self.port = port
        self.vhost = vhost
        self.connection = None
        self.channel = None
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        # Setup connection parameters
        if username and password:
            credentials = pika.PlainCredentials(username, password)
            self.connection_params = pika.ConnectionParameters(
                host=host, port=port, virtual_host=vhost, credentials=credentials
            )
        else:
            self.connection_params = pika.ConnectionParameters(
                host=host, port=port, virtual_host=vhost
            )

        self._initialize_connection()

    def _initialize_connection(self):
        try:
            self.connection = pika.BlockingConnection(self.connection_params)
            self.channel = self.connection.channel()

            # Declare queue (idempotent operation)
            self.channel.queue_declare(queue=self.queue, durable=True)
            logging.info(f"AMQP connection established, queue: {self.queue}")
        except Exception as e:
            logging.error(f"Failed to initialize AMQP connection: {e}")
            self.connection = None
            self.channel = None

    def gather(self) -> list[Metric]:
        if not self.connection or not self.channel:
            logging.warning("AMQP connection not available")
            return []

        metrics = []
        try:
            # Check if connection is still open
            if self.connection.is_closed:
                self._initialize_connection()
                if not self.channel:
                    return []

            # Get message with timeout
            method_frame, header_frame, body = self.channel.basic_get(
                queue=self.queue, auto_ack=False
            )

            if method_frame:
                try:
                    # Try to parse as JSON first
                    try:
                        decoded_body = body.decode("utf-8")
                        data = json.loads(decoded_body)
                        fields = data if isinstance(data, dict) else {"value": data}
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        fields = {"message": body.decode("utf-8", errors='replace')}

                    metric = Metric(
                        name="amqp",
                        tags={
                            "queue": self.queue,
                            "exchange": method_frame.exchange,
                            "routing_key": method_frame.routing_key,
                            "delivery_tag": str(method_frame.delivery_tag)
                        },
                        fields=fields
                    )
                    metrics.append(metric)

                    # Acknowledge the message
                    self.channel.basic_ack(method_frame.delivery_tag)

                except Exception as e:
                    logging.error(f"Error processing AMQP message: {e}")
                    # Negative acknowledge on error
                    self.channel.basic_nack(method_frame.delivery_tag, requeue=True)

        except pika.exceptions.AMQPConnectionError:
            logging.error("AMQP connection lost, attempting to reconnect")
            self._initialize_connection()
        except Exception as e:
            logging.error(f"Error gathering AMQP metrics: {e}")

        return metrics