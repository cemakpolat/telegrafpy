# plugins/inputs/database_server_input.py
"""Statistics that PostgreSQL and MySQL keep about themselves. Own queries: [inputs.database]"""
from typing import List
from base import Metric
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

    def __init__(self, connection_string: str, query_timeout: int = 10):
        super().__init__(connection_string, "postgresql", POSTGRESQL, pool_size=1, query_timeout=query_timeout)


class MysqlInput(DatabaseInput):
    """All numbers of SHOW GLOBAL STATUS as one metric, and the limit for connections"""

    def __init__(self, connection_string: str):
        """connection_string: user:password@host:port"""
        queries = [{"name": "mysql", "query": "SHOW GLOBAL STATUS"},
                   {"name": "mysql", "query": "SHOW GLOBAL VARIABLES WHERE Variable_name = 'max_connections'"}]
        super().__init__(connection_string, "mysql", queries, pool_size=1)

    def _execute_query(self, query_config) -> List[Metric]:
        """The rows are name and value: collect the numbers as fields"""
        conn = self._pool.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(query_config["query"])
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

    def gather(self) -> List[Metric]:
        status, *others = super().gather()
        for other in others:
            status.fields.update(other.fields)
        return [status]
