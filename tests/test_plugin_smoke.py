"""
End-to-end smoke tests: every plugin is built the way the agent builds it
(PluginManager.bind_config + constructor kwargs from a TOML-shaped dict) and its
main method is driven with realistic metrics. Local resources (temp files,
localhost sockets, the current process) are real; remote services are faked.
"""

import csv
import datetime
import gzip
import io
import json
import os
import socket
import ssl
import sys
import threading
import time
import types
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from base import Metric, ReadError, WriteError  # noqa: E402
from core.plugin_manager import PluginManager  # noqa: E402

PM = PluginManager(enable_health_checks=False)
TS = int(time.time())


def make(cls, **config):
    """Construct a plugin exactly like PluginManager._create_plugin_instance."""
    return cls(**PM.bind_config(cls, config))


def sample():
    return [
        Metric("cpu", {"host": "web 1", "region": "eu"},
               {"usage": 42.5, "cores": 8, "state": "ok", "throttled": True}, TS),
        Metric("mem", {"host": "web 1"}, {"used_mb": 2048, "ratio": 0.5}, TS),
    ]


def wait_for(cond, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def free_port(kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# --------------------------------------------------------------------------- local fakes

class _Capture(BaseHTTPRequestHandler):
    def _handle(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.requests.append((self.command, self.path, dict(self.headers), body))
        status, headers, payload = self.server.respond(self.command, self.path)
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    do_GET = do_POST = do_HEAD = do_PUT = _handle

    def log_message(self, *args):
        pass


@pytest.fixture
def http_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Capture)
    server.requests = []
    server.respond = lambda method, path: (200, {"Content-Type": "application/json"}, b"{}")
    server.url = f"http://127.0.0.1:{server.server_port}"
    server.posts = lambda: [r for r in server.requests if r[0] == "POST"]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


class TcpSink:
    """Accepts TCP connections on localhost and records everything received."""

    def __init__(self, port=0):
        self.sock = socket.create_server(("127.0.0.1", port))
        self.port = self.sock.getsockname()[1]
        self.data = b""
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._read, args=(conn,), daemon=True).start()

    def _read(self, conn):
        with conn:
            while chunk := conn.recv(65536):
                self.data += chunk

    def close(self):
        self.sock.close()


class MiniBroker(TcpSink):
    """Just enough MQTT 3.1.1 for a QoS-0 publisher: CONNACK, PINGRESP, record PUBLISH."""

    def __init__(self, port=0):
        self.published = []
        super().__init__(port)

    def _read(self, conn):
        buf = b""
        with conn:
            while True:
                try:
                    chunk = conn.recv(65536)
                except OSError:
                    return
                if not chunk:
                    return
                buf += chunk
                while (packet := self._split(buf)) is not None:
                    ptype, body, buf = packet
                    if ptype == 1:
                        conn.sendall(b"\x20\x02\x00\x00")
                    elif ptype == 12:
                        conn.sendall(b"\xd0\x00")
                    elif ptype == 3:
                        tlen = int.from_bytes(body[:2], "big")
                        self.published.append((body[2:2 + tlen].decode(), body[2 + tlen:]))

    @staticmethod
    def _split(buf):
        length, shift, i = 0, 0, 1
        while True:
            if i >= len(buf):
                return None
            byte = buf[i]
            length |= (byte & 0x7F) << shift
            shift += 7
            i += 1
            if not byte & 0x80:
                break
        if len(buf) < i + length:
            return None
        return buf[0] >> 4, buf[i:i + length], buf[i + length:]


# --------------------------------------------------------------------------- processors

def test_conversion_processor():
    from plugins.processors.conversion_processor import ConversionProcessor
    proc = make(ConversionProcessor, namepass=["sens*"], conversions=[
        {"field": "temp", "from_unit": "c", "to_unit": "f"},
        {"field": "mem", "from_unit": "mb", "to_unit": "gb"},
    ])
    source = Metric("sensor", {"host": "a"}, {"temp": 100, "mem": 2048.0, "label": "rack-1", "ok": True}, TS)
    other = Metric("cpu", {"host": "a"}, {"temp": 100}, TS)
    out = proc.process([source, other])

    assert [m.name for m in out] == ["sensor", "cpu"]
    assert out[0].fields == {"temp": 212.0, "mem": 2.0, "label": "rack-1", "ok": True}
    assert out[0].tags == {"host": "a"} and out[0].timestamp == TS
    assert out[1].fields == {"temp": 100}          # namepass glob did not match
    assert source.fields["temp"] == 100            # input not mutated


def test_regex_processor():
    from plugins.processors.regex_processor import RegexProcessor
    proc = make(RegexProcessor, namepass=["access*"], patterns=[
        {"source_field": "message", "regex": r"status=(\d+) took=(\d+)ms",
         "dest_fields": ["status", "took_ms"]},
        {"source_field": "message", "regex": r"^(get|post)\b", "dest_field": "method",
         "case_insensitive": True},
    ])
    out = proc.process([
        Metric("access_log", {"host": "a"}, {"message": "GET /x status=200 took=35ms", "bytes": 512}, TS),
        Metric("cpu", {}, {"usage": 1.5}, TS),
    ])
    assert out[0].fields == {"message": "GET /x status=200 took=35ms", "bytes": 512,
                             "status": "200", "took_ms": "35", "method": "GET"}
    assert out[1].fields == {"usage": 1.5}

    strict = make(RegexProcessor, patterns=[
        {"source_field": "message", "regex": r"status=(\d+)", "dest_field": "status", "required": True}])
    kept = strict.process([Metric("l", {}, {"message": "status=500"}, TS),
                           Metric("l", {}, {"message": "nothing here"}, TS)])
    assert [m.fields.get("status") for m in kept] == ["500"]


def test_template_processor():
    from plugins.processors.template_processor import TemplateProcessor
    proc = make(TemplateProcessor, namepass=["cp*"], transforms={
        "summary": "{{.host | upper}} {{.name}}={{.usage}}",
        "note": "{{if .state}}state={{.state}}{{end}}{{if .missing}}never{{end}}",
        "usage": "{{.usage}}%",
    })
    cpu, mem = proc.process(sample())
    assert cpu.fields["summary"] == "WEB 1 cpu=42.5"
    assert cpu.fields["note"] == "state=ok"
    assert cpu.fields["usage"] == 42.5 and cpu.fields["usage_transformed"] == "42.5%"
    assert "summary" not in mem.fields

    overwrite = make(TemplateProcessor, transforms={"usage": "{{.usage}}%"}, overwrite_existing=True)
    assert overwrite.process(sample())[0].fields["usage"] == "42.5%"


def test_enrichment_processor(http_server):
    from plugins.processors.enrichment_processor import EnrichmentProcessor
    http_server.respond = lambda method, path: (
        200, {"Content-Type": "application/json"}, json.dumps({"owner": "team-a", "tier": 2}).encode())
    api = make(EnrichmentProcessor, enrichment_source="api", lookup_field="host", output_field="cmdb",
               api_url=http_server.url + "/lookup?host={{.host}}&metric={{.name}}", namepass=["cp*"])
    cpu, mem = api.process([Metric("cpu", {"host": "web1"}, {"usage": 1.0}, TS),
                            Metric("mem", {"host": "web1"}, {"used": 1}, TS)])
    assert cpu.fields == {"usage": 1.0, "cmdb_owner": "team-a", "cmdb_tier": 2}
    assert mem.fields == {"used": 1}
    assert [r[1] for r in http_server.requests] == ["/lookup?host=web1&metric=cpu"]

    dns = make(EnrichmentProcessor, enrichment_source="dns", lookup_field="target", output_field="ip")
    out = dns.process([Metric("ping", {}, {"target": "localhost", "rtt": 0.1}, TS)])
    assert out[0].fields == {"target": "localhost", "rtt": 0.1, "ip_result": "127.0.0.1"}


def test_python_code_processor():
    from plugins.processors.python_code import Python_codeProcessor
    proc = make(Python_codeProcessor, code=(
        "metric.fields['usage_ratio'] = round(metric.fields.get('usage', 0) / 100, 3)\n"
        "metric.tags['processed'] = 'yes'\n"))
    originals = sample()
    cpu, mem = proc.process(originals)
    assert cpu.fields["usage_ratio"] == 0.425 and mem.fields["usage_ratio"] == 0.0
    assert cpu.tags["processed"] == "yes" and cpu.timestamp == TS
    assert "usage_ratio" not in originals[0].fields


def test_external_executable_processor():
    from plugins.processors.external_executable import External_executableProcessor
    proc = make(External_executableProcessor, command=f"{sys.executable} scripts/external_processor.py",
                working_dir=str(ROOT), timeout=20)
    cpu, mem = proc.process(sample())
    assert cpu.name == "cpu" and cpu.tags == {"host": "web 1", "region": "eu"} and cpu.timestamp == TS
    assert cpu.fields == {"usage": 42.5, "cores": 8, "state": "ok", "throttled": True,
                          "processed_by_external": True}
    assert mem.fields["processed_by_external"] is True


# --------------------------------------------------------------------------- aggregators

def series(name, field, values, tags=None, start=None, step=0):
    start = TS if start is None else start
    return [Metric(name, dict(tags or {"host": "a"}), {field: v, "label": "x"}, start + i * step)
            for i, v in enumerate(values)]


def run_window(agg, metrics):
    """One aggregation period as the agent drives it: batches in, then the period ends."""
    passed_through = agg.process_metrics(metrics)
    return passed_through, agg.flush()


def test_basicstats_aggregator():
    from plugins.aggregators.basicstats import BasicStatsAggregator
    agg = make(BasicStatsAggregator, period=60, namepass=["cp*"])
    passed, out = run_window(agg, series("cpu", "usage", [10, 20, 30, 40]) + series("mem", "used", [1, 2]))
    assert passed == []
    assert [m.name for m in out] == ["cpu_basicstats"]
    fields = out[0].fields
    assert (fields["usage_min"], fields["usage_max"], fields["usage_mean"]) == (10.0, 40.0, 25.0)
    assert (fields["usage_count"], fields["usage_sum"], fields["usage_median"]) == (4, 100.0, 25.0)
    assert fields["usage_stddev"] == pytest.approx(12.9099, abs=1e-3)
    assert not any(k.startswith("label") for k in fields)
    assert out[0].tags["host"] == "a"
    assert agg.flush() == []                                   # buffer was drained

    keep = make(BasicStatsAggregator, period=60, drop_original=False, stats=["mean"])
    batch = series("cpu", "usage", [1, 3])
    assert keep.process_metrics(batch) == batch
    assert keep.flush()[0].fields == {"usage_mean": 2.0}


def test_counter_aggregator():
    from plugins.aggregators.counter import CounterAggregator
    agg = make(CounterAggregator, period=60, fieldpass=["bytes"])
    _, out = run_window(agg, series("net", "bytes", [100, 150, 210], start=TS - 30, step=10))
    assert [m.name for m in out] == ["net_counter"]
    fields = out[0].fields
    assert fields["bytes_delta_sum"] == 110.0 and fields["bytes_delta_count"] == 2
    assert fields["bytes_rate_mean"] == pytest.approx(5.5)
    assert (fields["bytes_rate_min"], fields["bytes_rate_max"]) == (5.0, 6.0)

    # The increase across the window boundary (210 -> 300) must not be lost
    _, out = run_window(agg, series("net", "bytes", [300], start=TS))
    assert out[0].fields["bytes_delta_sum"] == 90.0
    assert out[0].fields["bytes_rate_mean"] == pytest.approx(9.0)


def test_histogram_aggregator():
    from plugins.aggregators.histogram import HistogramAggregator
    agg = make(HistogramAggregator, period=60, buckets=[10.0, 20.0, 30.0], fieldpass=["ms"])
    _, out = run_window(agg, series("latency", "ms", [5, 15, 25, 25]))
    assert [m.name for m in out] == ["latency_ms_histogram"]
    fields = out[0].fields
    assert (fields["le_10.0"], fields["le_20.0"], fields["le_30.0"]) == (1, 2, 4)   # cumulative
    assert (fields["count"], fields["sum"]) == (4, 70.0)

    plain = make(HistogramAggregator, period=60, buckets=[10.0, 20.0, 30.0], cumulative=False,
                 fieldpass=["ms"])
    _, out = run_window(plain, series("latency", "ms", [5, 15, 25, 25]))
    assert [out[0].fields[k] for k in ("le_10.0", "le_20.0", "le_30.0")] == [1, 1, 2]

    # Auto-generated buckets are per metric, not shared by every metric with the same field name
    auto = make(HistogramAggregator, period=60, bucket_count=4, fieldpass=["value"])
    _, out = run_window(auto, series("small", "value", [0.1, 0.2, 0.3, 0.4])
                        + series("big", "value", [100, 200, 300, 400]))
    by_name = {m.name: m.fields for m in out}
    for name in ("small_value_histogram", "big_value_histogram"):
        top = max(v for k, v in by_name[name].items() if k.startswith("le_"))
        assert top == by_name[name]["count"] == 4, name


def test_percentile_aggregator():
    from plugins.aggregators.percentile_aggregator import PercentileAggregator
    agg = make(PercentileAggregator, period=60, percentiles=[50, 95, 99], namepass=["lat*"])
    _, out = run_window(agg, series("latency", "ms", range(1, 101)) + series("cpu", "usage", [1]))
    assert [m.name for m in out] == ["latency_percentiles"]
    assert out[0].fields == {"ms_p50": 50.0, "ms_p95": 95.0, "ms_p99": 99.0}
    assert out[0].tags["host"] == "a"


def test_moving_average_aggregator():
    from plugins.aggregators.moving_average_aggregator import MovingAverageAggregator
    values = series("load", "v", [10, 20, 30], start=TS - 2, step=1)

    sma = make(MovingAverageAggregator, period=60, method="simple", window_size_secs=60)
    assert run_window(sma, values)[1][0].fields == {"v_ma_60s": 20.0}

    wma = make(MovingAverageAggregator, period=60, method="weighted", window_size_secs=60)
    assert run_window(wma, values)[1][0].fields["v_ma_60s"] == pytest.approx((10 + 40 + 90) / 6)

    ema = make(MovingAverageAggregator, period=60, method="exponential", alpha=0.5, namepass=["lo*"])
    assert run_window(ema, values[:1])[1][0].fields == {"v_ma_60s": 10.0}
    _, out = run_window(ema, values[1:2])
    assert out[0].name == "load_ma" and out[0].fields == {"v_ma_60s": 15.0}


def test_late_flush_keeps_the_window():
    """Samples older than window_size_secs at flush time are still reported."""
    from plugins.aggregators.moving_average_aggregator import MovingAverageAggregator
    from plugins.aggregators.percentile_aggregator import PercentileAggregator
    values = series("load", "v", [10, 20, 30], start=int(time.time()) - 300, step=1)
    ma = make(MovingAverageAggregator, period=60, method="simple", window_size_secs=60)
    assert run_window(ma, values)[1][0].fields == {"v_ma_60s": 20.0}
    pct = make(PercentileAggregator, period=60, percentiles=[50], window_size_secs=60)
    assert run_window(pct, values)[1][0].fields == {"v_p50": 20.0}


def test_rate_aggregator():
    from plugins.aggregators.rate_aggregator import RateAggregator
    for method, name, field, expected in (("rate_per_sec", "net_rate", "rate_bytes", 5.0),
                                          ("delta", "net_delta", "delta_bytes", 50.0)):
        agg = make(RateAggregator, period=60, method=method, namepass=["ne*"], exclude_fields=["label"])
        assert run_window(agg, series("net", "bytes", [100], start=TS - 10))[1] == []   # no baseline yet
        _, out = run_window(agg, series("net", "bytes", [150], start=TS))
        assert [m.name for m in out] == [name]
        assert out[0].fields == {field: expected}
        assert out[0].tags["host"] == "a"


def test_windowing_aggregator_tumbling_and_sliding():
    from plugins.aggregators.windowing_aggregator import WindowingAggregator
    agg = make(WindowingAggregator, period=60, window_type="tumbling", window_size_secs=60,
               aggregation="sum", namepass=["re*"])
    _, out = run_window(agg, series("req", "n", [1, 2, 3], tags={"host": "a"})
                        + series("req", "n", [10, 20], tags={"host": "b"}))
    # one window per series, even though both fall into the same time slot
    assert {m.tags["host"]: m.fields for m in out} == {"a": {"n_sum": 6.0}, "b": {"n_sum": 30.0}}
    assert all(m.name == "req_windowed" for m in out)
    assert agg.flush() == []

    sliding = make(WindowingAggregator, period=60, window_type="sliding", window_size_secs=60,
                   slide_secs=30, aggregation="mean")
    _, out = run_window(sliding, series("req", "n", [4, 8]))
    assert len(out) == 2 and all(m.fields == {"n_mean": 6.0} for m in out)   # two overlapping windows


def test_windowing_aggregator_session():
    from plugins.aggregators.windowing_aggregator import WindowingAggregator
    agg = make(WindowingAggregator, period=60, window_type="session", gap_secs=10, aggregation="count")
    events = [Metric("clicks", {"user": "u1"}, {"n": 1}, ts) for ts in (TS - 100, TS - 98, TS - 50, TS - 45)]
    passed, closed = run_window(agg, events)
    assert passed == []
    # first session (2 events) closed by the 48s gap, second (2 events) by the flush
    assert [m.fields for m in closed] == [{"n_count": 2.0}, {"n_count": 2.0}]
    assert all(m.tags["user"] == "u1" and m.tags["window_type"] == "session" for m in closed)


# --------------------------------------------------------------------------- inputs

def test_process_input():
    import psutil
    from plugins.inputs.process_input import ProcessInput
    me = psutil.Process()
    plugin = make(ProcessInput, processes=[me.name()], include_children=True)
    mine = [m for m in plugin.gather() if m.tags["pid"] == str(os.getpid())]
    assert len(mine) == 1
    metric = mine[0]
    assert metric.name == "process_metrics" and metric.tags["process_name"] == me.name()
    assert metric.fields["memory_mb"] > 1 and metric.fields["num_threads"] >= 1
    assert 0 < metric.fields["memory_percent"] < 100
    assert metric.fields["cpu_percent"] >= 0 and metric.fields["children_count"] >= 0
    assert isinstance(metric.timestamp, (int, float))


def test_logs_input_file(tmp_path):
    from plugins.inputs.logs_input import LogsInput
    log = tmp_path / "app.log"
    log.write_text("Dec 25 10:00:00 host app[1]: ERROR disk full\n"
                   "Dec 25 10:00:01 host app[1]: error again\n"
                   "Dec 25 10:00:02 host app[1]: WARNING slow\n"
                   "Dec 25 10:00:03 host app[1]: INFO started\n"
                   "Dec 25 10:00:04 host app[1]: plain line\n")
    plugin = make(LogsInput, log_source="syslog", syslog_path=str(log))
    (metric,) = plugin.gather()
    assert metric.name == "log_events" and metric.tags == {"source": "syslog", "file": "app.log"}
    assert metric.fields == {"error_count": 2, "warning_count": 1, "info_count": 1, "total_events": 4}
    assert plugin.gather() == []                              # nothing new

    with log.open("a") as f:
        f.write("Dec 25 10:01:00 host app[1]: ERROR one more\n")
    assert plugin.gather()[0].fields["error_count"] == 1      # only the appended line

    log.write_text("Dec 25 10:02:00 host app[1]: WARN after rotation\n")   # rotated: file is shorter now
    assert plugin.gather()[0].fields["warning_count"] == 1


def test_logs_input_journald(monkeypatch):
    import subprocess
    from plugins.inputs.logs_input import LogsInput
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        first = len(calls) == 1
        out = ("Dec 25 10:00:00.000001 host sshd[1]: ERROR auth failed\n"
               "Dec 25 10:00:01.000001 host sshd[1]: INFO session opened\n" if first else "")
        return MagicMock(returncode=0, stdout=out + "-- cursor: s=abc;i=42\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    plugin = make(LogsInput, log_source="journald", journald_unit="sshd")
    (metric,) = plugin.gather()
    assert metric.tags == {"source": "journald", "unit": "sshd"}
    assert metric.fields == {"error_count": 1, "warning_count": 0, "info_count": 1, "total_events": 2}
    # the second read resumes after the cursor instead of re-counting the same lines
    assert plugin.gather() == []
    assert calls[1][calls[1].index("--after-cursor") + 1] == "s=abc;i=42"


def test_gpu_input(monkeypatch):
    import subprocess
    from plugins.inputs.gpu_input import GPUInput
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        query = next(a for a in cmd if a.startswith("--query-gpu=")).split("=", 1)[1].split(",")
        rows = [{"index": "0", "name": "Tesla T4", "temperature.gpu": "55", "power.draw": "70.50",
                 "memory.used": "1024", "memory.total": "15360", "utilization.gpu": "37"},
                {"index": "1", "name": "Tesla T4", "temperature.gpu": "61", "power.draw": "[N/A]",
                 "memory.used": "0", "memory.total": "15360", "utilization.gpu": "0"}]
        if any(q not in rows[0] for q in query):       # what the real tool does for unknown fields
            return MagicMock(returncode=2, stdout="", stderr="Field is not a valid field to query.")
        return MagicMock(returncode=0, stderr="",
                         stdout="".join(", ".join(r[q] for q in query) + "\n" for r in rows))

    monkeypatch.setattr(subprocess, "run", fake_run)
    plugin = make(GPUInput, gpu_type="nvidia")
    first, second = plugin.gather()
    assert first.name == "gpu_metrics"
    assert first.tags == {"gpu_index": "0", "gpu_type": "nvidia", "gpu_name": "Tesla T4"}
    assert first.fields == {"temperature_c": 55.0, "power_usage_w": 70.5, "memory_used_mb": 1024.0,
                            "memory_total_mb": 15360.0, "utilization_percent": 37.0}
    assert "power_usage_w" not in second.fields and second.fields["temperature_c"] == 61.0

    only_one = make(GPUInput, gpu_type="nvidia", gpu_indices=[1])
    assert [m.tags["gpu_index"] for m in only_one.gather()] == ["1"]


def test_apm_input():
    import requests
    from plugins.inputs.apm_input import APMInput
    port = free_port()
    plugin = make(APMInput, listen_addr="127.0.0.1", listen_port=port)
    plugin.initialize({})            # PluginLifecycle.initialize_plugin calls this hook
    try:
        url = f"http://127.0.0.1:{port}/metrics"
        single = requests.post(url, json={"metric_name": "req_latency", "value": 12.5, "status": 200,
                                          "tags": {"svc": "api"}, "timestamp": TS}, timeout=5)
        batch = requests.post(url, json=[{"name": "queue_depth", "value": 7},
                                         {"name": "bad", "value": "not-a-number"}], timeout=5)
        assert (single.status_code, batch.status_code) == (202, 202)
        assert requests.post(url, data="{broken", timeout=5).status_code == 400

        latency, depth = plugin.gather()
        assert (latency.name, latency.tags, latency.timestamp) == ("req_latency", {"svc": "api"}, TS)
        assert latency.fields == {"value": 12.5, "status": 200}
        assert depth.name == "queue_depth" and depth.fields == {"value": 7}
        assert plugin.gather() == []
    finally:
        plugin.close()
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=1)


def test_syslog_input():
    from plugins.inputs.syslog_input import SyslogInputPlugin
    port = free_port(socket.SOCK_DGRAM)
    plugin = make(SyslogInputPlugin, host="127.0.0.1", port=port, timeout=0.3)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            for i in range(3):
                client.sendto(f"<34>Oct 11 22:14:1{i} mymachine su: 'su root' failed #{i}".encode(),
                              ("127.0.0.1", port))
            client.sendto(b"not a syslog line", ("127.0.0.1", port))
        time.sleep(0.2)
        metrics = plugin.gather()                 # one gather drains everything that arrived
        assert len(metrics) == 4
        first = metrics[0]
        assert first.name == "syslog"
        assert first.tags["hostname"] == "mymachine" and first.tags["source"] == "127.0.0.1"
        assert (first.tags["facility"], first.tags["severity"]) == ("4", "2")
        assert first.fields["message"] == "su: 'su root' failed #0"
        assert (first.fields["priority"], first.fields["facility"], first.fields["severity"]) == (34, 4, 2)
        assert metrics[3].fields["message"] == "not a syslog line" and metrics[3].fields["parse_error"] is True
        assert plugin.gather() == []
    finally:
        plugin.sock.close()


def test_prometheus_input(http_server):
    from plugins.inputs.prometheus_input import PrometheusInputPlugin
    text = ('# HELP http_requests_total Total requests\n# TYPE http_requests_total counter\n'
            'http_requests_total{method="post",code="200"} 1027 1395066363000\n'
            'http_requests_total{method="get",code="500"} 3\n'
            '# TYPE process_cpu_seconds_total counter\nprocess_cpu_seconds_total 12.5\n'
            'temperature_celsius -3.2e1\ngo_goroutines 42\n')
    http_server.respond = lambda method, path: (200, {"Content-Type": "text/plain; version=0.0.4"},
                                                text.encode())
    plugin = make(PrometheusInputPlugin, url=http_server.url + "/metrics", bearer_token="s3cret",
                  namedrop=["go_goroutines"])
    got = [(m.name, m.tags, m.fields) for m in plugin.gather()]
    assert got == [
        ("http_requests_total", {"method": "post", "code": "200"}, {"value": 1027.0}),
        ("http_requests_total", {"method": "get", "code": "500"}, {"value": 3.0}),
        ("process_cpu_seconds_total", {}, {"value": 12.5}),
        ("temperature_celsius", {}, {"value": -32.0}),
    ]
    assert http_server.requests[0][2]["Authorization"] == "Bearer s3cret"

    query = {"status": "success", "data": {"resultType": "vector", "result": [
        {"metric": {"__name__": "up", "job": "node"}, "value": [TS, "1"]}]}}
    http_server.respond = lambda method, path: (200, {"Content-Type": "application/json"},
                                                json.dumps(query).encode())
    (up,) = make(PrometheusInputPlugin, url=http_server.url + "/api/v1/query?query=up").gather()
    assert (up.name, up.tags, up.fields) == ("up", {"job": "node"}, {"value": 1.0})


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost"),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "TelegrafPy Test")])
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    not_after = now + datetime.timedelta(days=10, hours=12)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(not_after)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
            .sign(key, hashes.SHA256()))
    folder = tmp_path_factory.mktemp("certs")
    cert_path, key_path = folder / "cert.pem", folder / "key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return cert_path, key_path, int(not_after.timestamp())


def _assert_cert_metric(metric, source, expiry):
    assert metric.name == "x509_cert"
    assert metric.tags["check_status"] == "success" and metric.tags["source"] == source
    assert metric.tags["common_name"] == "localhost" and metric.tags["issuer_org"] == "TelegrafPy Test"
    fields = metric.fields
    assert fields["check_success"] == 1 and fields["days_until_expiry"] == 10
    assert fields["expiry_timestamp"] == expiry
    assert (fields["is_expired"], fields["is_critical"], fields["is_warning"], fields["is_valid"]) == (0, 0, 1, 1)
    assert fields["is_active"] == 1 and fields["total_validity_days"] == 11 and fields["san_count"] == 1


def test_x509_cert_input_file(certificate):
    from plugins.inputs.x509_cert_input import X509CertInput
    cert_path, _, expiry = certificate
    plugin = make(X509CertInput, interval=60, sources=[{"type": "file", "source": str(cert_path)},
                                                       {"type": "file", "source": "/nonexistent.pem"}])
    assert plugin.interval == 60
    ok, failed = plugin.gather()
    _assert_cert_metric(ok, str(cert_path), expiry)
    assert failed.tags["check_status"] == "failed" and failed.fields["check_success"] == 0


def test_x509_cert_input_url(certificate):
    from plugins.inputs.x509_cert_input import X509CertInput
    cert_path, key_path, expiry = certificate
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_path, key_path)
    listener = socket.create_server(("127.0.0.1", 0))

    def serve():
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            try:
                with context.wrap_socket(conn, server_side=True):
                    pass
            except (ssl.SSLError, OSError):
                pass

    threading.Thread(target=serve, daemon=True).start()
    url = f"https://localhost:{listener.getsockname()[1]}"
    try:
        # self-signed: only readable with chain verification off
        (metric,) = make(X509CertInput, sources=[{"type": "url", "source": url}], verify_chain=False,
                         timeout=5).gather()
        _assert_cert_metric(metric, url, expiry)
        assert metric.tags["tls_version"].startswith("TLS") and metric.fields["port"] > 0
        (rejected,) = make(X509CertInput, sources=[{"type": "url", "source": url}], timeout=5).gather()
        assert rejected.tags["check_status"] == "failed"
    finally:
        listener.close()


def test_disk_input():
    from plugins.inputs.disk_input import DiskInputPlugin
    root = Path(sys.executable).anchor  # "/" or "C:\\"
    (metric,) = make(DiskInputPlugin, mount_points=[root], interval=30).gather()
    assert metric.name == "disk" and metric.tags["path"] == root and metric.tags["host"]
    fields = metric.fields
    assert fields["total"] > 0 and 0 <= fields["used_percent"] <= 100
    assert fields["used"] + fields["free"] <= fields["total"]
    assert make(DiskInputPlugin, mount_points=[root], namedrop=["disk"]).gather() == []


class _Cursor:
    description = [("datname",), ("numbackends",), ("cache_ratio",)]

    def __init__(self, executed, fail_on=None):
        self.executed, self.fail_on = executed, fail_on

    def execute(self, query):
        self.executed.append(query)
        if self.fail_on and self.fail_on in query:
            raise RuntimeError("relation does not exist")

    def fetchall(self):
        return [("shop", 5, Decimal("0.25")), ("logs", 7, Decimal("0.5"))]

    def close(self):
        pass


QUERIES = [{"name": "pg_activity", "query": "SELECT datname, numbackends, cache_ratio FROM stats"}]


def _fake_psycopg2(monkeypatch, pool_factory):
    module, pool_module = types.ModuleType("psycopg2"), types.ModuleType("psycopg2.pool")
    module.pool = pool_module
    pool_module.SimpleConnectionPool = pool_factory
    monkeypatch.setitem(sys.modules, "psycopg2", module)
    monkeypatch.setitem(sys.modules, "psycopg2.pool", pool_module)


def test_database_input_postgresql(monkeypatch):
    from plugins.inputs.database_input import DatabaseInput
    executed, conn, pool = [], MagicMock(), MagicMock(spec=["getconn", "putconn"])
    conn.cursor.side_effect = lambda: _Cursor(executed, fail_on="broken")
    pool.getconn.return_value = conn
    factory = MagicMock(side_effect=[RuntimeError("connection refused"), pool])
    _fake_psycopg2(monkeypatch, factory)

    plugin = make(DatabaseInput, connection_string="postgresql://u:p@localhost/db", db_type="postgresql",
                  queries=QUERIES + [{"name": "bad", "query": "SELECT broken"}], query_timeout=3)
    # the database was down at startup; the next gather connects. One of the queries fails
    with pytest.raises(ReadError, match="query bad: relation does not exist") as failure:
        plugin.gather()
    shop, logs = failure.value.metrics
    assert factory.call_count == 2
    assert (shop.name, shop.tags, shop.fields) == (
        "pg_activity", {"metric_name": "pg_activity", "datname": "shop"},
        {"numbackends": 5, "cache_ratio": 0.25})
    assert logs.tags["datname"] == "logs" and logs.fields == {"numbackends": 7, "cache_ratio": 0.5}
    assert QUERIES[0]["query"] in executed and "SET statement_timeout = 3000" in executed
    # every connection goes back clean: a failed query must not poison the next one
    assert pool.putconn.call_count == 2 and conn.rollback.call_count == 2


def test_database_input_mysql(monkeypatch):
    from plugins.inputs.database_input import DatabaseInput
    executed, conn, pool = [], MagicMock(), MagicMock(spec=["get_connection"])
    conn.cursor.side_effect = lambda: _Cursor(executed)
    pool.get_connection.return_value = conn
    mysql, connector, pooling = (types.ModuleType(n) for n in ("mysql", "mysql.connector",
                                                               "mysql.connector.pooling"))
    mysql.connector, connector.pooling = connector, pooling
    pooling.MySQLConnectionPool = MagicMock(return_value=pool)
    for mod in (mysql, connector, pooling):
        monkeypatch.setitem(sys.modules, mod.__name__, mod)

    plugin = make(DatabaseInput, connection_string="u:p@db.local:3307/shop", db_type="mysql", queries=QUERIES)
    kwargs = pooling.MySQLConnectionPool.call_args.kwargs
    assert {k: kwargs[k] for k in ("host", "port", "user", "password", "database")} == {
        "host": "db.local", "port": 3307, "user": "u", "password": "p", "database": "shop"}
    shop, logs = plugin.gather()
    assert shop.fields == {"numbackends": 5, "cache_ratio": 0.25} and logs.tags["datname"] == "logs"
    assert executed == [QUERIES[0]["query"]]
    conn.close.assert_called_once()              # MySQL pool connections are returned by close()


# --------------------------------------------------------------------------- outputs

def test_http_output(http_server):
    from plugins.outputs.http_output import HTTPOutputPlugin
    out = make(HTTPOutputPlugin, url=http_server.url + "/ingest", headers={"X-Token": "t0k"},
               auth=["user", "pass"], batch_size=1, retries=1)       # TOML has no tuples: auth is a list
    originals = sample()
    out.write(originals)
    out.close()
    posts = http_server.posts()
    assert [p[1] for p in posts] == ["/ingest", "/ingest"]
    assert posts[0][2]["X-Token"] == "t0k" and posts[0][2]["Authorization"].startswith("Basic ")
    assert [json.loads(p[3]) for p in posts] == [
        [{"name": m.name, "tags": m.tags, "fields": m.fields, "timestamp": TS}] for m in originals]


def test_graphite_output():
    from plugins.outputs.graphite_output import GraphiteOutputPlugin
    sink = TcpSink()
    try:
        out = make(GraphiteOutputPlugin, host="127.0.0.1", port=sink.port, prefix="tp", fielddrop=["cores"])
        originals = sample()
        out.write(originals)
        out.close()
        assert wait_for(lambda: sink.data.count(b"\n") == 4)
        assert sink.data.decode().splitlines() == [
            f"tp.cpu.usage;host=web_1;region=eu 42.5 {TS}",
            f"tp.cpu.throttled;host=web_1;region=eu 1 {TS}",      # bool as 0/1, string field skipped
            f"tp.mem.used_mb;host=web_1 2048 {TS}",
            f"tp.mem.ratio;host=web_1 0.5 {TS}",
        ]
        assert "cores" in originals[0].fields                    # fielddrop did not touch the shared metric
    finally:
        sink.close()


def test_graphite_output_connects_later():
    from plugins.outputs.graphite_output import GraphiteOutputPlugin
    port = free_port()
    out = make(GraphiteOutputPlugin, host="127.0.0.1", port=port, timeout=1, max_retries=1)   # server down
    sink = TcpSink(port)
    try:
        out.write(sample()[1:])
        assert wait_for(lambda: sink.data.count(b"\n") == 2)
        assert sink.data.decode().splitlines()[0] == f"mem.used_mb;host=web_1 2048 {TS}"
    finally:
        out.close()
        sink.close()


def test_victoriametrics_output(http_server):
    from plugins.outputs.victoriametrics_output import VictoriaMetricsOutput
    status = {"/api/v1/status/tsdb": 503}                       # not ready while the agent starts
    http_server.respond = lambda method, path: (status.get(path, 204), {}, b"")
    out = make(VictoriaMetricsOutput, url=http_server.url + "/", max_retries=1, fieldpass=["usage", "throttled",
                                                                                         "state", "ratio"])
    originals = sample() + [Metric("disk", {"path": 'C:\\data "x"'}, {"ratio": 1}, TS)]
    assert out.write(originals) == 4
    (post,) = http_server.posts()                               # sent right away, not held for a full batch
    assert post[1] == "/api/v1/import/prometheus"
    assert post[3].decode().splitlines() == [
        f'cpu_usage{{host="web 1",region="eu"}} 42.5 {TS * 1000}',
        f'cpu_throttled{{host="web 1",region="eu"}} 1.0 {TS * 1000}',
        f'mem_ratio{{host="web 1"}} 0.5 {TS * 1000}',
        f'disk_ratio{{path="C:\\\\data \\"x\\""}} 1.0 {TS * 1000}',
    ]
    assert "cores" in originals[0].fields

    # a failed batch is handed back to the caller, not kept
    status["/api/v1/import/prometheus"] = 500
    with pytest.raises(WriteError) as failure:
        out.write(sample()[1:])
    assert [m.name for m in failure.value.undelivered] == ["mem"]
    del status["/api/v1/import/prometheus"]
    assert out.write(sample()[:1]) == 2
    out.close()


def test_observability_output_datadog(http_server):
    from plugins.outputs.observability_output import ObservabilityOutput
    out = make(ObservabilityOutput, platform="datadog", api_key="dd-key", api_host=http_server.url,
               max_retries=1)
    assert out.write(sample()) == 5
    (post,) = http_server.posts()
    assert post[1] == "/api/v1/series" and post[2]["DD-API-KEY"] == "dd-key"
    series_ = json.loads(post[3])["series"]
    assert [s["metric"] for s in series_] == ["telegraf.cpu_usage", "telegraf.cpu_cores",
                                              "telegraf.cpu_throttled", "telegraf.mem_used_mb",
                                              "telegraf.mem_ratio"]
    assert series_[0] == {"metric": "telegraf.cpu_usage", "points": [[TS, 42.5]], "type": "gauge",
                          "host": "web 1", "tags": ["host:web 1", "region:eu"]}


def test_observability_output_splunk_and_newrelic(http_server):
    from plugins.outputs.observability_output import ObservabilityOutput
    splunk = make(ObservabilityOutput, platform="splunk", api_key="hec-token", api_host=http_server.url,
                  max_retries=1)
    assert splunk.write(sample()[1:]) == 2
    post = http_server.posts()[-1]
    assert post[1] == "/services/collector" and post[2]["Authorization"] == "Splunk hec-token"
    # HEC batches are concatenated event objects, one per metric value
    decoder, text, events = json.JSONDecoder(), post[3].decode(), []
    while text.strip():
        event, end = decoder.raw_decode(text.lstrip())
        events.append(event)
        text = text.lstrip()[end:]
    assert [(e["time"], e["host"], e["event"]["metric_name"], e["event"]["value"]) for e in events] == [
        (TS, "web 1", "mem_used_mb", 2048.0), (TS, "web 1", "mem_ratio", 0.5)]

    newrelic = make(ObservabilityOutput, platform="newrelic", api_key="nr-key", api_host=http_server.url,
                    max_retries=1)
    assert newrelic.write(sample()[1:]) == 2
    post = http_server.posts()[-1]
    assert post[1] == "/metric/v1" and post[2]["Api-Key"] == "nr-key"
    (payload,) = json.loads(post[3])
    assert payload["metrics"][0] == {"name": "telegraf.mem_used_mb", "type": "gauge", "value": 2048.0,
                                     "timestamp": TS * 1000, "attributes": {"host": "web 1"}}

    with pytest.raises(ValueError):
        make(ObservabilityOutput, platform="datadog", api_key="")


def test_timescaledb_output(monkeypatch):
    import plugins.outputs.timescaledb_output as mod
    conn, pool, extras = MagicMock(), MagicMock(), MagicMock()
    pool.getconn.return_value = conn
    factory = MagicMock(return_value=pool)
    monkeypatch.setattr(mod, "_PSYCOPG2_AVAILABLE", True)
    monkeypatch.setattr(mod, "SimpleConnectionPool", factory)
    monkeypatch.setattr(mod, "sql", MagicMock())
    monkeypatch.setattr(mod, "extras", extras)

    out = make(mod.TimescaleDBOutput, host="db.local", port=5433, database="tp", user="tp", password="pw",
               table_name="metrics", max_retries=1)
    assert factory.call_args.kwargs["host"] == "db.local" and factory.call_args.kwargs["port"] == 5433
    assert out.write(sample()) == 5                            # written right away, not held for a full batch
    rows = extras.execute_batch.call_args.args[2]
    when = datetime.datetime.fromtimestamp(TS, tz=datetime.timezone.utc)
    cpu_tags, mem_tags = json.dumps({"host": "web 1", "region": "eu"}), json.dumps({"host": "web 1"})
    assert rows == [(when, "cpu_usage", 42.5, cpu_tags), (when, "cpu_cores", 8.0, cpu_tags),
                    (when, "cpu_throttled", 1.0, cpu_tags), (when, "mem_used_mb", 2048.0, mem_tags),
                    (when, "mem_ratio", 0.5, mem_tags)]
    assert rows[0][0].tzinfo is not None                       # TIMESTAMPTZ needs a datetime, not an int
    conn.commit.assert_called()

    # a failed batch is rolled back and handed back to the caller, not kept
    extras.execute_batch.side_effect = [RuntimeError("server closed the connection"), None]
    with pytest.raises(WriteError, match="server closed") as failure:
        out.write(sample()[1:])
    assert [m.name for m in failure.value.undelivered] == ["mem"]
    conn.rollback.assert_called()
    assert out.write(sample()[:1]) == 3
    out.close()
    pool.closeall.assert_called_once()


def test_cloud_storage_output(monkeypatch):
    import plugins.outputs.cloud_storage_output as mod
    boto3 = MagicMock()
    monkeypatch.setattr(mod, "boto3", boto3)
    monkeypatch.setattr(mod, "S3_AVAILABLE", True)
    client = boto3.client.return_value

    out = make(mod.CloudStorageOutput, provider="s3", bucket="tp-metrics", prefix="raw", batch_size=2,
               region="eu-central-1")
    boto3.client.assert_called_with("s3", region_name="eu-central-1")
    assert out.write(sample()[:1]) == 0 and client.put_object.call_count == 0      # batch not full yet
    assert out.write(sample()[1:]) == 2
    call = client.put_object.call_args.kwargs
    assert call["Bucket"] == "tp-metrics" and call["Key"].startswith("raw/") and call["Key"].endswith(".jsonl")
    assert [json.loads(line) for line in call["Body"].decode().splitlines()] == [
        {"name": m.name, "tags": m.tags, "fields": m.fields, "timestamp": TS} for m in sample()]

    # a restarted agent must not overwrite the objects of the previous run
    again = make(mod.CloudStorageOutput, provider="s3", bucket="tp-metrics", prefix="raw", batch_size=2)
    again.write(sample())
    assert client.put_object.call_args.kwargs["Key"] != call["Key"]

    # a failed upload is handed back to the caller; close() flushes the rest
    packed = make(mod.CloudStorageOutput, provider="s3", bucket="tp-metrics", format="csv", compress=True,
                  batch_size=2)
    client.put_object.side_effect = [RuntimeError("SlowDown"), None, None]
    with pytest.raises(WriteError, match="SlowDown") as failure:
        packed.write(sample())
    assert packed.metric_buffer == []
    assert packed.write(failure.value.undelivered + sample()[:1]) == 2
    packed.close()
    bodies = [c.kwargs["Body"] for c in client.put_object.call_args_list[-2:]]
    rows = [list(csv.reader(io.StringIO(gzip.decompress(b).decode()))) for b in bodies]
    assert rows[0][0] == ["timestamp", "metric_name", "tags", "field_name", "field_value"]
    assert rows[0][1] == [str(TS), "cpu", json.dumps({"host": "web 1", "region": "eu"}), "usage", "42.5"]
    assert len(rows[0]) == 1 + 6 and [r[1] for r in rows[1][1:]] == ["cpu"] * 4
    assert client.put_object.call_args.kwargs["Key"].endswith(".csv.gz")


def test_file_output(tmp_path):
    from plugins.outputs.file_output import FileOutputPlugin
    path = tmp_path / "out" / "metrics.jsonl"
    # sizes and intervals written the way the shipped configs write them
    out = make(FileOutputPlugin, path=str(path), rotation_interval="1h", rotation_max_size="10MB",
               rotation_max_archives=5, fielddrop=["cores"])
    assert (out.rotation_interval, out.rotation_max_size) == (3600, 10 * 1024 * 1024)
    originals = sample()
    out.write(originals)
    out.write(originals[:1])                                    # the second write must land too
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert lines == [
        {"name": "cpu", "tags": {"host": "web 1", "region": "eu"},
         "fields": {"usage": 42.5, "state": "ok", "throttled": True}, "timestamp": TS},
        {"name": "mem", "tags": {"host": "web 1"}, "fields": {"used_mb": 2048, "ratio": 0.5}, "timestamp": TS},
        {"name": "cpu", "tags": {"host": "web 1", "region": "eu"},
         "fields": {"usage": 42.5, "state": "ok", "throttled": True}, "timestamp": TS},
    ]
    assert "cores" in originals[0].fields
    out.close()


def test_file_output_rotation(tmp_path):
    from plugins.outputs.file_output import FileOutputPlugin
    path = tmp_path / "metrics.log"
    out = make(FileOutputPlugin, file_path=str(path), rotation_max_size="100B", rotation_max_archives=3)
    out.write(sample())
    out.write(sample()[:1])                                     # file is over 100 bytes: rotate first
    archives = list(tmp_path.glob("metrics_*.log"))
    assert len(archives) == 1
    assert len(archives[0].read_text().splitlines()) == 2 and len(path.read_text().splitlines()) == 1


ES_HEADERS = {"X-Elastic-Product": "Elasticsearch", "Content-Type": "application/json"}


def test_elasticsearch_output(http_server):
    from plugins.outputs.elasticsearch_output import ElasticsearchOutputPlugin

    def respond(method, path):
        if path.startswith("/_bulk"):
            return 200, ES_HEADERS, json.dumps({"took": 1, "errors": False, "items": []}).encode()
        return 200, ES_HEADERS, json.dumps({"version": {"number": "9.0.0"},
                                            "tagline": "You Know, for Search"}).encode()

    http_server.respond = respond
    out = make(ElasticsearchOutputPlugin, hosts=[http_server.url], index_pattern="tp-%Y.%m.%d",
               username="elastic", password="pw", timeout=5, max_retries=0)
    assert out.client is not None and out.connected
    out.write(sample())
    (bulk,) = [r for r in http_server.requests if r[1].startswith("/_bulk")]
    assert {k.lower(): v for k, v in bulk[2].items()}["authorization"].startswith("Basic ")
    lines = [json.loads(line) for line in bulk[3].decode().splitlines()]
    day = datetime.datetime.fromtimestamp(TS).strftime("tp-%Y.%m.%d")
    assert lines[0] == {"index": {"_index": day}} == lines[2]    # no mapping types since ES 8
    assert lines[1]["metric_name"] == "cpu" and lines[1]["tags"] == {"host": "web 1", "region": "eu"}
    assert lines[1]["fields"] == {"usage": 42.5, "cores": 8, "state": "ok", "throttled": True}
    assert lines[1]["timestamp"] == TS
    assert datetime.datetime.fromisoformat(lines[1]["@timestamp"]).timestamp() == TS   # zone-aware
    assert lines[3]["metric_name"] == "mem"


def test_kafka_output(monkeypatch):
    import plugins.outputs.kafka_output as mod
    created = []

    class FakeProducer:
        def __init__(self, **kwargs):
            self.kwargs, self.sent, self.flushed = kwargs, [], 0
            created.append(self)

        def send(self, topic, value=None, key=None):
            self.sent.append((topic, self.kwargs["key_serializer"](key), self.kwargs["value_serializer"](value)))
            return MagicMock()

        def flush(self, timeout=None):
            self.flushed += 1

        def close(self, timeout=None):
            pass

    monkeypatch.setattr(mod, "KafkaProducer", FakeProducer)
    out = make(mod.KafkaOutputPlugin, bootstrap_servers="localhost:9092", topic="metrics",
               compression_type="gzip")
    (producer,) = created
    assert producer.kwargs["bootstrap_servers"] == "localhost:9092"
    assert producer.kwargs["acks"] == 1                         # kafka-python wants 0, 1 or 'all', not '1'
    assert make(mod.KafkaOutputPlugin, bootstrap_servers="b:9092", topic="t", acks="all").producer.kwargs[
        "acks"] == "all"
    out.write(sample())
    assert producer.flushed == 1
    assert [(t, k) for t, k, _ in producer.sent] == [("metrics", b"cpu"), ("metrics", b"mem")]
    assert json.loads(producer.sent[0][2]) == {
        "name": "cpu", "tags": {"host": "web 1", "region": "eu"},
        "fields": {"usage": 42.5, "cores": 8, "state": "ok", "throttled": True}, "timestamp": TS}
    out.close()


def _publish_and_check(out, broker):
    assert wait_for(lambda: out.connected), "never connected to the broker"
    out.write(sample())
    assert wait_for(lambda: len(broker.published) == 2)
    assert [topic for topic, _ in broker.published] == ["telegrafpy/metrics"] * 2
    assert json.loads(broker.published[0][1]) == {
        "name": "cpu", "tags": {"host": "web 1", "region": "eu"},
        "fields": {"usage": 42.5, "cores": 8, "state": "ok", "throttled": True}, "timestamp": TS}


def test_mqtt_output():
    from plugins.outputs.mqtt_output import MQTTOutputPlugin
    broker = MiniBroker()
    out = make(MQTTOutputPlugin, broker="127.0.0.1", port=broker.port, topic="telegrafpy/metrics")
    try:
        _publish_and_check(out, broker)
    finally:
        out.client.loop_stop()
        broker.close()


def test_mqtt_output_connects_later():
    from plugins.outputs.mqtt_output import MQTTOutputPlugin
    port = free_port()
    out = make(MQTTOutputPlugin, broker="127.0.0.1", port=port, topic="telegrafpy/metrics")   # broker down
    with pytest.raises(WriteError):
        out.write(sample())
    broker = MiniBroker(port)
    try:
        _publish_and_check(out, broker)
    finally:
        out.client.loop_stop()
        broker.close()
