# plugins/outputs/influxdb_output.py
from influxdb import InfluxDBClient
from influxdb.exceptions import InfluxDBClientError, InfluxDBServerError
import logging
from typing import Optional, List
from base import Metric, OutputPlugin


class InfluxdbOutputPlugin(OutputPlugin):
    def __init__(self, host: str, port: int, database: str, username: str = None,
                 password: str = None, ssl: bool = False, verify_ssl: bool = True,
                 timeout: int = 5, retries: int = 3,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.host = host
        self.port = port
        self.database = database
        self.timeout = timeout
        self.retries = retries
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        try:
            self.client = InfluxDBClient(
                host=host,
                port=port,
                username=username,
                password=password,
                database=database,
                ssl=ssl,
                verify_ssl=verify_ssl,
                timeout=timeout
            )

            # Test connection and create database if it doesn't exist
            try:
                self.client.ping()
                databases = self.client.get_list_database()
                if not any(db['name'] == database for db in databases):
                    self.client.create_database(database)
                    logging.info(f"Created InfluxDB database: {database}")

                self.connected = True
                logging.info(f"Connected to InfluxDB: {host}:{port}/{database}")

            except Exception as e:
                logging.error(f"Failed to initialize InfluxDB database: {e}")
                self.connected = False

        except Exception as e:
            logging.error(f"Failed to create InfluxDB client: {e}")
            self.client = None
            self.connected = False

    def write(self, metrics: list[Metric]):
        if not self.client or not self.connected:
            logging.warning("InfluxDB client not connected, skipping metrics")
            return

        if not metrics:
            return

        try:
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
                        "time": metric.timestamp,
                    }
                    points.append(point)

                except Exception as e:
                    logging.error(f"Error formatting metric for InfluxDB: {e}")

            if points:
                # Retry logic for write operations
                for attempt in range(self.retries):
                    try:
                        result = self.client.write_points(
                            points,
                            time_precision='s',
                            database=self.database
                        )
                        if result:
                            logging.debug(f"Successfully wrote {len(points)} points to InfluxDB")
                            return
                        else:
                            logging.warning("InfluxDB write returned False")

                    except InfluxDBClientError as e:
                        logging.error(f"InfluxDB client error (attempt {attempt + 1}): {e}")
                        if attempt == self.retries - 1:
                            raise

                    except InfluxDBServerError as e:
                        logging.error(f"InfluxDB server error (attempt {attempt + 1}): {e}")
                        if attempt == self.retries - 1:
                            raise

                    except Exception as e:
                        logging.error(f"Unexpected error writing to InfluxDB (attempt {attempt + 1}): {e}")
                        if attempt == self.retries - 1:
                            raise

        except Exception as e:
            logging.error(f"Failed to write metrics to InfluxDB: {e}")
            # Try to reconnect on connection errors
            if "connection" in str(e).lower():
                self.connected = False