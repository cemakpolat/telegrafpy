"""On-call alerts: what is sent, and what the log says about it"""
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from extensions.agentic.communication import oncall
from extensions.agentic.config import AgenticConfig

REQUEST = SimpleNamespace(payload={"tool": "restart_plugin", "risk": "HIGH", "incident_id": "i1",
                                   "agent": "RemediationAgent", "args": {"plugin": "cpu"}})


@pytest.mark.parametrize("status, sent", [(202, True), (204, True), (500, False)])
def test_alert_is_logged_as_sent_only_if_accepted(status, sent, monkeypatch, caplog):
    got = {}

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            got[self.path] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(status)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Receiver)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setattr(oncall, "_PAGERDUTY_EVENTS_V2", url + "/pagerduty")
        config = AgenticConfig(oncall_pagerduty_routing_key="key",
                               oncall_webhook_url=url + "/IncomingWebhook/S3CRET")
        with caplog.at_level(logging.INFO):
            oncall.OnCallNotifier(config).on_gate_request(REQUEST)
    finally:
        server.shutdown()
        server.server_close()

    assert got["/pagerduty"]["routing_key"] == "key"
    assert got["/pagerduty"]["payload"]["custom_details"]["tool"] == "restart_plugin"
    assert "restart_plugin" in got["/IncomingWebhook/S3CRET"]["text"]
    assert ("PagerDuty alert triggered" in caplog.text) == ("webhook fired" in caplog.text) == sent
    assert "S3CRET" not in caplog.text
