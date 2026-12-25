"""Controlling the agent over HTTP, metrics that survive kill -9, and the tls_* settings of the
plugins that got them last. Agents run as real processes."""
import asyncio
import json
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from base import Metric, OutputPlugin, ReadError
from core.output_manager import AsyncOutputManager
from extensions.web.server import WebAPIServer
from tests.test_filters_health_logins import cert  # noqa: F401 (a fixture)

ROOT = Path(__file__).resolve().parent.parent
ADMIN = "admin-key-0123456789"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def run_agent(tmp_path):
    started = []

    def run(config):
        (tmp_path / "t.toml").write_text(config)
        started.append(subprocess.Popen([sys.executable, str(ROOT / "agent.py"), "-c", "t.toml"], cwd=tmp_path,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)))
        return started[-1]
    yield run
    for process in started:
        process.kill()
        process.wait()


def stop_cleanly(process):
    """terminate() would be a kill on Windows"""
    process.send_signal(getattr(signal, "CTRL_BREAK_EVENT", signal.SIGTERM))
    process.wait(30)


def wait_for(condition, seconds=60):  # a busy computer needs long to start an agent
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if result := condition():
                return result
        except (OSError, ValueError):
            pass
        time.sleep(0.1)
    raise AssertionError("timed out")


# ------------------------------------------------------------------ control over HTTP

def test_control_over_http(run_agent, tmp_path):
    port = free_port()
    config = f"""
[global]
interval = 1
[buffer]
flush_interval = 0.2
[extensions]
web_enabled = true
[extensions.web]
port = {port}
host = "127.0.0.1"
api_key = "reader"
admin_key = "{ADMIN}"
allow_config_changes = true
[inputs.ram]
[outputs.file]
path = "out.jsonl"
"""

    def call(method, path, key=ADMIN, body=None):
        request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, headers={"X-API-Key": key},
                                         data=body and body.encode())
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    run_agent(config)
    wait_for(lambda: call("GET", "/status")[0] == 200)
    assert call("GET", "/status", "reader")[0] == 200
    for key in ("reader", "wrong", ""):
        assert call("POST", "/api/plugins/input_ram/pause", key)[0] == 403
        assert call("PUT", "/api/config", key, config)[0] == 403
    assert call("POST", "/api/plugins/nothing/pause")[0] == 404
    assert call("POST", "/api/plugins/input_ram/delete")[0] == 404

    out = tmp_path / "out.jsonl"
    wait_for(lambda: out.stat().st_size)
    assert call("POST", "/api/plugins/input_ram/pause")[0] == 200
    time.sleep(1.5)
    size = out.stat().st_size
    time.sleep(1.5)
    assert out.stat().st_size == size
    assert call("POST", "/api/plugins/input_ram/resume")[0] == 200
    wait_for(lambda: out.stat().st_size > size)
    assert call("POST", "/api/plugins/input_ram/restart")[0] == 200

    file = tmp_path / "t.toml"
    for bad in ("no toml [", "[inputs.ram]", config + "[inputs.nothing]\n", config.replace("interval = 1", 'interval = "x"')):
        status, answer = call("PUT", "/api/config", body=bad)
        assert status == 422 and answer["detail"]["errors"], bad
        assert file.read_text() == config
    new = config.replace("[inputs.ram]", "[inputs.cpu]")
    assert call("PUT", "/api/config", body=new) == (200, {"applied": True, "failing_plugins": []})
    assert file.read_text() == new and (tmp_path / "t.toml.bak").read_text() == config
    wait_for(lambda: '"cpu' in out.read_text())
    names = json.dumps(call("GET", "/plugins")[1])
    assert "input_cpu" in names and "input_ram" not in names


def test_control_is_off_unless_configured():
    control, config = "/api/plugins/{name}/{action}", "/api/config"
    assert not {control, config} & set(WebAPIServer(api_key="x").app.openapi()["paths"])
    assert config not in WebAPIServer(admin_key=ADMIN).app.openapi()["paths"]
    for wrong in ({"admin_key": "short"}, {"admin_key": ADMIN, "api_key": ADMIN}, {"admin_key": ""},
                  {"admin_key": "${secret:env:MISSING}"}, {"allow_config_changes": True}):
        with pytest.raises(ValueError):
            WebAPIServer(**wrong)


# ------------------------------------------------------------------ crash_safe

def test_metrics_survive_kill_9(run_agent, tmp_path):
    """The server never answers, so nothing is known to be delivered. SAVE_INTERVAL is 10 s,
    hence without crash_safe there would be no complete file yet."""
    got, answer = [], threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            answer.wait(60)
            got.append(body)
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    config = f"""
[global]
interval = 1
[buffer]
flush_interval = 0.1
[output_manager]
undelivered_path = "waiting"
crash_safe = true
[inputs.ram]
[outputs.http]
url = "http://127.0.0.1:{server.server_port}/"
"""
    try:
        agent = run_agent(config)
        file = tmp_path / "waiting" / "output_http.jsonl"
        wait_for(lambda: len(file.read_text().splitlines()) >= 3)
        agent.kill()
        agent.wait()
        times = [json.loads(line)[3] for line in file.read_text().splitlines()]
        got.clear()
        answer.set()
        run_agent(config)
        wait_for(lambda: all(str(t).encode() in b"".join(got) for t in times))
        wait_for(lambda: not file.exists())  # delivered: nothing is sent again after the next start
    finally:
        server.shutdown()
        server.server_close()


class Collector(OutputPlugin):
    """Collects for a larger upload, like S3"""

    def __init__(self):
        self.metric_buffer, self.uploaded = [], []

    def write(self, metrics):
        self.metric_buffer += metrics
        if len(self.metric_buffer) >= 4:
            self.flush()

    def flush(self):
        self.uploaded += [m.fields["n"] for m in self.metric_buffer]
        self.metric_buffer = []


def series(*numbers):
    return [Metric("m", {}, {"n": n}, 1700000000.123456) for n in numbers]


def test_crash_safe_covers_what_an_output_collects(tmp_path, caplog, monkeypatch):
    def manager(output):
        return AsyncOutputManager([output], undelivered_path=str(tmp_path), crash_safe=True)

    async def scenario():
        first = Collector()
        crashed = manager(first)
        await crashed.write_metrics(series(1, 2))
        file, = tmp_path.iterdir()
        assert len(file.read_text().splitlines()) == 2
        with open(file, "a") as f:
            f.write('["m", {}, {"n"')  # the crash cut off the last line
        second = Collector()
        restarted = manager(second)
        await restarted.write_metrics(series(3, 4))
        assert second.uploaded == [1, 2, 3, 4] and not file.exists()

        # What was delivered does not pile up in the file
        monkeypatch.setattr(AsyncOutputManager, "MAX_MERGED_METRICS", 10)
        await restarted.write_metrics(series(5))
        restarted._journal(restarted._slots[0], series(*range(20)))
        await restarted.write_metrics(series(6))
        assert [json.loads(line)[1:] for line in file.read_text().splitlines()] == [
            [{}, {"n": n}, 1700000000.123456] for n in (5, 6)]
        await restarted.close()
        await crashed.close()
    asyncio.run(scenario())
    assert "incomplete" in caplog.text


# ------------------------------------------------------------------ TLS

@pytest.fixture
def https(cert):  # noqa: F811
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            ping = self.path == "/ping"  # InfluxDB
            body = b"" if ping else b"up 1\n"
            self.send_response(204 if ping else 200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("X-Elastic-Product", "Elasticsearch")
            self.send_header("X-Influxdb-Version", "1.8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(b"" if self.command == "HEAD" else body)
        do_POST = do_HEAD = do_GET

        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(*cert)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port
    server.shutdown()
    server.server_close()


def test_tls_of_http_plugins(https, cert, caplog):  # noqa: F811
    from plugins.inputs.prometheus_input import PrometheusInputPlugin
    from plugins.outputs.elasticsearch_output import ElasticsearchOutputPlugin
    from plugins.outputs.influxdb_output import InfluxdbOutputPlugin
    from plugins.outputs.observability_output import ObservabilityOutput
    url = f"https://localhost:{https}"
    trusted = [{"tls_ca_cert": cert[0]}, {"tls_insecure": True}]
    for tls in trusted:
        assert PrometheusInputPlugin(url, **tls).gather()
        assert ElasticsearchOutputPlugin([url], max_retries=0, **tls).connected
        InfluxdbOutputPlugin("localhost", https, "d", tls=True, **tls).client.ping()
        assert ObservabilityOutput("splunk", "k", url, **tls).connected
    with pytest.raises(Exception, match="(?i)certificate"):
        PrometheusInputPlugin(url).gather()
    assert not ElasticsearchOutputPlugin([url], max_retries=0).connected
    with pytest.raises(Exception, match="(?i)certificate"):
        InfluxdbOutputPlugin("localhost", https, "d", tls=True).client.ping()
    assert not ObservabilityOutput("splunk", "k", url, tls_insecure=False).connected
    assert "not checked" not in caplog.text
    assert ObservabilityOutput("splunk", "k", url).connected and "not checked" in caplog.text


def test_tls_of_graphite_and_websocket(cert):  # noqa: F811
    import websockets
    from plugins.inputs.websocket_input import WebSocketInputPlugin
    from plugins.outputs.graphite_output import GraphiteOutputPlugin
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(*cert)
    received, ports, loop = [], [], asyncio.new_event_loop()

    async def graphite(reader, writer):
        received.append(await reader.readline())

    async def push(connection):
        await connection.send('{"name": "m", "fields": {"n": 1}}')
        await asyncio.sleep(5)

    async def start():
        first = await asyncio.start_server(graphite, "127.0.0.1", 0, ssl=context)
        second = await websockets.serve(push, "127.0.0.1", 0, ssl=context)
        ports.extend(next(iter(s.sockets)).getsockname()[1] for s in (first, second))
        return first, second

    async def stop():  # a task left behind is reported in the middle of a later test
        for server in servers:
            server.close()
        tasks = asyncio.all_tasks() - {asyncio.current_task()}
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    servers = loop.run_until_complete(start())
    threading.Thread(target=loop.run_forever, daemon=True).start()
    try:
        out = GraphiteOutputPlugin("localhost", ports[0], tls_ca_cert=cert[0])
        out.write(series(7))
        wait_for(lambda: received)
        assert received[0].startswith(b"m.n 7 ")
        out.close()
        assert GraphiteOutputPlugin("localhost", ports[0], tls=True).sock is None

        good = WebSocketInputPlugin(f"wss://localhost:{ports[1]}", tls_ca_cert=cert[0])
        assert wait_for(good.gather)
        bad = WebSocketInputPlugin(f"wss://localhost:{ports[1]}")
        wait_for(lambda: "certificate" in bad.error.lower())
        with pytest.raises(ReadError):
            bad.gather()
        good.close()
        bad.close()
        with pytest.raises(ValueError):
            WebSocketInputPlugin("ws://localhost", tls_ca_cert=cert[0])
    finally:
        asyncio.run_coroutine_threadsafe(stop(), loop).result(10)
        loop.call_soon_threadsafe(loop.stop)


def test_servers_with_https(cert):  # noqa: F811
    from plugins.inputs.apm_input import APMInput
    from plugins.outputs.prometheus_output import PrometheusOutputPlugin
    trusting = ssl.create_default_context(cafile=cert[0])
    port, apm_port = free_port(), free_port()
    out = PrometheusOutputPlugin(port, "127.0.0.1", tls_cert=cert[0], tls_key=cert[1])
    apm = APMInput("127.0.0.1", apm_port, tls_cert=cert[0], tls_key=cert[1])
    try:
        out.write(series(5))
        with urllib.request.urlopen(f"https://localhost:{port}/metrics", context=trusting, timeout=5) as response:
            assert b"m_n 5.0" in response.read()
        assert apm.start_server()
        silent = socket.create_connection(("127.0.0.1", apm_port))  # must not block the others
        request = urllib.request.Request(f"https://localhost:{apm_port}/metrics", method="POST",
                                         data=b'{"name": "m", "value": 3}', headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, context=trusting, timeout=5) as response:
            assert response.status < 300
        silent.close()
        assert [m.fields["value"] for m in apm.gather()] == [3]
    finally:
        apm.stop_server()
        out.close()


def test_tls_of_databases():
    from plugins.inputs.database_input import DatabaseInput
    options = DatabaseInput._tls_options
    assert options("mysql", None, None, None, False) == options("postgresql", None, None, None, False) == {}
    assert options("postgresql", "ca", None, None, False) == {"sslmode": "verify-full", "sslrootcert": "ca"}
    assert options("mysql", "ca", None, None, False)["ssl_verify_identity"] is True
    with pytest.raises(ValueError):
        options("mysql", None, "cert", "key", False)
