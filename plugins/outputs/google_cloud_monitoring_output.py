# plugins/outputs/google_cloud_monitoring_output.py
import math
import re
from datetime import datetime, timezone
from typing import Dict, List, Optional
import requests
from base import Metric, OutputPlugin, WriteError, write_in_batches
from plugins.http_tools import delivered


class GoogleCloudMonitoringOutput(OutputPlugin):
    """Sends numbers as custom metrics to Google Cloud Monitoring (formerly Stackdriver).
    Google takes one point per series and request, and one every 5 seconds: points closer
    together than that are left out, the newest is always sent."""

    def __init__(self, project: str, metric_prefix: str = "custom.googleapis.com/telegrafpy", timeout: float = 10,
                 retries: int = 3, endpoint_url: str = "https://monitoring.googleapis.com", login: bool = True):
        """The credentials are found as in all Google tools, e.g. GOOGLE_APPLICATION_CREDENTIALS.
        login = false sends none, for a test server."""
        self.url = f"{endpoint_url.rstrip('/')}/v3/projects/{project}/timeSeries"
        self.project, self.prefix, self.timeout, self.retries = project, metric_prefix.rstrip("/"), timeout, retries
        if login:
            try:
                import google.auth
                from google.auth.transport.requests import AuthorizedSession
            except ImportError as e:
                raise ImportError("googlecloudmonitoring needs google-auth: pip install google-auth") from e
            credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/monitoring.write"])
            self.session = AuthorizedSession(credentials)
        else:
            self.session = requests.Session()

    def write(self, metrics: List[Metric]):
        points: Dict[tuple, List[tuple]] = {}  # of each series, newest first
        for m in sorted(metrics, key=lambda m: m.timestamp, reverse=True):
            for s in self._series(m):
                kept = points.setdefault((s["metric"]["type"], *sorted(s["metric"]["labels"].items())), [])
                if not kept or kept[-1][0] - m.timestamp >= 5:
                    kept.append((m.timestamp, s))
        try:
            while points:  # one request takes one point of each series, and the oldest must go first
                longest = max(map(len, points.values()))
                batch = [kept.pop()[1] for kept in points.values() if len(kept) == longest]
                write_in_batches(batch, 200, self._send, self.retries)  # 200 is Google's limit
                points = {key: kept for key, kept in points.items() if kept}
        except WriteError as e:
            raise WriteError(str(e)) from e.__cause__  # e.undelivered holds series, not metrics

    def _series(self, m: Metric) -> List[dict]:
        def clean(text):
            return re.sub(r"[^A-Za-z0-9_]", "_", text)
        moment = datetime.fromtimestamp(m.timestamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        labels = {re.sub(r"^(?=[^A-Za-z])", "l", clean(k)): str(v)[:1024] for k, v in m.tags.items()}
        return [{"metric": {"type": f"{self.prefix}/{clean(m.name)}/{clean(field)}", "labels": labels},
                 "resource": {"type": "global", "labels": {"project_id": self.project}},
                 "metricKind": "GAUGE", "valueType": "DOUBLE",
                 "points": [{"interval": {"endTime": moment}, "value": {"doubleValue": float(value)}}]}
                for field, value in m.fields.items() if isinstance(value, (int, float)) and math.isfinite(value)]

    def _send(self, series: List[dict]) -> int:
        response = self.session.post(self.url, json={"timeSeries": series}, timeout=self.timeout)
        return delivered(response, "Google Cloud Monitoring", len(series))

    def close(self):
        self.session.close()
