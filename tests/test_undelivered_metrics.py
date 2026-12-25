"""An output that cannot deliver says so, and the output manager sends the metrics later:
none lost, none twice."""
import asyncio
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock, patch

import pytest

from base import Metric, OutputPlugin, WriteError, write_in_batches
from core.output_manager import AsyncOutputManager


def series(*numbers):
    return [Metric("m", {"host": "a"}, {"n": n}, 1700000000 + n) for n in numbers]


# ------------------------------------------------------------------ the output manager

class Server(OutputPlugin):
    """Fails while `error` is set; with `accepts`, delivers only that many metrics"""

    def __init__(self, error=None, accepts=0):
        self.error, self.accepts, self.got, self.calls = error, accepts, [], 0

    def write(self, metrics):
        self.calls += 1
        if self.error is None:
            self.got += [m.fields["n"] for m in metrics]
        elif self.accepts:
            self.got += [m.fields["n"] for m in metrics[:self.accepts]]
            raise WriteError("partly", metrics[self.accepts:])
        else:
            raise self.error


def managed(scenario, server, **settings):
    async def main():
        manager = AsyncOutputManager([server], retry_delay=0, **settings)
        try:
            return await scenario(manager, next(iter(manager.output_stats)))
        finally:
            await manager.close()
    return asyncio.run(main())


def details(manager, name):
    d = manager.get_performance_metrics()["output_details"][name]
    return d["metrics_delivered"], d["metrics_waiting"], d["metrics_dropped"]


def test_outage_is_bridged_even_with_an_open_circuit_breaker():
    server = Server(ConnectionError("down"))

    async def scenario(manager, name):
        for n in range(8):  # the breaker opens after 5 failures
            results = await manager.write_metrics(series(n))
            assert results in ({name: False}, {})
        assert manager.output_stats[name].last_error_message == "down"
        assert details(manager, name) == (0, 8, 0)
        calls = server.calls
        await manager.write_metrics(series(8))
        assert server.calls == calls  # breaker open: server left alone, metric kept
        server.error = None
        manager.enable_output(name)
        assert await manager.write_metrics(series(9)) == {name: True}
        assert details(manager, name) == (10, 0, 0)

    managed(scenario, server, retry_attempts=1)
    assert server.got == list(range(10))


def test_only_what_is_missing_is_sent_again():
    server = Server(ConnectionError("down"), accepts=2)

    async def scenario(manager, name):
        assert await manager.write_metrics(series(*range(7))) == {name: False}
        assert details(manager, name) == (4, 3, 0)
        server.error = None
        await manager.write_metrics(series(7))

    managed(scenario, server, retry_attempts=2)
    assert server.got == list(range(8))


def test_limit_drops_the_oldest():
    server = Server(ConnectionError("down"))

    async def scenario(manager, name):
        for n in range(0, 20, 2):
            await manager.write_metrics(series(n, n + 1))
        assert details(manager, name) == (0, 5, 15)
        server.error = None
        manager.enable_output(name)
        await manager.write_metrics(series(20))

    managed(scenario, server, retry_attempts=1, metric_buffer_limit=5)
    assert server.got == [15, 16, 17, 18, 19, 20]


@pytest.mark.parametrize("batched", [False, True])
def test_data_the_plugin_cannot_handle_does_not_block_later_metrics(batched):
    class Picky(Server):
        def send(self, metrics):
            if any(m.fields["n"] == 0 for m in metrics):
                raise TypeError("cannot handle 0")
            self.got += [m.fields["n"] for m in metrics]
            return len(metrics)

        def write(self, metrics):
            write_in_batches(metrics, 10, self.send) if batched else self.send(metrics)

    server = Picky()

    async def scenario(manager, name):
        assert await manager.write_metrics(series(0)) == {name: False}
        assert await manager.write_metrics(series(1)) == {name: True}
        assert details(manager, name) == (1, 0, 1)

    managed(scenario, server, retry_attempts=2)
    assert server.got == [1]


def test_shutdown_tries_once_more():
    server = Server(ConnectionError("down"))

    async def scenario(manager, name):
        await manager.write_metrics(series(1, 2))
        server.error = None

    managed(scenario, server, retry_attempts=1)
    assert server.got == [1, 2]


def test_disabled_output_collects_nothing():
    server = Server()

    async def scenario(manager, name):
        manager.disable_output(name)
        await manager.write_metrics(series(1))
        manager.enable_output(name)
        await manager.write_metrics(series(2))

    managed(scenario, server)
    assert server.got == [2]


def test_large_backlog_goes_out_in_chunks_and_in_order(monkeypatch):
    monkeypatch.setattr(AsyncOutputManager, "MAX_MERGED_METRICS", 10)
    server = Server(ConnectionError("down"))

    async def scenario(manager, name):
        await manager.write_metrics(series(*range(35)))
        server.error, server.calls = None, 0
        await manager.write_metrics(series(35))
        assert server.calls == 4

    managed(scenario, server, retry_attempts=1)
    assert server.got == list(range(36))


# ------------------------------------------------------------------ the plugins

@pytest.fixture
def web():
    """An HTTP server; web.status is what POST answers, web.bodies what it accepted"""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.reply(200, b"{}")

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            status = server.status.pop(0) if isinstance(server.status, list) else server.status
            if status < 300:
                server.bodies.append(body)
            self.reply(status, b"answer")

        def reply(self, status, body):
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.status, server.bodies = 200, []
    server.url = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def http(url, **kw):
    from plugins.outputs.http_output import HTTPOutputPlugin
    return HTTPOutputPlugin(url, retries=1, timeout=2, **kw)


def victoria(url, **kw):
    from plugins.outputs.victoriametrics_output import VictoriaMetricsOutput
    return VictoriaMetricsOutput(url, max_retries=1, timeout_secs=2, **kw)


def platform(name):
    def create(url, **kw):
        from plugins.outputs.observability_output import ObservabilityOutput
        return ObservabilityOutput(platform=name, api_key="k", api_host=url, max_retries=1, timeout_secs=2, **kw)
    create.__name__ = name
    return create


HTTP_OUTPUTS = pytest.mark.parametrize(
    "create", [http, victoria, platform("datadog"), platform("splunk"), platform("newrelic")],
    ids=lambda c: c.__name__)


@HTTP_OUTPUTS
def test_http_outputs_raise_unless_delivered_or_refused_for_good(create, web):
    out = create(web.url)
    for status in (500, 503, 429, 401, 404):
        web.status = status
        with pytest.raises(WriteError, match=str(status)):
            out.write(series(1))
    for status in (400, 413, 422):
        web.status = status
        out.write(series(1))  # sending it again cannot help: logged and skipped
    assert web.bodies == []
    web.status = 200
    out.write(series(1))
    assert len(web.bodies) == 1  # and nothing of the failed writes was kept


@HTTP_OUTPUTS
def test_http_outputs_name_what_is_missing(create, web):
    out = create(web.url, batch_size=2)
    web.status = [200, 500]
    with pytest.raises(WriteError) as failure:
        out.write(series(*range(6)))
    assert [m.fields["n"] for m in failure.value.undelivered] == [2, 3, 4, 5]


@HTTP_OUTPUTS
def test_http_outputs_raise_when_the_server_is_gone(create, web):
    out = create(web.url)
    web.shutdown()
    web.server_close()
    with pytest.raises(WriteError):
        out.write(series(1))


@HTTP_OUTPUTS
def test_nan_does_not_fail_the_batch(create, web):
    create(web.url).write(series(1) + [Metric("bad", {}, {"n": float("nan")})] + series(2))
    assert len(web.bodies) == 1 and web.bodies[0].count(b"17000000") >= 2


def test_graphite_raises_and_recovers():
    from plugins.outputs.graphite_output import GraphiteOutputPlugin
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    out = GraphiteOutputPlugin("127.0.0.1", port, max_retries=1, timeout=1)
    with pytest.raises(WriteError, match="not reachable"):
        out.write(series(1))
    with socket.create_server(("127.0.0.1", port)) as server:
        out.write(series(2))
        connection, _ = server.accept()
        assert connection.recv(100) == b"m.n;host=a 2 1700000002\n"
        connection.close()
    out.close()


def test_elasticsearch_retries_only_what_can_succeed():
    from elasticsearch import ApiError
    from plugins.outputs.elasticsearch_output import ElasticsearchOutputPlugin
    with patch("plugins.outputs.elasticsearch_output.Elasticsearch") as factory:
        out = ElasticsearchOutputPlugin(["http://x"])
    bulk = factory.return_value.bulk
    error = {"type": "x"}
    bulk.return_value = {"errors": True, "items": [
        {"index": {"status": 201}}, {"index": {"status": 429, "error": error}},
        {"index": {"status": 400, "error": error}}, {"index": {"status": 503, "error": error}}]}
    with pytest.raises(WriteError) as failure:
        out.write(series(0, 1, 2, 3))
    assert [m.fields["n"] for m in failure.value.undelivered] == [1, 3]

    bulk.return_value = {"errors": True, "items": [{"index": {"status": 400, "error": error}}]}
    out.write(series(0))
    for status, raises in ((400, False), (401, True), (503, True)):
        bulk.side_effect = ApiError("no", MagicMock(status=status), {})
        if raises:
            with pytest.raises(ApiError):
                out.write(series(0))
        else:
            out.write(series(0))
    bulk.side_effect = ConnectionError("gone")
    with pytest.raises(ConnectionError):
        out.write(series(0))


def test_mqtt_raises_without_a_connection():
    import paho.mqtt.client as mqtt
    from plugins.outputs.mqtt_output import MQTTOutputPlugin
    with patch("plugins.outputs.mqtt_output.mqtt.Client"):
        out = MQTTOutputPlugin("h", 1883, "t")
    with pytest.raises(WriteError, match="not connected"):
        out.write(series(1))
    out.connected = True
    out.client.publish.side_effect = [MagicMock(rc=mqtt.MQTT_ERR_SUCCESS), MagicMock(rc=mqtt.MQTT_ERR_NO_CONN)]
    with pytest.raises(WriteError) as failure:
        out.write(series(1, 2, 3))
    assert [m.fields["n"] for m in failure.value.undelivered] == [2, 3]
    out.close()
    out.client.loop_stop.assert_called_once()


def s3():
    from botocore.exceptions import EndpointConnectionError
    from plugins.outputs.s3_output import S3OutputPlugin
    with patch("plugins.outputs.s3_output.boto3.client"):
        out = S3OutputPlugin("b", batch_size=2, max_retries=1)
    return out, out.client.put_object, EndpointConnectionError(endpoint_url="x")


def cloud():
    from plugins.outputs.cloud_storage_output import CloudStorageOutput
    with patch("plugins.outputs.cloud_storage_output.boto3"), \
            patch("plugins.outputs.cloud_storage_output.S3_AVAILABLE", True):
        out = CloudStorageOutput(bucket="b", batch_size=2)
    return out, out.client.put_object, ConnectionError("gone")


def slack():
    import requests
    from plugins.outputs.slack_output import SlackOutputPlugin
    out = SlackOutputPlugin("https://hooks.slack.com/services/T/B/X", batch_size=2, rate_limit=1000, max_retries=1)
    out.session = MagicMock()
    out.session.post.return_value.status_code = 200
    return out, out.session.post, requests.ConnectionError("gone")


@pytest.mark.parametrize("create", [s3, cloud, slack])
def test_collecting_outputs_hand_back_a_failed_batch(create):
    out, send, error = create()
    out.write(series(1))
    assert not send.called  # still collecting
    send.side_effect = error
    with pytest.raises(WriteError) as failure:
        out.write(series(2, 3))
    assert [m.fields["n"] for m in failure.value.undelivered] == [1, 2]
    assert [m.fields["n"] for m in out.metric_buffer] == [3]  # each metric is in one place only
    out.close()  # a failing last upload is logged, not raised


def test_file_output_raises_when_it_cannot_write(tmp_path):
    from plugins.outputs.file_output import FileOutputPlugin
    out = FileOutputPlugin(path=str(tmp_path / "f"))
    out.file_path = str(tmp_path)  # a directory
    with pytest.raises(OSError):
        out.write(series(1))


def test_whole_outage_through_a_real_plugin(web):
    """HTTP output, server failing in the middle: every metric arrives exactly once"""
    out = http(web.url, batch_size=3)

    async def scenario(manager, name):
        for n in range(12):
            web.status = 503 if 3 <= n < 7 else 200
            if n == 9:
                web.status = [200, 503] + [200] * 20  # fails between two requests of one write
            await manager.write_metrics(series(*range(n * 5, n * 5 + 5)))

    managed(scenario, out, retry_attempts=1)
    assert sorted(m["fields"]["n"] for body in web.bodies for m in json.loads(body)) == list(range(60))


# ------------------------------------------------------------------ undelivered_path

def test_undelivered_metrics_survive_a_restart(tmp_path):
    import datetime
    from decimal import Decimal
    folder = tmp_path / "new" / "folder"
    values = Metric("m", {"host": "ä"}, {"n": 1, "d": Decimal("1.5"), "t": datetime.date(2026, 1, 2), "b": True}, 1700000001)

    async def outage(manager, name):
        await manager.write_metrics([values])
        await manager.write_metrics(series(2))
    managed(outage, Server(ConnectionError("down")), retry_attempts=1, undelivered_path=str(folder))
    file, = folder.iterdir()

    received = []

    class Recorder(Server):
        def write(self, metrics):
            super().write(metrics)
            received.extend(metrics)
    Recorder.__name__ = "Server"  # the file belongs to the output's name

    async def restart(manager, name):
        assert details(manager, name) == (0, 2, 0) and file.exists()
        await manager.write_metrics(series(3))
        assert not file.exists()  # delivered: must not be sent again
    server = Recorder()
    managed(restart, server, undelivered_path=str(folder))
    assert server.got == [1, 2, 3] and not list(folder.iterdir())
    assert received[0].fields == {"n": 1, "d": 1.5, "t": "2026-01-02", "b": True}
    assert (received[0].tags, received[0].timestamp) == ({"host": "ä"}, 1700000001)


def test_saved_before_a_slow_shutdown_is_killed(tmp_path):
    """A write that hangs: what it is sending and what waits behind it are in the file at once"""
    hang = threading.Event()

    class Hanging(Server):
        def write(self, metrics):
            hang.wait(5)

    async def scenario(manager, name):
        writes = [asyncio.create_task(manager.write_metrics(series(n))) for n in (1, 2)]
        await asyncio.sleep(0.05)
        manager.save_undelivered()
        file, = tmp_path.iterdir()
        assert [json.loads(line)[2] for line in file.read_text().splitlines()] == [{"n": 1}, {"n": 2}]
        hang.set()
        await asyncio.gather(*writes)
        assert not file.exists()  # delivered after all
    managed(scenario, Hanging(), undelivered_path=str(tmp_path))


def test_removed_output_and_unusable_files(tmp_path, caplog):
    async def removed(manager, name):
        await manager.write_metrics(series(1))
        await manager.remove_output(name)
    managed(removed, Server(ConnectionError("down")), retry_attempts=1, undelivered_path=str(tmp_path))
    file, = tmp_path.iterdir()

    async def nothing(manager, name):
        return details(manager, name)[1]
    server = Server()
    assert managed(nothing, server, undelivered_path=str(tmp_path)) == 1
    assert server.got == [1] and not file.exists()  # the last attempt at shutdown delivered it

    file.write_text("not json\n")
    assert managed(nothing, Server(), undelivered_path=str(tmp_path)) == 0
    aside, = tmp_path.iterdir()  # kept, but not where the next save would overwrite it
    assert aside != file and aside.read_text() == "not json\n"
    assert "cannot read the saved metrics" in caplog.text
    file.write_text("")
    managed(nothing, Server(), undelivered_path=str(file))  # a file instead of a folder
    assert "undelivered_path" in caplog.text and "cannot be used" in caplog.text


def test_undelivered_metrics_are_saved_during_the_outage(tmp_path):
    """So that a crash, where nothing gets to save them, loses only the last seconds"""
    def saved():
        return [json.loads(line)[2]["n"] for file in tmp_path.iterdir() for line in file.read_text().splitlines()]
    server = Server(ConnectionError("down"))

    async def scenario(manager, name):
        await manager.write_metrics(series(1))
        assert saved() == [1]
        await manager.write_metrics(series(2))
        assert saved() == [1]  # not at every write
        manager.SAVE_INTERVAL = 0
        await manager.write_metrics(series(3))
        assert saved() == [1, 2, 3]
        server.error = None
        await manager.write_metrics(series(4))
        assert server.got == [1, 2, 3, 4] and not list(tmp_path.iterdir())
    managed(scenario, server, retry_attempts=1, undelivered_path=str(tmp_path))


class Collector(Server):
    """Uploads three metrics at a time, like the S3 output"""

    def __init__(self, error=None):
        super().__init__(error)
        self.metric_buffer = []

    def write(self, metrics):
        self.metric_buffer += metrics
        if len(self.metric_buffer) >= 3:
            self.flush()

    def flush(self):
        super().write(self.metric_buffer)
        self.metric_buffer = []


def test_collected_metrics_are_not_lost_when_the_output_closes(tmp_path):
    async def collect(manager, name):
        await manager.write_metrics(series(1, 2))
    working, down = Collector(), Collector(ConnectionError("down"))
    managed(collect, working, undelivered_path=str(tmp_path))
    assert working.got == [1, 2] and not list(tmp_path.iterdir())
    managed(collect, down, undelivered_path=str(tmp_path))
    assert down.metric_buffer == []  # taken over, so that its close() does not send them as well

    async def restart(manager, name):
        await manager.write_metrics(series(3))
    after = Collector()
    managed(restart, after, undelivered_path=str(tmp_path))
    assert after.got == [1, 2, 3] and not list(tmp_path.iterdir())


def test_collected_metrics_go_to_the_replacement():
    old, new = Collector(ConnectionError("down")), Collector()

    async def scenario(manager, name):
        await manager.write_metrics(series(1, 2))

        async def swap():
            return new
        await manager.replace_output(name, swap)
        await manager.write_metrics(series(3))
    managed(scenario, old)
    assert new.got == [1, 2, 3]
