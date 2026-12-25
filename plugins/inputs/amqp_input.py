# plugins/inputs/amqp_input.py
import pika
import json
import logging
from typing import Optional, List
from base import Metric, InputPlugin, ReadError
from plugins.tls import tls_context

class AMQPInputPlugin(InputPlugin):
    def __init__(self, queue: str, host: str = "localhost", port: int = 5672,
                 username: str = None, password: str = None, vhost: str = "/",
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 max_messages: int = 1000,
                 tls: bool = False, tls_ca_cert: Optional[str] = None, tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None, tls_insecure: bool = False):
        """The tls settings are explained in plugins/tls.py; brokers usually use port 5671 for TLS"""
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
        self.max_messages = max_messages  # read at most this many per interval

        # Setup connection parameters
        options = {}
        if username and password:
            options["credentials"] = pika.PlainCredentials(username, password)
        context = tls_context(tls, tls_ca_cert, tls_cert, tls_key, tls_insecure)
        if context:
            options["ssl_options"] = pika.SSLOptions(context, host)
        self.connection_params = pika.ConnectionParameters(host=host, port=port, virtual_host=vhost, **options)

        try:
            self._initialize_connection()
        except Exception as e:
            logging.error(f"{e}; trying again at every interval")

    def _initialize_connection(self):
        try:
            self.connection = pika.BlockingConnection(self.connection_params)
            self.channel = self.connection.channel()

            # Declare queue (idempotent operation)
            self.channel.queue_declare(queue=self.queue, durable=True)
            logging.info(f"AMQP connection established, queue: {self.queue}")
        except Exception as e:
            self.connection = None
            self.channel = None
            raise ReadError(f"No connection to AMQP broker {self.host}:{self.port}: {str(e) or repr(e)}") from e

    def gather(self) -> List[Metric]:
        """Read the messages waiting in the queue, reconnecting first if needed"""
        if not self.connection or self.connection.is_closed or not self.channel or self.channel.is_closed:
            self._initialize_connection()

        metrics = []
        try:
            while len(metrics) < self.max_messages:
                method, _, body = self.channel.basic_get(queue=self.queue, auto_ack=False)
                if not method:
                    break  # queue is empty
                text = body.decode("utf-8", errors="replace")
                try:
                    data = json.loads(text)
                    fields = data if isinstance(data, dict) else {"value": data}
                except json.JSONDecodeError:
                    fields = {"message": text}
                metrics.append(Metric(
                    name="amqp",
                    tags={"queue": self.queue, "exchange": method.exchange, "routing_key": method.routing_key},
                    fields=fields
                ))
                self.channel.basic_ack(method.delivery_tag)
        except Exception as e:
            self.connection = self.channel = None  # reconnect at the next interval
            raise ReadError(f"Error reading AMQP queue {self.queue}: {str(e) or repr(e)}", metrics) from e
        return metrics

    def close(self):
        """Close the connection to the broker"""
        connection, self.connection, self.channel = self.connection, None, None
        if connection and connection.is_open:
            connection.close()
