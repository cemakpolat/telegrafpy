# plugins/inputs/database_input.py
"""
Database Metrics Input Plugin
Executes custom SQL queries against PostgreSQL and MySQL databases
"""

import logging
import threading
from typing import Optional, List, Dict, Any
from base import Metric, InputPlugin, ReadError, read_result

logger = logging.getLogger(__name__)


class DatabaseInput(InputPlugin):
    """
    Database metrics collection plugin.

    Features:
    - PostgreSQL and MySQL support
    - Custom SQL query execution
    - Connection pooling
    - Query timeout protection
    - Field extraction from query results
    - Metric aggregation from query results
    - Thread-safe operation
    - Error recovery and graceful degradation
    """

    def __init__(self,
                 connection_string: str,
                 db_type: str = "postgresql",  # "postgresql" or "mysql"
                 queries: Optional[List[Dict[str, str]]] = None,
                 pool_size: int = 5,
                 query_timeout: int = 10,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 tls_ca_cert: Optional[str] = None, tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None, tls_insecure: bool = False):
        """
        Initialize database input plugin.

        Args:
            connection_string: Database connection string or URL
            db_type: "postgresql" or "mysql"
            queries: List of query configs with:
                     {"name": "metric_name", "query": "SELECT ... as field_name"}
            pool_size: Connection pool size
            query_timeout: Query timeout in seconds
            namespace: Optional namespace for metrics
            namedrop: Optional name drop filter
            fielddrop: Optional field drop filter
            fieldpass: Optional field pass filter
            tls_ca_cert, tls_cert, tls_key, tls_insecure: see plugins/tls.py. Without them the
                connection string and the client library decide about encryption
        """
        self.connection_string = connection_string
        self.db_type = db_type
        self.queries = queries or []
        self.pool_size = pool_size
        self.query_timeout = query_timeout
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        self._tls = self._tls_options(db_type, tls_ca_cert, tls_cert, tls_key, tls_insecure)

        self._lock = threading.RLock()
        self._pool = None

        # Validate db_type
        if self.db_type not in ("postgresql", "mysql"):
            raise ValueError(f"Unsupported db_type: {self.db_type}. Use 'postgresql' or 'mysql'")

        # Initialize connection pool
        try:
            self._initialize_pool()
        except ReadError as e:
            logger.error(f"{e}; trying again at every interval")

        if self.queries:
            logger.info(f"DatabaseInput initialized with {len(self.queries)} queries")
        else:
            logger.warning("No queries configured for database monitoring")

    @staticmethod
    def _tls_options(db_type, ca, cert, key, insecure) -> Dict[str, Any]:
        if not (ca or cert or key or insecure):
            return {}
        if db_type == "postgresql":
            options = {"sslmode": "require" if insecure else "verify-full",
                       "sslrootcert": None if insecure else ca or "system", "sslcert": cert, "sslkey": key}
        else:
            if not (ca or insecure):
                raise ValueError("mysql: tls_ca_cert is needed to check the server's certificate")
            options = {"ssl_ca": None if insecure else ca, "ssl_cert": cert, "ssl_key": key, "ssl_disabled": False,
                       "ssl_verify_cert": not insecure, "ssl_verify_identity": not insecure}
        return {k: v for k, v in options.items() if v is not None}

    def _initialize_pool(self) -> None:
        """Initialize database connection pool."""
        try:
            if self.db_type == "postgresql":
                try:
                    import psycopg2
                    from psycopg2 import pool as psycopg2_pool

                    self._pool = psycopg2_pool.SimpleConnectionPool(
                        1,
                        self.pool_size,
                        self.connection_string,
                        connect_timeout=10,
                        **self._tls,
                    )
                    logger.info("PostgreSQL connection pool initialized")

                except ImportError:
                    logger.error("psycopg2 not installed. Install with: pip install psycopg2-binary")
                    raise

            else:  # MySQL
                try:
                    import mysql.connector
                    from mysql.connector import pooling

                    # Parse connection string for MySQL (format: user:password@host:port/database)
                    config = self._parse_mysql_connection_string(self.connection_string)

                    self._pool = pooling.MySQLConnectionPool(
                        pool_name="telegrafpy_pool",
                        pool_size=self.pool_size,
                        pool_reset_session=True,
                        **config,
                        **self._tls,
                    )
                    logger.info("MySQL connection pool initialized")

                except ImportError:
                    logger.error("mysql-connector-python not installed. Install with: pip install mysql-connector-python")
                    raise

        except Exception as e:
            self._pool = None
            raise ReadError(f"No connection to the database: {e}") from e

    def _parse_mysql_connection_string(self, conn_str: str) -> Dict[str, Any]:
        """Parse MySQL connection string."""
        import re

        # Format: [mysql://]user:password@host:port/database
        match = re.match(
            r'(?:\w+://)?(?:([^:@]+)(?::([^@]*))?@)?([^:/]+)(?::(\d+))?(?:/(.+))?',
            conn_str
        )

        if not match:
            raise ValueError("Invalid MySQL connection string, expected user:password@host:port/database")

        user, password, host, port, database = match.groups()

        config = {
            'host': host or 'localhost',
            'port': int(port) if port else 3306,
        }

        if user:
            config['user'] = user
        if password:
            config['password'] = password
        if database:
            config['database'] = database

        return config

    def _execute_query(self, query_config: Dict[str, str]) -> List[Metric]:
        """Execute a single query and extract metrics."""
        metrics = []

        conn = None
        try:
            # psycopg2 pools hand out connections with getconn()/putconn(),
            # mysql.connector pools with get_connection()/conn.close()
            if self.db_type == "postgresql":
                conn = self._pool.getconn()
            else:
                conn = self._pool.get_connection()
            cursor = conn.cursor()

            # Set timeout
            if self.db_type == "postgresql":
                cursor.execute(f"SET statement_timeout = {self.query_timeout * 1000}")

            # Execute query
            query = query_config.get('query', '')
            metric_name = query_config.get('name', 'database_metric')

            cursor.execute(query)

            # Fetch results
            columns = [desc[0] for desc in cursor.description] if cursor.description else []
            rows = cursor.fetchall()

            for row in rows:
                fields = {}
                tags = {"metric_name": metric_name}

                for col_name, value in zip(columns, row):
                    if isinstance(value, (int, float)):
                        fields[col_name] = value
                    elif isinstance(value, str):
                        # Try to treat as a tag
                        tags[col_name] = value
                    else:
                        # Try to convert other types
                        try:
                            fields[col_name] = float(value)
                        except (ValueError, TypeError):
                            tags[col_name] = str(value)

                if fields:
                    metric = Metric(
                        name=metric_name,
                        tags=tags,
                        fields=fields,
                    )
                    metrics.append(metric)

            cursor.close()

        finally:
            if conn:
                try:
                    # End the transaction: a failed query would otherwise leave the
                    # pooled connection unusable ("current transaction is aborted")
                    conn.rollback()
                except Exception as e:
                    logger.debug(f"Connection is gone: {e}")
                try:
                    # Also when it is gone, or it would occupy its place in the pool forever
                    if self.db_type == "postgresql":
                        self._pool.putconn(conn)
                    else:
                        conn.close()
                except Exception as e:
                    logger.debug(f"Error returning connection to pool: {e}")

        return metrics

    def gather(self) -> List[Metric]:
        """Gather database metrics."""
        with self._lock:
            if not self._pool:
                # Database was unreachable earlier (e.g. at startup): try again
                self._initialize_pool()

            metrics, errors = [], []
            for query_config in self.queries:
                try:
                    metrics.extend(self._execute_query(query_config))
                except Exception as e:
                    error = f"query {query_config.get('name', 'unknown')}: {str(e).strip()}"
                    logger.error(f"Database {error}")
                    errors.append(error)

            return read_result(metrics, errors)

    def close(self):
        """Close the connections"""
        with self._lock:
            pool, self._pool = self._pool, None
            if pool and self.db_type == "postgresql":
                pool.closeall()
