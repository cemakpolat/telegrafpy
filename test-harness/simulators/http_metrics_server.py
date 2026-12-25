#!/usr/bin/env python3
"""
HTTP metrics simulator — a tiny JSON API that TelegrafPy's `http_api` input polls.

Returns a JSON array of per-service metric objects (each becomes one Metric).
Values drift on a random walk. Fault injection is controllable two ways:
  - automatically after ANOMALY_AFTER seconds, or
  - manually at runtime: POST /anomaly/on  and  POST /anomaly/off

Stdlib only — no external dependencies.

Endpoints:
  GET  /metrics      → JSON array of service metrics  (point TelegrafPy here)
  GET  /health       → {"status": "ok"}
  POST /anomaly/on   → start injecting faults
  POST /anomaly/off  → stop injecting faults

Configuration via environment variables:
  HTTP_PORT        listen port              (default: 8090)
  ANOMALY_AFTER    secs before auto-fault; 0 disables (default: 0, manual only)
"""

import json
import os
import random
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("HTTP_PORT", "8090"))
ANOMALY_AFTER = float(os.environ.get("ANOMALY_AFTER", "0"))

_SERVICES = ["api-gateway", "auth-service", "payment-service", "search-service"]
_state = {
    s: {
        "latency_ms": random.uniform(20, 80),
        "requests_per_sec": random.uniform(100, 500),
        "error_rate": random.uniform(0.0, 0.01),
        "cpu_percent": random.uniform(10, 40),
    }
    for s in _SERVICES
}
_start = time.time()
_anomaly_manual = False


def _advance() -> None:
    for s, m in _state.items():
        m["latency_ms"] = max(1.0, m["latency_ms"] + random.uniform(-5, 5))
        m["requests_per_sec"] = max(0.0, m["requests_per_sec"] + random.uniform(-20, 20))
        m["error_rate"] = min(1.0, max(0.0, m["error_rate"] + random.uniform(-0.002, 0.002)))
        m["cpu_percent"] = min(100.0, max(0.0, m["cpu_percent"] + random.uniform(-3, 3)))


def _anomaly_active() -> bool:
    if _anomaly_manual:
        return True
    return bool(ANOMALY_AFTER) and (time.time() - _start) >= ANOMALY_AFTER


def _snapshot() -> list:
    _advance()
    faulty = _anomaly_active()
    out = []
    for i, (svc, m) in enumerate(_state.items()):
        rec = {"service": svc, **{k: round(v, 4) for k, v in m.items()}}
        # payment-service degrades during an anomaly: latency + error spike
        if faulty and svc == "payment-service":
            rec["latency_ms"] = round(m["latency_ms"] + random.uniform(400, 900), 2)
            rec["error_rate"] = round(min(1.0, m["error_rate"] + random.uniform(0.15, 0.35)), 4)
        out.append(rec)
    return out


class Handler(BaseHTTPRequestHandler):
    def _json(self, code: int, body) -> None:
        payload = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path.startswith("/metrics"):
            self._json(200, _snapshot())
        elif self.path.startswith("/health"):
            self._json(200, {"status": "ok", "anomaly": _anomaly_active()})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        global _anomaly_manual
        if self.path == "/anomaly/on":
            _anomaly_manual = True
            self._json(200, {"anomaly": True})
        elif self.path == "/anomaly/off":
            _anomaly_manual = False
            self._json(200, {"anomaly": False})
        else:
            self._json(404, {"error": "not found"})

    def log_message(self, fmt, *args):  # quieter logs
        return


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"[http-sim] serving metrics on :{PORT}/metrics "
          f"(auto-anomaly after {ANOMALY_AFTER}s; POST /anomaly/on to trigger manually)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
