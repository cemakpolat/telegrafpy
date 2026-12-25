# plugins/outputs/azure_monitor_output.py
import json
import logging
import math
import time
from datetime import datetime, timezone
from typing import List, Optional
import requests
from base import Metric, OutputPlugin, write_in_batches
from plugins.http_tools import AzureManagedIdentity, OAuth2, delivered

MAX_AGE = 29 * 60  # Azure refuses anything older than 30 minutes


class AzureMonitorOutput(OutputPlugin):
    """Sends numbers as custom metrics of an Azure resource. A metric cpu with the field
    usage appears as usage in the namespace telegrafpy/cpu."""

    def __init__(self, region: str, resource_id: str, tenant_id: Optional[str] = None,
                 client_id: Optional[str] = None, client_secret: Optional[str] = None, namespace_prefix: str = "telegrafpy/",
                 batch_size: int = 200, timeout: float = 10, retries: int = 3, endpoint_url: Optional[str] = None,
                 token_url: Optional[str] = None):
        """resource_id: "/subscriptions/...". The app registration (tenant_id, client_id,
        client_secret) needs the role Monitoring Metrics Publisher on that resource. Without
        tenant_id and client_secret the managed identity of the machine is used, and client_id
        chooses one if it has several."""
        if bool(tenant_id) != bool(client_secret) or (tenant_id and not client_id):
            raise ValueError("azuremonitor: give tenant_id, client_id and client_secret, or neither tenant_id nor "
                             "client_secret for a managed identity")
        self.url = f"{(endpoint_url or f'https://{region}.monitoring.azure.com').rstrip('/')}/" \
                   f"{resource_id.strip('/')}/metrics"
        if tenant_id:
            self.auth = OAuth2(token_url or f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token",
                               client_id, client_secret, ["https://monitoring.azure.com/.default"], timeout)
        else:
            self.auth = AzureManagedIdentity("https://monitoring.azure.com/", client_id, timeout,
                                             **({"token_url": token_url} if token_url else {}))
        self.prefix, self.batch_size, self.timeout, self.retries = namespace_prefix, batch_size, timeout, retries

    def write(self, metrics: List[Metric]):
        write_in_batches(metrics, self.batch_size, self._send, self.retries)

    def _send(self, metrics: List[Metric]) -> int:
        lines, oldest, too_old = [], time.time() - MAX_AGE, 0
        for m in metrics:
            if m.timestamp < oldest:
                too_old += 1
                continue
            tags = [(k, str(v)) for k, v in sorted(m.tags.items()) if str(v)][:10]  # Azure allows 10
            for field, value in m.fields.items():
                if not isinstance(value, (int, float)) or not math.isfinite(value):
                    continue
                value = float(value)
                series = {"min": value, "max": value, "sum": value, "count": 1}
                base = {"metric": field, "namespace": self.prefix + m.name, "series": [series]}
                if tags:
                    base["dimNames"] = [k for k, _ in tags]
                    series["dimValues"] = [v for _, v in tags]
                moment = datetime.fromtimestamp(m.timestamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                lines.append(json.dumps({"time": moment, "data": {"baseData": base}}))
        if too_old:
            logging.error(f"Azure Monitor takes no metrics older than 30 minutes: {too_old} skipped")
        if not lines:
            return 0
        response = requests.post(self.url, data="\n".join(lines).encode(), auth=self.auth, timeout=self.timeout,
                                 headers={"Content-Type": "application/x-ndjson"})
        return delivered(response, "Azure Monitor", len(metrics))
