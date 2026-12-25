# plugins/outputs/timescaledb_output.py
import json
import logging
from typing import Optional, List
from base import Metric, OutputPlugin

logger = logging.getLogger(__name__)

# psycopg2 is an optional dependency — guard the import so the plugin module
# can be discovered/imported even when the driver is not installed. The driver
# is only required to actually instantiate TimescaleDBOutput.
try:
    import psycopg2
    from psycopg2 import sql, extras
    from psycopg2.pool import SimpleConnectionPool
    from psycopg2.errors import Error as PostgresError
    _PSYCOPG2_AVAILABLE = True
except ImportError:
    psycopg2 = None
    sql = extras = None
    SimpleConnectionPool = None
    PostgresError = Exception
    _PSYCOPG2_AVAILABLE = False


class TimescaleDBOutput(OutputPlugin):
    """TimescaleDB output plugin for time-series metrics storage with connection pooling."""

    def __init__(self, host: str = "localhost", port: int = 5432,
                 database: str = "telegrafpy", user: str = "postgres",
                 password: str = "", table_name: str = "metrics",
                 batch_size: int = 100, pool_size: int = 5,
                 max_retries: int = 3,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        """
        Initialize TimescaleDB output plugin.

        Args:
            host: PostgreSQL host
            port: PostgreSQL port
            database: Database name
            user: Database user
            password: Database password
            table_name: Table name for metrics
            batch_size: Number of metrics to batch before writing
            pool_size: Connection pool size
            max_retries: Maximum retry attempts for failed writes
            namespace: Filter metrics by namespace prefix
            namedrop: List of metric names to exclude
            fielddrop: List of field names to exclude
            fieldpass: List of field names to include (whitelist)
        """
        if not _PSYCOPG2_AVAILABLE:
            raise ImportError(
                "TimescaleDBOutput requires psycopg2. Install with: pip install psycopg2-binary"
            )
        self.host = host
        self.port = port
        self.database = database
        self.user = user
        self.password = password
        self.table_name = table_name
        self.batch_size = batch_size
        self.max_retries = max_retries
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass
        self.metric_buffer = []

        try:
            # Create connection pool
            self.pool = SimpleConnectionPool(
                minconn=1,
                maxconn=pool_size,
                host=host,
                port=port,
                database=database,
                user=user,
                password=password,
                connect_timeout=5
            )
            logger.info(f"TimescaleDB connection pool created for {user}@{host}:{port}/{database}")

            # Test connection and create hypertable if needed
            self._init_hypertable()
            self.connected = True

        except PostgresError as e:
            logger.error(f"Failed to connect to TimescaleDB: {e}")
            self.pool = None
            self.connected = False
        except Exception as e:
            logger.error(f"Failed to initialize TimescaleDB plugin: {e}")
            self.pool = None
            self.connected = False

    def _init_hypertable(self):
        """Create hypertable if it doesn't exist."""
        conn = None
        try:
            conn = self.pool.getconn()
            cursor = conn.cursor()

            # Create table with TIMESTAMPTZ for TimescaleDB
            create_table_sql = sql.SQL("""
                CREATE TABLE IF NOT EXISTS {table} (
                    time TIMESTAMPTZ NOT NULL,
                    metric_name TEXT NOT NULL,
                    value FLOAT8 NOT NULL,
                    tags JSONB,
                    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
                )
            """).format(table=sql.Identifier(self.table_name))

            cursor.execute(create_table_sql)

            # Convert to hypertable if not already
            try:
                convert_hypertable_sql = sql.SQL("""
                    SELECT create_hypertable({table}, 'time', if_not_exists => TRUE)
                """).format(table=sql.Literal(self.table_name))
                cursor.execute(convert_hypertable_sql)
                logger.info(f"Created/verified hypertable: {self.table_name}")
            except Exception as e:
                # Hypertable might already exist, this is ok
                logger.debug(f"Hypertable creation info: {e}")

            # Create index on metric_name for better query performance
            create_index_sql = sql.SQL("""
                CREATE INDEX IF NOT EXISTS {idx_name} ON {table} (metric_name, time DESC)
            """).format(
                idx_name=sql.Identifier(f"idx_{self.table_name}_metric_time"),
                table=sql.Identifier(self.table_name)
            )
            cursor.execute(create_index_sql)

            conn.commit()
            logger.info(f"TimescaleDB hypertable {self.table_name} initialized successfully")

        except Exception as e:
            logger.error(f"Failed to initialize hypertable: {e}")
            if conn:
                conn.rollback()
        finally:
            if conn:
                self.pool.putconn(conn)

    def _apply_filters(self, metrics: List[Metric]) -> List[Metric]:
        """Apply namespace, namedrop, fielddrop, fieldpass filters."""
        filtered = []
        for metric in metrics:
            # namespace filter
            if self.namespace and not metric.name.startswith(self.namespace):
                continue

            # namedrop filter (exclude these metric names)
            if self.namedrop and metric.name in self.namedrop:
                continue

            # fielddrop filter (remove these fields)
            if self.fielddrop:
                metric.fields = {k: v for k, v in metric.fields.items() if k not in self.fielddrop}

            # fieldpass filter (keep only these fields)
            if self.fieldpass:
                metric.fields = {k: v for k, v in metric.fields.items() if k in self.fieldpass}

            # Skip metrics with no fields after filtering
            if metric.fields:
                filtered.append(metric)

        return filtered

    def _write_batch(self, metrics: List[Metric]) -> int:
        """
        Write a batch of metrics to TimescaleDB.

        Args:
            metrics: List of metrics to write

        Returns:
            Number of metrics successfully written
        """
        if not metrics:
            return 0

        conn = None
        written_count = 0

        try:
            conn = self.pool.getconn()
            cursor = conn.cursor()

            # Prepare batch insert data
            insert_sql = sql.SQL("""
                INSERT INTO {table} (time, metric_name, value, tags)
                VALUES (%s, %s, %s, %s)
            """).format(table=sql.Identifier(self.table_name))

            rows = []
            for metric in metrics:
                for field_name, field_value in metric.fields.items():
                    # Skip non-numeric values
                    if not isinstance(field_value, (int, float, bool)):
                        logger.debug(f"Skipping non-numeric field {field_name}={field_value}")
                        continue

                    # Convert numeric values
                    try:
                        numeric_value = float(field_value)
                    except (ValueError, TypeError):
                        logger.warning(f"Could not convert {field_name}={field_value} to float")
                        continue

                    rows.append((
                        metric.timestamp,
                        f"{metric.name}_{field_name}",
                        numeric_value,
                        json.dumps(metric.tags) if metric.tags else None
                    ))

            if rows:
                extras.execute_batch(cursor, insert_sql, rows, page_size=100)
                conn.commit()
                written_count = len(rows)
                logger.debug(f"Wrote {written_count} metrics to TimescaleDB")

        except Exception as e:
            logger.error(f"Error writing batch to TimescaleDB: {e}")
            if conn:
                conn.rollback()
        finally:
            if conn:
                self.pool.putconn(conn)

        return written_count

    def write(self, metrics: List[Metric]) -> int:
        """
        Write metrics to TimescaleDB with batching and retry logic.

        Args:
            metrics: List of metrics to write

        Returns:
            Number of metrics written
        """
        if not self.connected or not self.pool:
            logger.warning("TimescaleDB not connected, skipping metrics")
            return 0

        if not metrics:
            return 0

        try:
            # Apply filters
            filtered_metrics = self._apply_filters(metrics)

            if not filtered_metrics:
                return 0

            # Add to buffer
            self.metric_buffer.extend(filtered_metrics)

            total_written = 0

            # Write batches with retry logic
            while len(self.metric_buffer) >= self.batch_size:
                batch = self.metric_buffer[:self.batch_size]
                self.metric_buffer = self.metric_buffer[self.batch_size:]

                for attempt in range(self.max_retries):
                    try:
                        written = self._write_batch(batch)
                        total_written += written
                        break
                    except Exception as e:
                        if attempt < self.max_retries - 1:
                            logger.warning(f"Write attempt {attempt + 1} failed: {e}, retrying...")
                        else:
                            logger.error(f"Failed to write batch after {self.max_retries} attempts")
                            # Put failed metrics back in buffer for next attempt
                            self.metric_buffer = batch + self.metric_buffer
                            self.connected = False
                            break

            return total_written

        except Exception as e:
            logger.error(f"Error in TimescaleDB write: {e}")
            self.connected = False
            return 0

    def close(self):
        """Flush remaining metrics and cleanup resources."""
        try:
            if self.metric_buffer:
                logger.info(f"Flushing {len(self.metric_buffer)} remaining metrics to TimescaleDB")
                self._write_batch(self.metric_buffer)
                self.metric_buffer = []

            if self.pool:
                self.pool.closeall()
                logger.info("TimescaleDB connection pool closed")

        except Exception as e:
            logger.error(f"Error closing TimescaleDB plugin: {e}")
