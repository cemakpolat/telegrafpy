# plugins/outputs/questdb_output.py
import math
from typing import List, Optional
import requests
from influxdb.line_protocol import make_lines
from base import Metric, OutputPlugin, write_in_batches
from plugins.http_tools import http_auth, requests_tls, send_without_refused


class QuestDBOutput(OutputPlugin):
    """Writes to QuestDB over HTTP, one table per metric name. QuestDB creates the tables."""

    def __init__(self, url: str = "http://localhost:9000", username: Optional[str] = None,
                 password: Optional[str] = None, bearer_token: Optional[str] = None, batch_size: int = 1000,
                 timeout: float = 10, retries: int = 3, tls_ca_cert: Optional[str] = None,
                 tls_cert: Optional[str] = None, tls_key: Optional[str] = None, tls_insecure: bool = False):
        self.url, self.batch_size, self.timeout, self.retries = url.rstrip("/"), batch_size, timeout, retries
        self.auth = None if bearer_token else http_auth(username, password)
        self.headers = {"Authorization": f"Bearer {bearer_token}"} if bearer_token else {}
        self.options = requests_tls(tls_ca_cert, tls_cert, tls_key, tls_insecure)

    def write(self, metrics: List[Metric]):
        write_in_batches(metrics, self.batch_size, self._send, self.retries, wait=0.5)

    def _send(self, metrics: List[Metric]) -> int:
        points = []
        for m in metrics:
            fields = {k: v if isinstance(v, (bool, int, float, str)) else str(v) for k, v in m.fields.items()
                      if v is not None and not (isinstance(v, float) and not math.isfinite(v))}
            if fields:
                points.append({"measurement": m.name, "tags": m.tags, "fields": fields, "time": round(m.timestamp * 1_000_000)})
        if not points:
            return 0
        return send_without_refused(points, self._post, "QuestDB")

    def _post(self, points: List[dict]):
        return requests.post(f"{self.url}/write", params={"precision": "u"}, auth=self.auth, headers=self.headers,
                             data=make_lines({"points": points}, "u").encode(), timeout=self.timeout, **self.options)
