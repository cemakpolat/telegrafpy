"""crash_safe for metrics in the pipeline, encrypted SNMP, Syslog and CoAP, and the OAuth2 logins"""
import asyncio
import json
import pickle
import shutil
import socket
import ssl
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from urllib.parse import parse_qs

import pytest

from base import Metric, ReadError
from core.pipeline_journal import PipelineJournal
from tests.test_added_plugins import web  # noqa: F401 (a fixture)
from tests.test_control_crash_tls import free_port, run_agent, series, stop_cleanly, wait_for  # noqa: F401
from tests.test_filters_health_logins import cert  # noqa: F401


# ------------------------------------------------------------------ crash_safe

def test_open_windows_survive_kill_9(run_agent, tmp_path):  # noqa: F811
    """The sum over a window has to include every value from before and after the crash once"""
    port = free_port()
    config = f"""
[global]
interval = 1
[buffer]
flush_interval = 0.1
[output_manager]
undelivered_path = "waiting"
crash_safe = true
[inputs.apm]
listen_addr = "127.0.0.1"
listen_port = {port}
interval = 0.2
[aggregators.basicstats]
period = 60
stats = ["sum", "count"]
[outputs.file]
path = "out.jsonl"
"""

    def send(*numbers):
        import urllib.request
        for n in numbers:
            def post():
                request = urllib.request.Request(f"http://127.0.0.1:{port}/metrics", method="POST",
                                                 headers={"Content-Type": "application/json"},
                                                 data=json.dumps({"name": "m", "value": n}).encode())
                return urllib.request.urlopen(request, timeout=5).status
            wait_for(post)

    folder = tmp_path / "waiting" / "pipeline"

    def saved():
        """What an agent that starts now would restore. From a copy: load() may change the files"""
        with tempfile.TemporaryDirectory() as copy:
            state, metrics = PipelineJournal(shutil.copytree(folder, Path(copy) / "pipeline")).load()
        for _, attributes in state.values():
            for window in attributes.get("metrics_buffer", {}).values():
                metrics += window
        return {m.fields["value"] for m in metrics if m.name == "m"}

    def send_and_wait(*numbers):
        send(*numbers)
        wait_for(lambda: saved() >= set(numbers))
    agent = run_agent(config)
    send(1, 2, 4)
    time.sleep(2.5)  # some of it in a checkpoint, ...
    send_and_wait(8, 16)
    agent.kill()  # ... the rest only in the file with the incoming metrics
    agent.wait()
    assert not (tmp_path / "out.jsonl").exists() or not (tmp_path / "out.jsonl").read_text()

    second = run_agent(config)
    wait_for(lambda: socket.create_connection(("127.0.0.1", port), 1).close() or True)  # it has recovered
    send_and_wait(32)
    stop_cleanly(second)
    text = (tmp_path / "out.jsonl").read_text()
    assert '"value_sum": 63' in text and '"value_count": 6' in text, text
    assert not list(folder.iterdir())  # stopped cleanly: nothing to repeat


def test_journal_files(tmp_path, caplog):
    def line(m):
        return json.dumps([m.name, m.tags, m.fields, m.timestamp]) + "\n"

    def values(metrics):
        return [m.fields["n"] for m in metrics]
    windows = {"agg": ("print", {"metrics_buffer": {1: series(1)}, "reset_counts": defaultdict(int, a=1)})}
    journal = PipelineJournal(tmp_path)
    assert journal.load() == ({}, [])
    journal.checkpoint(windows, lambda: series(2))
    journal.add(series(3), line, lambda: 1)
    (tmp_path / "incoming-1.jsonl").open("a").write('["m", {}, {"n"')  # cut off by the crash
    journal._file.close()  # as the end of the process does

    state, metrics = PipelineJournal(tmp_path).load()
    assert values(metrics) == [2, 3] and state["agg"][1]["reset_counts"]["a"] == 1
    assert values(state["agg"][1]["metrics_buffer"][1]) == [1]

    after = PipelineJournal(tmp_path)
    after.load()
    after.checkpoint({}, lambda: [])
    assert values(PipelineJournal(tmp_path).load()[1]) == []  # nothing twice after the checkpoint

    # A file that wants to run code is not obeyed, and the metrics are still found
    class Evil:
        def __reduce__(self):
            return print, ("ran",)
    after.add(series(4), line, lambda: 1)
    after._file.close()
    (tmp_path / "checkpoint").write_bytes(pickle.dumps(Evil()))
    last = PipelineJournal(tmp_path)
    assert values(last.load()[1]) == [4] and "Cannot read" in caplog.text
    last.checkpoint({}, lambda: [])
    last.clear()
    assert [p.name.split("-")[0] for p in tmp_path.iterdir()] == ["checkpoint.unreadable"]


# ------------------------------------------------------------------ Syslog

RFC5424 = b'<165>1 2026-01-02T03:04:05.6Z web1 app 77 ID47 [x@1 a="b\\]" c="d"][y@1] \xef\xbb\xbfhello\nworld'


def test_syslog_over_tls(cert):  # noqa: F811
    from plugins.inputs.syslog_input import SyslogInputPlugin
    port = free_port()
    plugin = SyslogInputPlugin("127.0.0.1", port, protocol="tcp", tls_cert=cert[0], tls_key=cert[1],
                               tls_client_ca=cert[0])
    try:
        silent = socket.create_connection(("127.0.0.1", port))  # must not block the others
        context = ssl.create_default_context(cafile=cert[0])
        context.load_cert_chain(*cert)
        with context.wrap_socket(socket.create_connection(("127.0.0.1", port)), server_hostname="localhost") as s:
            s.sendall(b"%d %s<13>Oct 11 22:14:15 host su: failed\n<14>Oct 11 22:14:16 host x: y\n" %
                      (len(RFC5424), RFC5424))
            got = []
            wait_for(lambda: got.extend(plugin.gather()) or len(got) == 3)
        first = got[0]
        assert first.fields["message"] == "hello\nworld" and first.fields["structured_data"] == '[x@1 a="b\\]" c="d"][y@1]'
        assert {k: first.tags[k] for k in ("hostname", "app_name", "facility", "severity")} == {
            "hostname": "web1", "app_name": "app", "facility": "20", "severity": "5"}
        assert got[1].fields["message"] == "su: failed" and got[2].tags["severity"] == "6"

        stranger = ssl.create_default_context(cafile=cert[0])  # without a client certificate
        with pytest.raises(OSError):
            with stranger.wrap_socket(socket.create_connection(("127.0.0.1", port), 5),
                                      server_hostname="localhost") as s:
                s.sendall(b"<13>x\n")
                assert not s.recv(1), "still connected"
                raise ConnectionError("closed")
        assert plugin.gather() == []
        silent.close()
        wait_for(lambda: not plugin.server.connections)
    finally:
        plugin.close()
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), 2)
    for wrong in ({"protocol": "udp", "tls_cert": "x"}, {"protocol": "tls"}, {"protocol": "tcp", "tls_client_ca": "x"}):
        with pytest.raises(ValueError):
            SyslogInputPlugin("127.0.0.1", port, **wrong)


def test_syslog_over_tcp_refuses_nonsense():
    from plugins.inputs.syslog_input import SyslogInputPlugin
    port = free_port()
    plugin = SyslogInputPlugin("127.0.0.1", port, protocol="tcp")
    try:
        for bad in (b"99999999 x", b"70000 x", b"12x"):
            with socket.create_connection(("127.0.0.1", port), 5) as s:
                s.sendall(bad)
                try:
                    assert s.recv(1) == b""  # closed
                except ConnectionError:
                    pass
        assert plugin.gather() == []
    finally:
        plugin.close()


# ------------------------------------------------------------------ CoAP, SNMP

def test_coap_over_tls(cert):  # noqa: F811
    import aiocoap
    import aiocoap.resource
    from aiocoap.transports.tls import TLSServer  # noqa: F401
    from plugins.inputs.coap_input import CoAPInputPlugin

    class Sensor(aiocoap.resource.Resource):
        async def render_get(self, request):
            return aiocoap.Message(payload=b'{"t": 21}')

    async def scenario():
        port = free_port()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*cert)
        context.set_alpn_protocols(["coap"])
        site = aiocoap.resource.Site()
        site.add_resource(["s"], Sensor())
        # aiocoap adds 1 to the port for TLS
        server = await aiocoap.Context.create_server_context(site, bind=("127.0.0.1", port - 1), _ssl_context=context,
                                                             transports=["tlsserver"])
        uri = f"coaps+tcp://127.0.0.1:{port}/s"
        good = CoAPInputPlugin(uri, 0, 5, tls_ca_cert=cert[0])
        bad = CoAPInputPlugin(uri, 0, 5)
        try:
            metric, = await good.gather()
            assert metric.fields == {"t": 21}
            with pytest.raises(ReadError):
                await bad.gather()
        finally:
            for context in (good.context, bad.context):
                if context:
                    await context.shutdown()
            try:
                await server.shutdown()
            except AttributeError:
                pass  # a bug in aiocoap, after a client that broke off the handshake
    asyncio.run(scenario())
    for uri, settings in (("coap://h/s", {"tls_ca_cert": cert[0]}), ("coaps://h/s", {}),
                          ("coap://h/s", {"psk_identity": "a", "psk": "b"})):
        with pytest.raises(ValueError):
            CoAPInputPlugin(uri, **settings)


def test_snmp_settings():
    from plugins.inputs.snmp_input import SNMPInputPlugin
    oids = ["1.3.6.1.2.1.1.3.0"]
    assert SNMPInputPlugin("h", "public", oids).login and SNMPInputPlugin("h", oids=oids, sec_name="u").login
    for wrong in ({}, {"community": "c", "sec_name": "u"}, {"sec_name": "u", "priv_password": "x"},
                  {"sec_name": "u", "auth_password": "x", "auth_protocol": "ROT13"}):
        with pytest.raises(ValueError):
            SNMPInputPlugin("h", oids=oids, **wrong)


# ------------------------------------------------------------------ OAuth2

def test_oauth2_logins(web, tmp_path):  # noqa: F811
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    import base64
    from plugins.http_tools import OAuth2
    from plugins.inputs.http_api_input import Http_apiInputPlugin
    from plugins.inputs.prometheus_input import PrometheusInputPlugin
    from plugins.outputs.victoriametrics_output import VictoriaMetricsOutput
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    (tmp_path / "key.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    (tmp_path / "token").write_text("from-kubernetes\n")
    web.answers = {"/token": (200, {"access_token": "abc", "expires_in": 3600}), "/in": (200, {"v": 1}),
                   "/prom": (200, "up 1\n")}
    url = web.url + "/token"

    def login(**settings):
        web.seen.clear()
        assert OAuth2(url, "me", **settings).token() == "abc"
        return web.seen[0].headers, {k: v[0] for k, v in parse_qs(web.seen[0].body.decode()).items()}

    headers, form = login(client_secret="a b", basic=True, params={"audience": "x"})
    assert base64.b64decode(headers["Authorization"].split()[1]) == b"me:a%20b"
    assert form == {"grant_type": "client_credentials", "audience": "x"}
    _, form = login(assertion_file=str(tmp_path / "token"))
    assert form["client_assertion"] == "from-kubernetes" and form["client_id"] == "me"
    _, form = login(client_key=str(tmp_path / "key.pem"))
    content, signature = form["client_assertion"].rsplit(".", 1)

    def decode(text):
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    key.public_key().verify(decode(signature), content.encode(), padding.PKCS1v15(), hashes.SHA256())
    claims = json.loads(decode(content.split(".")[1]))
    assert claims["iss"] == claims["sub"] == "me" and claims["aud"] == url and claims["exp"] > time.time()

    table = {"token_url": url, "client_id": "i", "client_secret": "s"}
    web.seen.clear()
    assert Http_apiInputPlugin(web.url + "/in", oauth2=table).gather()
    assert PrometheusInputPlugin(web.url + "/prom", oauth2=table).gather()
    VictoriaMetricsOutput(web.url, oauth2=table).write([Metric("m", {}, {"n": 1})])
    others = [r for r in web.seen if r.path != "/token"]
    assert len(others) >= 4 and all(r.headers["Authorization"] == "Bearer abc" for r in others)
    for wrong in ({}, {"client_secret": "s", "client_key": "k"}, {"client_secret": "s", "typo": 1}):
        with pytest.raises(ValueError):
            OAuth2(url, "me", **wrong)


def test_azure_logins(web, tmp_path, monkeypatch):  # noqa: F811
    from plugins.http_tools import azure_auth
    web.answers = {"/msi": (200, {"access_token": "app", "expires_on": str(int(time.time()) + 3600)}),
                   "/t1/oauth2/v2.0/token": (200, {"access_token": "pod", "expires_in": 3600})}
    monkeypatch.setenv("IDENTITY_ENDPOINT", web.url + "/msi")
    monkeypatch.setenv("IDENTITY_HEADER", "proof")
    auth = azure_auth("https://monitoring.azure.com/")
    assert auth.token() == auth.token() == "app"
    request, = web.seen  # expires_on was understood: one login for both
    assert request.headers["X-IDENTITY-HEADER"] == "proof" and request.query["api-version"] == ["2019-08-01"]

    (tmp_path / "token").write_text("t0ken")
    for name, value in (("FEDERATED_TOKEN_FILE", tmp_path / "token"), ("TENANT_ID", "t1"), ("CLIENT_ID", "c1"),
                        ("AUTHORITY_HOST", web.url + "/")):
        monkeypatch.setenv(f"AZURE_{name}", str(value))
    assert azure_auth("https://monitoring.azure.com/").token() == "pod"
    form = parse_qs(web.seen[-1].body.decode())
    assert form["client_assertion"] == ["t0ken"] and form["client_id"] == ["c1"]
    assert form["scope"] == ["https://monitoring.azure.com/.default"]
