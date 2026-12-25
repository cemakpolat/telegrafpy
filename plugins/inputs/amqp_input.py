# plugins/inputs/amqp_input.py
import pika
import json
import time
import logging
from typing import Optional, List
from base import Metric, InputPlugin, ReadError
from plugins.tls import tls_context

MAX_SECONDS = 4  # how long a read may last (the agent waits 5 when it stops)
PREFETCH = 500  # messages the broker sends ahead; they are confirmed in groups of half that size


class AMQPInputPlugin(InputPlugin):
    def __init__(self, queue: str, host: str = "localhost", port: int = 5672,
                 username: str = None, password: str = None, vhost: str = "/",
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 max_messages: int = 50_000,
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
            self.channel.basic_qos(prefetch_count=PREFETCH)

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

        metrics, new, tag, cut_off = [], [], 0, False
        deadline = time.monotonic() + MAX_SECONDS

        def confirm():
            if new:
                self.channel.basic_ack(tag, multiple=True)
                metrics.extend(new)
                new.clear()

        try:
            waiting = self.channel.queue_declare(queue=self.queue, passive=True).method.message_count
            if not waiting:
                return []
            # Only what is there now, so that a steady stream does not keep this read from ending
            for method, _, body in self.channel.consume(self.queue, inactivity_timeout=1):
                if not method:
                    break  # another program took the rest
                text = body.decode("utf-8", errors="replace")
                try:
                    data = json.loads(text)
                    fields = data if isinstance(data, dict) else {"value": data}
                except json.JSONDecodeError:
                    fields = {"message": text}
                new.append(Metric(
                    name="amqp",
                    tags={"queue": self.queue, "exchange": method.exchange, "routing_key": method.routing_key},
                    fields=fields
                ))
                tag = method.delivery_tag
                if len(new) >= PREFETCH // 2:
                    confirm()
                count = len(metrics) + len(new)
                if count >= waiting:
                    break
                if count >= self.max_messages or time.monotonic() > deadline:
                    cut_off = True
                    break
            confirm()
            self.channel.cancel()  # gives back what was sent ahead
        except Exception as e:
            # The broker delivers what was not confirmed once more, so it is not in metrics
            self.connection = self.channel = None  # reconnect at the next interval
            raise ReadError(f"Error reading AMQP queue {self.queue}: {str(e) or repr(e)}", metrics) from e
        if cut_off:
            logging.warning(f"AMQP queue {self.queue}: {waiting - len(metrics)} messages are still waiting, "
                            f"use a shorter interval or a higher max_messages if this number grows")
        return metrics

    def close(self):
        """Close the connection to the broker"""
        connection, self.connection, self.channel = self.connection, None, None
        if connection and connection.is_open:
            connection.close()
