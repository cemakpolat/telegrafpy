# plugins/outputs/timescaledb_output.py
import json
import logging
import time
from datetime import datetime, timezone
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
        self.pool_size = pool_size
        self.metric_buffer = []
        self.pool = None
        self.connected = False

        try:
            self._connect()
        except Exception as e:
            # write() tries again, so a database that is down at startup is picked up later
            logger.error(f"Failed to connect to TimescaleDB: {e}")

    def _connect(self):
        """Create the connection pool and make sure the table exists."""
        pool = SimpleConnectionPool(
            minconn=1,
            maxconn=self.pool_size,
            host=self.host,
            port=self.port,
            database=self.database,
            user=self.user,
            password=self.password,
            connect_timeout=5
        )
        logger.info(f"TimescaleDB connection pool created for {self.user}@{self.host}:{self.port}/{self.database}")
        self.pool = pool

        # Test connection and create hypertable if needed
        self._init_hypertable()
        self.connected = True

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
            # Commit now: a failing create_hypertable below aborts its transaction
            # and would otherwise take the CREATE TABLE down with it
            conn.commit()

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
                conn.rollback()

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
            # (on a copy: the same Metric object is handed to every output)
            fields = metric.fields
            if self.fielddrop:
                fields = {k: v for k, v in fields.items() if k not in self.fielddrop}

            # fieldpass filter (keep only these fields)
            if self.fieldpass:
                fields = {k: v for k, v in fields.items() if k in self.fieldpass}

            # Skip metrics with no fields after filtering
            if fields:
                filtered.append(metric if fields is metric.fields
                                else Metric(metric.name, metric.tags, fields, metric.timestamp))

        return filtered

    def _write_batch(self, metrics: List[Metric]) -> int:
        """
        Write a batch of metrics to TimescaleDB.

        Args:
            metrics: List of metrics to write

        Returns:
            Number of values written, or None if the write failed and the
            batch should be sent again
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
                        # TIMESTAMPTZ column: epoch seconds must become a datetime
                        datetime.fromtimestamp(metric.timestamp, tz=timezone.utc),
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
            written_count = None
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass  # connection is gone; the pool discards closed connections
        finally:
            if conn:
                self.pool.putconn(conn)

        return written_count

    def _flush_buffer(self) -> int:
        """Send everything that is buffered, batch_size metrics per request."""
        total_written = 0

        while self.metric_buffer:
            batch = self.metric_buffer[:self.batch_size]

            written = None
            wait_time = 0.5
            for attempt in range(max(1, self.max_retries)):
                written = self._write_batch(batch)
                if written is not None:
                    break
                if attempt < self.max_retries - 1:
                    logger.warning(f"Write attempt {attempt + 1} failed, retrying in {wait_time}s...")
                    time.sleep(wait_time)
                    wait_time *= 2

            if written is None:
                # Still failing: keep the metrics for the next write().
                # ponytail: at most 10 batches are held during an outage (oldest
                # dropped first); a disk-backed queue is the upgrade.
                logger.error(f"Failed to write batch after {self.max_retries} attempts, will retry on next write")
                del self.metric_buffer[:-self.batch_size * 10]
                break

            del self.metric_buffer[:len(batch)]
            total_written += written

        return total_written

    def write(self, metrics: List[Metric]) -> int:
        """
        Write metrics to TimescaleDB. Everything is sent right away, in requests of
        at most batch_size metrics; a batch that fails stays buffered for the next call.

        Args:
            metrics: List of metrics to write

        Returns:
            Number of metrics written
        """
        if not metrics:
            return 0

        try:
            if not self.pool:
                # Database was unreachable earlier (e.g. at startup): try again
                self._connect()
            # Apply filters
            filtered_metrics = self._apply_filters(metrics)

            if not filtered_metrics:
                return 0

            self.metric_buffer.extend(filtered_metrics)
            return self._flush_buffer()

        except Exception as e:
            logger.error(f"Error in TimescaleDB write: {e}")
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
