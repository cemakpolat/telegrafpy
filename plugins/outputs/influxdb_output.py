# plugins/outputs/influxdb_output.py
from influxdb import InfluxDBClient
from influxdb.exceptions import InfluxDBClientError
import logging
from typing import Optional, List
from base import Metric, OutputPlugin, REJECTED_STATUS


class InfluxdbOutputPlugin(OutputPlugin):
    def __init__(self, host: str, port: int, database: str, username: str = None,
                 password: str = None, ssl: bool = False, verify_ssl: bool = True,
                 timeout: int = 5, retries: int = 3,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 tls: bool = False, tls_ca_cert: Optional[str] = None, tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None, tls_insecure: bool = False):
        self.host = host
        self.port = port
        self.database = database
        self.timeout = timeout
        self.retries = retries
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        self.connected = False
        self.client = InfluxDBClient(
            host=host,
            port=port,
            username=username,
            password=password,
            database=database,
            ssl=bool(ssl or tls or tls_ca_cert or tls_cert),
            verify_ssl=verify_ssl and not tls_insecure and (tls_ca_cert or True),  # a file name or a bool
            timeout=timeout,
            **({"cert": (tls_cert, tls_key) if tls_key else tls_cert} if tls_cert else {})
        )
        try:
            self._connect()
        except Exception as e:
            # The server may simply start later than the agent: write() tries again
            logging.error(f"InfluxDB {host}:{port} not reachable yet, will retry on write: {e}")

    def _connect(self):
        """Check the server and create the database if it is missing; raises on failure."""
        self.client.ping()
        databases = self.client.get_list_database()
        if not any(db['name'] == self.database for db in databases):
            try:
                self.client.create_database(self.database)
                logging.info(f"Created InfluxDB database: {self.database}")
            except InfluxDBClientError as e:
                # A write-only token cannot list databases, and InfluxDB 2.x cannot create
                # one here. Writing may still work; if not, the write reports why.
                logging.warning(f"InfluxDB database {self.database} was not found and cannot be created ({e}), "
                                "writing anyway. Create the InfluxDB 2.x bucket yourself if it is missing.")
        self.connected = True
        logging.info(f"Connected to InfluxDB: {self.host}:{self.port}/{self.database}")

    def write(self, metrics: list[Metric]):
        """Write metrics; raises when they could not be delivered, so that the output
        manager retries and reports it."""
        if not metrics:
            return

        if not self.connected:
            self._connect()

        points = []
        for metric in metrics:
            try:
                # Validate and convert fields to proper types
                validated_fields = {}
                for key, value in metric.fields.items():
                    if value is None:
                        continue
                    if isinstance(value, (int, float, bool, str)):
                        validated_fields[key] = value
                    else:
                        # Convert complex types to string
                        validated_fields[key] = str(value)

                if not validated_fields:
                    logging.warning(f"Metric {metric.name} has no valid fields, skipping")
                    continue

                point = {
                    "measurement": metric.name,
                    "tags": {str(k): str(v) for k, v in metric.tags.items()},  # Ensure strings
                    "fields": validated_fields,
                    "time": round(metric.timestamp * 1_000_000) * 1000,  # exact to the microsecond
                }
                points.append(point)

            except Exception as e:
                logging.error(f"Error formatting metric for InfluxDB: {e}")

        if not points:
            return

        for attempt in range(1, self.retries + 1):
            try:
                # Nanoseconds: InfluxDB 2.x ignores 'u' and would store the points in 1970
                if self.client.write_points(points, time_precision='n', database=self.database):
                    logging.debug(f"Successfully wrote {len(points)} points to InfluxDB")
                    return
                error = RuntimeError("InfluxDB write returned False")
            except InfluxDBClientError as e:
                if e.code in REJECTED_STATUS:
                    # The data itself is refused (e.g. field type conflict): sending it
                    # again cannot help, and must not count against the connection
                    logging.error(f"InfluxDB rejected points: {e}")
                    return
                error = e
            except Exception as e:
                error = e
            logging.error(f"InfluxDB write failed (attempt {attempt}/{self.retries}): {error}")
        self.connected = False  # check the server again before the next write
        raise error
