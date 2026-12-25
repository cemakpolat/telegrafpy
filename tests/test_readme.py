"""The README's example plugins work when copied, and its links lead somewhere."""
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from base import Metric

ROOT = Path(__file__).parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_example_plugins_work():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"12345")

        def do_POST(self):
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/"
        examples = {}
        for code in re.findall(r"```python\n(# plugins/.*?)```", README, re.S):
            exec(code, examples)
        metrics = examples["MyServerInput"](url).gather()
        assert [m.fields for m in metrics] == [{"bytes": 5}]
        examples["MyServerOutput"](url).write([Metric("cpu", {}, {"v": 1}, 7)])
        assert received == [b'[{"name": "cpu", "tags": {}, "fields": {"v": 1}, "time": 7}]']
    finally:
        server.shutdown()
        server.server_close()


def test_links_exist():
    links = {link.split("#")[0] for link in re.findall(r"\]\(([^)]+)\)", README) if not link.startswith(("http", "#"))}
    assert links and not [link for link in links if not (ROOT / link).exists()]
