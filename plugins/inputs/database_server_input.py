# plugins/inputs/database_server_input.py
"""Statistics that PostgreSQL and MySQL keep about themselves. Own queries: [inputs.database]"""
from typing import List, Optional
from base import Metric, ReadError
from plugins.inputs.database_input import DatabaseInput

POSTGRESQL = [
    {"name": "postgresql", "query": """
        SELECT datname AS db, numbackends, xact_commit, xact_rollback, blks_read, blks_hit, tup_returned, tup_fetched,
               tup_inserted, tup_updated, tup_deleted, conflicts, temp_files, temp_bytes, deadlocks, blk_read_time,
               blk_write_time,
               CASE WHEN has_database_privilege(datname, 'CONNECT') THEN pg_database_size(datname) ELSE 0 END AS size
        FROM pg_stat_database WHERE datname IS NOT NULL AND datname NOT IN ('template0', 'template1')"""},
    {"name": "postgresql_connections", "query": """
        SELECT count(*) AS total, count(*) FILTER (WHERE state = 'active') AS active,
               count(*) FILTER (WHERE state = 'idle') AS idle,
               count(*) FILTER (WHERE state LIKE 'idle in transaction%') AS idle_in_transaction,
               count(*) FILTER (WHERE wait_event_type = 'Lock') AS waiting_for_lock,
               current_setting('max_connections')::int AS max
        FROM pg_stat_activity WHERE backend_type = 'client backend'"""},
    {"name": "postgresql_replication", "query": """
        SELECT application_name, coalesce(host(client_addr), 'local') AS client, state,
               pg_wal_lsn_diff(sent_lsn, replay_lsn) AS lag_bytes
        FROM pg_stat_replication WHERE replay_lsn IS NOT NULL"""},
]


class PostgresqlInput(DatabaseInput):
    """Transactions, reads, writes, sizes, connections and replication lag. For everything to
    be visible the user should be a member of pg_monitor."""

    def __init__(self, connection_string: str, query_timeout: int = 10,
                 tls_ca_cert: Optional[str] = None, tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None, tls_insecure: bool = False):
        super().__init__(connection_string, "postgresql", POSTGRESQL, pool_size=1, query_timeout=query_timeout,
                         tls_ca_cert=tls_ca_cert, tls_cert=tls_cert, tls_key=tls_key, tls_insecure=tls_insecure)


class MysqlInput(DatabaseInput):
    """All numbers of SHOW GLOBAL STATUS as one metric, and the limit for connections"""

    def __init__(self, connection_string: str, replication: bool = False, table_sizes: bool = False,
                 query_statistics: int = 0, user_statistics: bool = False, index_statistics: bool = False,
                 tls_ca_cert: Optional[str] = None, tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None, tls_insecure: bool = False):
        """connection_string: user:password@host:port
        replication: state and delay of a replica, needs the right REPLICATION CLIENT
        table_sizes: rows (estimated) and bytes of every table the user can see
        query_statistics: that many kinds of queries, those that took the most time in total
        user_statistics, index_statistics: connections of each user, reads and writes of each index
        The last three need the right SELECT on performance_schema, which MariaDB turns off by default"""
        queries = [{"name": "mysql", "query": "SHOW GLOBAL STATUS"},
                   {"name": "mysql", "query": "SHOW GLOBAL VARIABLES WHERE Variable_name = 'max_connections'"}]
        if replication:
            queries.append({"name": "mysql_replication", "query": "SHOW REPLICA STATUS"})
        if table_sizes:
            queries.append({"name": "mysql_table", "query": """
                SELECT table_schema AS `schema`, table_name AS `table`, table_rows AS `rows`,
                       data_length AS data_bytes, index_length AS index_bytes, data_free AS free_bytes
                FROM information_schema.tables WHERE table_type = 'BASE TABLE'
                AND table_schema NOT IN ('mysql', 'information_schema', 'performance_schema', 'sys')"""})
        # The counters count since the start of the server. Times there are in picoseconds
        if query_statistics:
            queries.append({"name": "mysql_query", "query": f"""
                SELECT schema_name AS `schema`, digest, LEFT(digest_text, 200) AS query, count_star AS calls,
                       sum_timer_wait / 1e12 AS seconds, max_timer_wait / 1e12 AS max_seconds, sum_errors AS errors,
                       sum_rows_sent AS rows_sent, sum_rows_examined AS rows_examined,
                       sum_no_index_used AS without_index
                FROM performance_schema.events_statements_summary_by_digest WHERE digest IS NOT NULL
                ORDER BY sum_timer_wait DESC LIMIT {int(query_statistics)}"""})
        if user_statistics:
            queries.append({"name": "mysql_user", "query": """
                SELECT user, current_connections, total_connections FROM performance_schema.users
                WHERE user IS NOT NULL"""})
        if index_statistics:
            queries.append({"name": "mysql_index", "query": """
                SELECT object_schema AS `schema`, object_name AS `table`, coalesce(index_name, 'none') AS `index`,
                       count_read AS `reads`, count_write AS writes, sum_timer_wait / 1e12 AS seconds
                FROM performance_schema.table_io_waits_summary_by_index_usage WHERE count_star > 0
                AND object_schema NOT IN ('mysql', 'information_schema', 'performance_schema', 'sys')"""})
        super().__init__(connection_string, "mysql", queries, pool_size=1, tls_ca_cert=tls_ca_cert, tls_cert=tls_cert,
                         tls_key=tls_key, tls_insecure=tls_insecure)

    def _execute_query(self, query_config) -> List[Metric]:
        name, query = query_config["name"], query_config["query"]
        if name not in ("mysql", "mysql_replication"):
            metrics = super()._execute_query(query_config)
            for m in metrics:
                m.tags.pop("metric_name", None)
            return metrics
        conn = self._pool.get_connection()
        try:
            cursor = conn.cursor()
            if name == "mysql_replication":
                try:
                    cursor.execute(query)
                except Exception as e:
                    if getattr(e, "errno", None) != 1064:  # syntax error: before MySQL 8.0.22, MariaDB 10.5
                        raise
                    cursor.execute("SHOW SLAVE STATUS")
                columns = [c[0] for c in cursor.description or []]
                metrics = [self._replica(dict(zip(columns, row))) for row in cursor.fetchall()]
                cursor.close()
                return metrics
            # The rows are name and value: collect the numbers as fields
            cursor.execute(query)
            fields = {}
            for name, value in cursor.fetchall():
                try:
                    number = float(value)
                except ValueError:
                    continue
                if number == number and abs(number) != float("inf"):
                    fields[name.lower()] = int(number) if number.is_integer() else number
            cursor.close()
            return [Metric("mysql", {}, fields)]
        finally:
            conn.close()  # back to the pool

    @staticmethod
    def _replica(row: dict) -> Metric:
        def get(new, old):
            return row.get(new, row.get(old))
        fields = {"io_running": int(get("Replica_IO_Running", "Slave_IO_Running") == "Yes"),
                  "sql_running": int(get("Replica_SQL_Running", "Slave_SQL_Running") == "Yes")}
        delay = get("Seconds_Behind_Source", "Seconds_Behind_Master")
        if delay is not None:  # unknown while replication is stopped
            fields["seconds_behind"] = int(delay)
        tags = {"source": get("Source_Host", "Master_Host"), "channel": get("Channel_Name", "Connection_name")}
        return Metric("mysql_replication", {k: v for k, v in tags.items() if v}, fields)

    def gather(self) -> List[Metric]:
        try:
            return self._merged(super().gather())
        except ReadError as e:
            e.metrics = self._merged(e.metrics)
            raise

    @staticmethod
    def _merged(metrics: List[Metric]) -> List[Metric]:
        """Status and variables as one metric"""
        status = [m for m in metrics if m.name == "mysql"]
        for other in status[1:]:
            status[0].fields.update(other.fields)
        return status[:1] + [m for m in metrics if m.name != "mysql"]
