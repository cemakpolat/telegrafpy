# plugins/outputs/cratedb_output.py
import json
import logging
import math
from typing import Any, List, Optional
import requests
from base import Metric, OutputPlugin, WriteError, write_in_batches
from plugins.http_tools import http_auth, requests_tls, send_without_refused


class CrateDBOutput(OutputPlugin):
    """Writes to CrateDB over HTTP: one table for all metrics, tags and fields as objects"""

    def __init__(self, url: str = "http://localhost:4200", table: str = "metrics", username: Optional[str] = "crate",
                 password: Optional[str] = None, table_create: bool = True, batch_size: int = 1000,
                 timeout: float = 10, retries: int = 3, tls_ca_cert: Optional[str] = None,
                 tls_cert: Optional[str] = None, tls_key: Optional[str] = None, tls_insecure: bool = False):
        """table: may contain a schema, e.g. "doc.metrics" """
        self.url, self.batch_size, self.timeout, self.retries = url.rstrip("/"), batch_size, timeout, retries
        self.table = ".".join('"' + part.replace('"', '""') + '"' for part in table.split("."))
        self.auth = http_auth(username, password)
        self.options = requests_tls(tls_ca_cert, tls_cert, tls_key, tls_insecure)
        self.create = table_create

    def _sql(self, statement: str, rows: Optional[List[List[Any]]] = None):
        body = {"stmt": statement, **({"bulk_args": rows} if rows else {})}
        return requests.post(f"{self.url}/_sql", data=json.dumps(body, default=str), auth=self.auth,
                             headers={"Content-Type": "application/json"}, timeout=self.timeout, **self.options)

    def write(self, metrics: List[Metric]):
        if self.create:
            response = self._sql(f'CREATE TABLE IF NOT EXISTS {self.table} ("timestamp" TIMESTAMP WITH TIME ZONE, '
                                 f'"name" TEXT, "tags" OBJECT(DYNAMIC), "fields" OBJECT(DYNAMIC), "day" TIMESTAMP '
                                 f'WITH TIME ZONE GENERATED ALWAYS AS date_trunc(\'day\', "timestamp")) '
                                 f'PARTITIONED BY ("day")')
            if response.status_code >= 300:  # also a 400: that is about the settings, not about the data
                raise WriteError(f"CrateDB could not create {self.table}: {response.text[:300]}")
            self.create = False
        write_in_batches(metrics, self.batch_size, self._send, self.retries, wait=0.5)

    def _send(self, metrics: List[Metric]) -> int:
        return send_without_refused(metrics, self._insert, "CrateDB")

    def _insert(self, metrics: List[Metric]):
        rows = [[round(m.timestamp * 1000), m.name, m.tags,
                 {k: v for k, v in m.fields.items() if not (isinstance(v, float) and not math.isfinite(v))}]
                for m in metrics]
        response = self._sql(f'INSERT INTO {self.table} ("timestamp", "name", "tags", "fields") VALUES (?, ?, ?, ?)',
                             rows)
        # Some errors concern the whole request, others single rows: those have the row count -2
        refused = [r for r in response.json()["results"] if r["rowcount"] < 0] if response.status_code < 300 else []
        if refused:
            logging.error(f"CrateDB refused {len(refused)} of {len(rows)} metrics, skipped: "
                          f"{(refused[0].get('error') or {}).get('message', 'no reason given')}")
        return response
