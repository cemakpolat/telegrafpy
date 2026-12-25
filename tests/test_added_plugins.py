"""Nginx, ping, DNS, Jenkins, Linux, PostgreSQL and MySQL inputs; rename, defaults, enum, date,
pivot and clone; QuestDB, CrateDB, Kinesis, Azure and Google outputs; OAuth2."""
import json
import shutil
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest

from base import Metric, ReadError, WriteError
from plugins.processors.transform_processors import (CloneProcessor, DateProcessor, DefaultsProcessor, EnumProcessor,
                                                     PivotProcessor, RenameProcessor)

TS = 1700000000  # 2023-11-14 22:13:20 UTC


def one(processor, name="m", tags=None, fields=None):
    original = Metric(name, tags or {}, fields or {}, TS)
    before = (original.name, dict(original.tags), dict(original.fields))
    results = [(m.name, m.tags, m.fields) for m in processor.process([original])]
    assert (original.name, original.tags, original.fields) == before  # others may hold the same metric
    return results


@pytest.fixture
def web():
    """An HTTP server: answers[path] is a (status, body) or a list of them, requests are kept"""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            path = self.path.split("?")[0]
            server.seen.append(SimpleNamespace(path=path, query=parse_qs(self.path.partition("?")[2]),
                                               headers=self.headers, body=body))
            answer = server.answers.get(path, (200, ""))
            if callable(answer):
                answer = answer(server.seen[-1])
            status, text = answer.pop(0) if isinstance(answer, list) else answer
            data = (text if isinstance(text, str) else json.dumps(text)).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        do_POST = do_GET

        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.seen, server.answers, server.url = [], {}, f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


# ------------------------------------------------------------------ processors

def test_rename():
    p = RenameProcessor([{"measurement": "m", "dest": "n"}, {"tag": "a", "dest": "b"}, {"field": "x", "dest": "y"}])
    assert one(p, tags={"a": "1"}, fields={"x": 1, "z": 2}) == [("n", {"b": "1"}, {"y": 1, "z": 2})]
    with pytest.raises(ValueError):
        RenameProcessor([{"tag": "a"}])


def test_defaults():
    p = DefaultsProcessor({"a": 1, "b": 2, "c": 3, "d": 4})
    assert one(p, fields={"a": 0, "b": " ", "c": None}) == [("m", {}, {"a": 0, "b": 2, "c": 3, "d": 4})]


def test_enum():
    p = EnumProcessor([{"field": "s", "value_mappings": {"up": 1, "down": 0}, "dest": "code", "default": -1},
                       {"field": "ok", "value_mappings": {"true": "yes"}},
                       {"tag": "t", "value_mappings": {"1": 5}}])
    assert one(p, tags={"t": "1"}, fields={"s": "up", "ok": True}) == [
        ("m", {"t": "5"}, {"s": "up", "code": 1, "ok": "yes"})]
    assert one(p, tags={"t": "2"}, fields={"s": "?", "ok": False}) == [
        ("m", {"t": "2"}, {"s": "?", "code": -1, "ok": False})]
    with pytest.raises(ValueError):
        EnumProcessor([{"field": "s"}])


def test_date():
    assert one(DateProcessor(tag_key="day", date_format="%d.%m. %H"), fields={"x": 1}) == [
        ("m", {"day": "14.11. 22"}, {"x": 1})]
    assert one(DateProcessor(field_key="h", date_format="%d %H", timezone="Asia/Tokyo", date_offset=3600)) == [
        ("m", {}, {"h": "15 08"})]
    with pytest.raises(ValueError):
        DateProcessor()


def test_pivot_and_clone():
    p = PivotProcessor("sensor", "value")
    assert one(p, tags={"sensor": "temp", "room": "1"}, fields={"value": 3, "q": 1}) == [
        ("m", {"room": "1"}, {"temp": 3, "q": 1})]
    assert one(p, fields={"value": 3}) == [("m", {}, {"value": 3})]
    assert one(CloneProcessor(name_prefix="a_", name_suffix="_z", tags={"copy": "1"}), tags={"h": "x"}) == [
        ("m", {"h": "x"}, {}), ("a_m_z", {"h": "x", "copy": "1"}, {})]


# ------------------------------------------------------------------ inputs

def test_nginx(web):
    from plugins.inputs.nginx_input import NginxInput
    web.answers = {"/status": (200, "Active connections: 3 \nserver accepts handled requests\n 10 9 25 \n"
                                    "Reading: 0 Writing: 1 Waiting: 2 \n"), "/other": (200, "<html>")}
    metric, = NginxInput([web.url + "/status"]).gather()
    assert metric.tags == {"server": "127.0.0.1", "port": str(web.server_port)}
    assert metric.fields == {"active": 3, "accepts": 10, "handled": 9, "requests": 25, "reading": 0, "writing": 1,
                             "waiting": 2}
    with pytest.raises(ReadError, match="not a stub_status page") as failure:
        NginxInput([web.url + "/other", web.url + "/status"]).gather()
    assert len(failure.value.metrics) == 1


@pytest.mark.parametrize("text, received, average", [
    ("2 packets transmitted, 2 received, 0% packet loss, time 1001ms\n"
     "rtt min/avg/max/mdev = 0.030/0.035/0.041/0.005 ms", 2, 0.035),  # Linux
    ("2 packets transmitted, 1 packets received, 50.0% packet loss\n"
     "round-trip min/avg/max/stddev = 0.047/0.075/0.102/0.028 ms", 1, 0.075),  # macOS
    ("2 packets transmitted, 0 packets received, 100% packet loss", 0, None),  # BusyBox
])
def test_ping_output(text, received, average):
    from plugins.inputs.ping_input import PingInput
    fields = PingInput.parse(text)
    assert fields["packets_received"] == received and fields["percent_packet_loss"] == 100 - 50 * received
    assert fields.get("average_response_ms") == average
    with pytest.raises(RuntimeError, match="unknown host"):
        PingInput.parse("", "ping: unknown host")
    with pytest.raises(ValueError):
        PingInput(["-f"])


@pytest.mark.parametrize("text, received, average", [
    ("\nPinging example.com [192.0.2.1] with 32 bytes of data:\n"
     "Reply from 192.0.2.1: bytes=32 time=12ms TTL=57\nReply from 192.0.2.1: bytes=32 time<1ms TTL=57\n\n"
     "Ping statistics for 192.0.2.1:\n    Packets: Sent = 2, Received = 2, Lost = 0 (0% loss),\n"
     "Approximate round trip times in milli-seconds:\n    Minimum = 1ms, Maximum = 12ms, Average = 6ms\n", 2, 6.5),
    ("Antwort von ::1: Zeit=3ms \nZeitüberschreitung der Anforderung.\n\nPing-Statistik für ::1:\n"
     "    Pakete: Gesendet = 2, Empfangen = 1, Verloren = 1\n    (50% Verlust),\n"
     "    Minimum = 3ms, Maximum = 3ms, Mittelwert = 3ms\n", 1, 3),
    ("Request timed out.\nReply from 192.0.2.9: Destination host unreachable.\n"
     "    Packets: Sent = 2, Received = 1, Lost = 1 (50% loss),\n", 0, None),
])
def test_ping_output_of_windows(text, received, average):
    from plugins.inputs.ping_input import PingInput
    fields = PingInput.parse_windows(text, 2)
    assert fields["packets_received"] == received and fields["percent_packet_loss"] == 100 - 50 * received
    assert fields.get("average_response_ms") == average
    with pytest.raises(RuntimeError, match="could not find"):
        PingInput.parse_windows("Ping request could not find host nowhere. Please check the name", 2)


def test_ping_runs():
    from plugins.inputs.ping_input import PingInput
    if not shutil.which("ping"):
        pytest.skip("needs ping")
    metric, = PingInput(["127.0.0.1"]).gather()
    assert metric.fields["packets_received"] == 1 and "average_response_ms" in metric.fields


def test_dns():
    from plugins.inputs.dns_input import DnsInput
    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    server.bind(("127.0.0.1", 0))
    server.settimeout(5)
    questions = []

    def answer():
        for rcode, answers in ((0, 2), (3, 0)):
            question, address = server.recvfrom(512)
            questions.append(question[12:])
            server.sendto(b"\0\0" + b"\0" * 12, address)  # another id: not the answer
            server.sendto(question[:2] + struct.pack(">HHHHH", 0x8180 | rcode, 1, answers, 0, 0) + question[12:],
                          address)
    threading.Thread(target=answer, daemon=True).start()
    port = server.getsockname()[1]
    found, = DnsInput(["127.0.0.1"], ["www.example.com"], "AAAA", port).gather()
    assert questions == [b"\x03www\x07example\x03com\x00\x00\x1c\x00\x01"]
    assert found.tags["result"] == "success" and found.fields["answers"] == 2 and found.fields["query_time_ms"] > 0
    missing, = DnsInput(["127.0.0.1"], ["nope.test"], port=port).gather()
    assert missing.tags["rcode"] == "NXDOMAIN" and missing.fields["rcode_value"] == 3
    silent, = DnsInput(["127.0.0.1"], ["a.test"], port=port, timeout=0.1).gather()
    assert silent.tags["result"] == "timeout" and silent.fields == {"result_code": 1}
    server.close()
    with pytest.raises(ValueError):
        DnsInput(["127.0.0.1"], ["x" * 64 + ".com"])


def test_jenkins(web):
    from plugins.inputs.jenkins_input import JenkinsInput
    build = {"number": 7, "result": "FAILURE", "duration": 1500, "timestamp": TS * 1000}
    monitors = {"hudson.node_monitors.DiskSpaceMonitor": {"size": 5}, "hudson.node_monitors.SwapSpaceMonitor": None}
    web.answers = {
        "/computer/api/json": (200, {"busyExecutors": 1, "totalExecutors": 2, "computer": [
            {"displayName": "main", "offline": False, "numExecutors": 2, "monitorData": monitors}]}),
        "/api/json": (200, {"jobs": [{"name": "new", "lastCompletedBuild": None}, {"name": "team", "jobs": [
            {"name": "app", "lastCompletedBuild": build}]}]})}
    server, node, job = JenkinsInput(web.url + "/", "u", "p").gather()
    assert server.fields == {"busy_executors": 1, "total_executors": 2}
    assert node.fields == {"online": 1, "num_executors": 2, "disk_available": 5}
    assert (job.tags["name"], job.tags["parents"], job.tags["result"]) == ("app", "team", "FAILURE")
    assert job.fields == {"number": 7, "duration": 1500, "result_code": 1, "finished": TS + 1}
    assert web.seen[0].headers["Authorization"].startswith("Basic ")


def test_linux_statistics(tmp_path):
    from plugins.inputs.linux_input import ConntrackInput, InterruptsInput, KernelInput
    files = {"sys/net/netfilter/nf_conntrack_count": "50\n", "sys/net/netfilter/nf_conntrack_max": "200\n",
             "stat": "cpu  1 2 3\nintr 99 1 2\nctxt 500\nbtime 1700000000\nprocesses 42\nprocs_running 2\n",
             "interrupts": "      CPU0  CPU1\n  0:   5   6  IO-APIC 2-edge  timer\n"
                           "NMI:  1  2  Non-maskable interrupts\nERR:   3\n",
             "softirqs": "      CPU0  CPU1\n  HI:   1   0\n"}
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    proc = str(tmp_path)
    assert ConntrackInput(proc).gather()[0].fields == {"count": 50, "max": 200, "used_percent": 25.0}
    assert KernelInput(proc).gather()[0].fields == {"interrupts": 99, "context_switches": 500, "boot_time": TS,
                                                    "processes_forked": 42, "processes_running": 2}
    assert [(m.name, m.tags, m.fields) for m in InterruptsInput(True, proc).gather()] == [
        ("interrupts", {"irq": "0", "device": "IO-APIC 2-edge timer"}, {"total": 11, "CPU0": 5, "CPU1": 6}),
        ("interrupts", {"irq": "NMI", "device": "Non-maskable interrupts"}, {"total": 3, "CPU0": 1, "CPU1": 2}),
        ("interrupts", {"irq": "ERR"}, {"total": 3, "CPU0": 3}),
        ("soft_interrupts", {"irq": "HI"}, {"total": 1, "CPU0": 1, "CPU1": 0})]
    (tmp_path / "interrupts").write_text("")
    assert [m.name for m in InterruptsInput(False, proc).gather()] == ["soft_interrupts"]
    with pytest.raises(RuntimeError, match="not active"):
        ConntrackInput(str(tmp_path / "none")).gather()


def test_mysql_status_becomes_one_metric(monkeypatch):
    from plugins.inputs.database_server_input import MysqlInput

    class Cursor:
        def execute(self, query):
            self.rows = [("max_connections", "151")] if "VARIABLES" in query else [
                ("Threads_running", "2"), ("Uptime", "9"), ("Ssl_cipher", ""), ("Ratio", "0.5"), ("Bad", "nan")]

        def fetchall(self):
            return self.rows

        def close(self):
            pass
    connection = SimpleNamespace(cursor=Cursor, close=lambda: None)

    def pool(self):
        self._pool = SimpleNamespace(get_connection=lambda: connection)
    monkeypatch.setattr(MysqlInput, "_initialize_pool", pool)
    metric, = MysqlInput("u:p@h").gather()
    assert metric.fields == {"threads_running": 2, "uptime": 9, "ratio": 0.5, "max_connections": 151}


def test_mysql_replica():
    from plugins.inputs.database_server_input import MysqlInput
    new = MysqlInput._replica({"Replica_IO_Running": "Yes", "Replica_SQL_Running": "No", "Source_Host": "a",
                               "Seconds_Behind_Source": None, "Channel_Name": ""})
    old = MysqlInput._replica({"Slave_IO_Running": "Connecting", "Slave_SQL_Running": "Yes", "Master_Host": "b",
                               "Seconds_Behind_Master": 4})
    assert (new.tags, new.fields) == ({"source": "a"}, {"io_running": 1, "sql_running": 0})
    assert (old.tags, old.fields) == ({"source": "b"}, {"io_running": 0, "sql_running": 1, "seconds_behind": 4})


# ------------------------------------------------------------------ outputs

def test_questdb_skips_only_what_is_refused(web):
    from plugins.outputs.questdb_output import QuestDBOutput
    stored = []

    def server(request):
        lines = request.body.decode().split("\n")[:-1]
        if any("bad" in line for line in lines):
            return 400, "bad value"
        stored.extend(lines)
        return 204, ""
    web.answers = {"/write": server}
    out = QuestDBOutput(web.url, bearer_token="t", retries=1)
    out.write([Metric("cpu", {"h": "a b"}, {"i": n, "f": 0.5, "s": "bad" if n == 2 else "x", "nan": float("nan")}, TS)
               for n in range(4)])
    assert stored == [f'cpu,h=a\\ b f=0.5,i={n}i,s="x" {TS}000000' for n in (0, 1, 3)]
    assert web.seen[0].query == {"precision": ["u"]} and web.seen[0].headers["Authorization"] == "Bearer t"
    web.answers = {"/write": (503, "down")}
    with pytest.raises(WriteError, match="503"):
        out.write([Metric("cpu", {}, {"v": 1})])


def test_cratedb(web, caplog):
    from plugins.outputs.cratedb_output import CrateDBOutput
    results = {"results": [{"rowcount": 1}, {"rowcount": -2, "error": {"message": "wrong type"}}]}
    web.answers = {"/_sql": [(503, "starting"), (200, {}), (200, results), (200, {"results": [{"rowcount": 1}]})]}
    out = CrateDBOutput(web.url, 'doc.m"x', retries=1)
    batch = [Metric("a", {"h": "1"}, {"v": 1, "n": float("inf")}, TS), Metric("a", {}, {"v": "text"}, TS)]
    with pytest.raises(WriteError, match="could not create"):
        out.write(batch)
    out.write(batch)
    assert "refused 1 of 2 metrics" in caplog.text and "wrong type" in caplog.text
    out.write(batch[:1])
    bodies = [json.loads(r.body) for r in web.seen]
    assert [b["stmt"].split()[0] for b in bodies] == ["CREATE", "CREATE", "INSERT", "INSERT"]  # created once
    assert '"doc"."m""x"' in bodies[2]["stmt"]
    assert bodies[2]["bulk_args"][0] == [TS * 1000, "a", {"h": "1"}, {"v": 1}]


def test_kinesis_returns_only_what_failed():
    from plugins.outputs import kinesis_output
    out = kinesis_output.KinesisOutput("s", partition_tag="h", access_key="a", secret_key="b")
    calls = []

    def put_records(StreamName, Records):
        calls.append(Records)
        busy = len(calls) == 2 and len(metrics) == 1200
        return {"FailedRecordCount": int(busy), "Records": [
            {"ErrorCode": "Throttled"} if busy and i == 1 else {} for i in range(len(Records))]}
    out.client = SimpleNamespace(put_records=put_records)
    metrics = [Metric("m", {"h": "x"} if n else {}, {"n": n}, TS) for n in range(1200)]
    with pytest.raises(WriteError, match="Throttled") as failure:
        out.write(metrics)
    assert [len(c) for c in calls] == [500, 500]
    assert failure.value.undelivered == [metrics[501], *metrics[1000:]]
    assert (calls[0][0]["PartitionKey"], calls[0][1]["PartitionKey"]) == ("m", "x")
    calls.clear()
    metrics = [Metric("m", {}, {"s": "x" * 900_000}) for _ in range(6)]
    out.write(metrics)
    assert [len(c) for c in calls] == [4, 2]  # at most 5 MB per request


def test_azure_monitor(web, caplog):
    from plugins.outputs.azure_monitor_output import AzureMonitorOutput
    now = int(time.time())
    web.answers = {"/token": (200, {"access_token": "abc", "expires_in": 3600})}
    out = AzureMonitorOutput("westeurope", "/subscriptions/1", "tenant", "id", "secret", endpoint_url=web.url,
                             token_url=web.url + "/token")
    out.write([Metric("cpu", {"b": "2", "a": "1", "empty": ""}, {"usage": 5, "text": "x"}, now),
               Metric("cpu", {}, {"usage": 6}, now - 3600)])
    out.write([Metric("cpu", {}, {"usage": 7}, now)])
    login, first, second = web.seen  # one login for both
    assert parse_qs(login.body.decode()) == {
        "grant_type": ["client_credentials"], "client_id": ["id"], "client_secret": ["secret"],
        "scope": ["https://monitoring.azure.com/.default"]}
    assert first.path == "/subscriptions/1/metrics" and first.headers["Authorization"] == "Bearer abc"
    assert json.loads(first.body)["data"]["baseData"] == {
        "metric": "usage", "namespace": "telegrafpy/cpu", "dimNames": ["a", "b"],
        "series": [{"min": 5.0, "max": 5.0, "sum": 5.0, "count": 1, "dimValues": ["1", "2"]}]}
    assert "1 skipped" in caplog.text


def test_azure_monitor_with_managed_identity(web, monkeypatch):
    from plugins.outputs.azure_monitor_output import AzureMonitorOutput
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    monkeypatch.setenv("no_proxy", "")
    web.answers = {"/token": (200, {"access_token": "abc", "expires_in": "3600"})}  # Azure sends text
    out = AzureMonitorOutput("westeurope", "/subscriptions/1", client_id="mine", endpoint_url=web.url,
                             token_url=web.url + "/token")
    assert out.auth.token() == "abc"  # without the proxy
    login, = web.seen
    assert login.headers["Metadata"] == "true" and login.query == {
        "api-version": ["2018-02-01"], "resource": ["https://monitoring.azure.com/"], "client_id": ["mine"]}
    for wrong in ({"tenant_id": "t"}, {"client_secret": "s"}, {"tenant_id": "t", "client_secret": "s"}):
        with pytest.raises(ValueError):
            AzureMonitorOutput("westeurope", "/subscriptions/1", **wrong)


def test_google_cloud_monitoring(web):
    from plugins.outputs.google_cloud_monitoring_output import GoogleCloudMonitoringOutput
    out = GoogleCloudMonitoringOutput("p", endpoint_url=web.url, login=False, retries=1)
    batch = [Metric("disk.io", {"1h": "a"}, {"r%": 1, "old": 9}, TS), Metric("disk.io", {"1h": "a"}, {"r%": 2}, TS + 5)]
    out.write([batch[1], Metric("disk.io", {"1h": "a"}, {"r%": 8}, TS + 3), batch[0]])
    first, request = web.seen  # the oldest first; TS + 3 is too close to TS + 5
    first, = json.loads(first.body)["timeSeries"]
    assert first["points"][0]["value"]["doubleValue"] == 1.0
    assert request.path == "/v3/projects/p/timeSeries"
    series = {s["metric"]["type"].rsplit("/", 1)[1]: s for s in json.loads(request.body)["timeSeries"]}
    assert series["r_"]["metric"] == {"type": "custom.googleapis.com/telegrafpy/disk_io/r_", "labels": {"l1h": "a"}}
    assert [s["points"][0]["value"]["doubleValue"] for s in (series["r_"], series["old"])] == [2.0, 9.0]
    web.answers = {"/v3/projects/p/timeSeries": (500, "down")}
    with pytest.raises(WriteError) as failure:
        out.write(batch)
    assert failure.value.undelivered is None  # all metrics again, not Google's series
    out.close()


# ------------------------------------------------------------------ OAuth2

def test_oauth2_login_for_http_plugins(web):
    from plugins.inputs.http_api_input import Http_apiInputPlugin
    from plugins.outputs.http_output import HTTPOutputPlugin
    tokens = iter("abcdef")
    web.answers = {"/token": lambda r: (200, {"access_token": next(tokens), "expires_in": 3600}),
                   "/in": (200, {"v": 1}), "/out": [(200, ""), (401, "revoked"), (200, "")]}
    login = {"token_url": web.url + "/token", "client_id": "i", "client_secret": "s", "scopes": ["x", "y"]}
    source = Http_apiInputPlugin(web.url + "/in", **login)
    assert source.gather()[0].fields == source.gather()[0].fields == {"v": 1}
    assert parse_qs(web.seen[0].body.decode())["scope"] == ["x y"]
    assert [r.headers["Authorization"] for r in web.seen] == [None, "Bearer a", "Bearer a"]
    web.seen.clear()
    out = HTTPOutputPlugin(web.url + "/out", retries=2, **login)
    out.write([Metric("m", {}, {"v": 1})])
    assert [r.headers["Authorization"] for r in web.seen if r.path == "/out"] == ["Bearer b", "Bearer b", "Bearer c"]
    web.answers["/token"] = (400, "wrong secret")
    refused = HTTPOutputPlugin(web.url + "/out", retries=1, **login)
    with pytest.raises(WriteError, match="login"):  # the metrics are kept
        refused.write([Metric("m", {}, {"v": 1})])
    with pytest.raises(ValueError):
        Http_apiInputPlugin(web.url, client_id="i")


def test_tls_settings_of_http_plugins():
    from plugins.http_tools import requests_tls
    assert requests_tls() == {}
    assert requests_tls("ca.pem", "c.pem", "k.pem") == {"verify": "ca.pem", "cert": ("c.pem", "k.pem")}
    assert requests_tls("ca.pem", tls_insecure=True) == {"verify": False}
