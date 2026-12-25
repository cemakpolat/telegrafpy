"""Filters the agent applies for every plugin, what /health and /metrics say about failing
plugins, and the login and TLS settings."""
import asyncio
import shutil
import ssl
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import MagicMock, patch

import pytest

from agent import TelegrafPyV2
from base import InputPlugin, Metric, OutputPlugin, Processor, ReadError
from core.plugin_manager import PluginManager


# ------------------------------------------------------------------ filters

def batch():
    return [Metric("site1_cpu", {"h": "a"}, {"used": 1, "secret": 2}), Metric("ram", {"h": "b"}, {"secret": 3})]


def filtered(plugin, method, **config):
    TelegrafPyV2("unused.toml")._apply_common_config(plugin, config, method)
    return plugin


def content(metrics):
    return [(m.name, m.fields) for m in metrics]


class Source(InputPlugin):
    def __init__(self, result):
        self.result = result

    def gather(self):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class AsyncSource(Source):
    async def gather(self):
        return Source.gather(self)


FILTERS = pytest.mark.parametrize("config, expected", [
    ({"fielddrop": ["secret"]}, [("site1_cpu", {"used": 1})]),
    ({"fieldpass": ["used"]}, [("site1_cpu", {"used": 1})]),
    ({"namespace": "site1"}, [("site1_cpu", {"used": 1, "secret": 2})]),
    ({"namepass": ["r*"], "fielddrop": ["used"]}, [("ram", {"secret": 3})]),
])


@FILTERS
def test_filters_on_inputs(config, expected):
    assert content(filtered(Source(batch()), "gather", **config).gather()) == expected
    assert content(asyncio.run(filtered(AsyncSource(batch()), "gather", **config).gather())) == expected
    for source, read in ((Source, lambda p: p.gather()), (AsyncSource, lambda p: asyncio.run(p.gather()))):
        with pytest.raises(ReadError) as failure:  # what was read before a failure is filtered as well
            read(filtered(source(ReadError("partly", batch())), "gather", **config))
        assert content(failure.value.metrics) == expected
        assert read(filtered(source(None), "gather", **config)) is None  # "nothing tried" stays that


@FILTERS
def test_filters_on_outputs(config, expected):
    class Store(OutputPlugin):
        def write(self, metrics):
            self.got = content(metrics)

    out = filtered(Store(), "write", **config)
    out.write(batch())
    assert out.got == expected


def test_filters_on_processors():
    class Tag(Processor):
        def process(self, metrics):
            for m in metrics:
                m.tags = {**m.tags, "seen": "1"}
            if any(m.name == "boom" for m in metrics):
                raise ValueError
            return metrics

    metrics = filtered(Tag(), "process", namespace="site1", fielddrop=["secret"]).process(batch())
    assert [(m.name, m.fields, "seen" in m.tags) for m in metrics] == [
        ("site1_cpu", {"used": 1}, True), ("ram", {"secret": 3}, False)]
    original = [Metric("boom", {}, {"used": 1, "secret": 2})]
    with pytest.raises(ValueError):
        filtered(Tag(), "process", fielddrop=["secret"]).process(original)
    assert original[0].fields == {"used": 1, "secret": 2}  # the batch goes on as it was


def test_aggregator_leaves_the_fields_in_the_originals():
    from plugins.aggregators.basicstats import BasicStatsAggregator
    aggregator = filtered(BasicStatsAggregator(period=60, drop_original=False, fielddrop=["secret"]),
                          "process_metrics", fielddrop=["secret"])
    assert content(aggregator.process_metrics(batch())) == content(batch())


def test_kubernetes_keeps_its_own_namespace():
    from plugins.inputs.kubernetes_input import KubernetesInput
    with patch.object(KubernetesInput, "_initialize_clients"):
        plugin = KubernetesInput(namespace="prod")
    plugin.gather = lambda: [Metric("kubernetes_pod", {}, {"n": 1})]
    assert len(filtered(plugin, "gather", namespace="prod").gather()) == 1


# ------------------------------------------------------------------ health

def test_health_and_metrics_show_failing_plugins(tmp_path):
    pytest.importorskip("fastapi")
    from extensions.agentic.observability.health import HealthChecker
    from extensions.agentic.observation.v2_adapter import V2PluginManagerAdapter
    from extensions.web.routes.health import component_health
    from extensions.web.routes.metrics import prometheus_text

    config = tmp_path / "c.toml"
    config.write_text(f'''[global]
interval = 60
[buffer]
flush_interval = 60
[output_manager]
retry_attempts = 1
retry_delay = 0
[inputs.ram]
[inputs.redis]
host = "127.0.0.1"
port = 1
[outputs.file]
path = "{tmp_path.as_posix()}/out"
[outputs.http]
url = "http://127.0.0.1:1/"
retries = 1
''')

    async def main():
        agent = TelegrafPyV2(str(config))
        assert agent.load_config() and agent.initialize_components()
        agent.running = True
        assert agent.failing_plugins() == ["input_redis"]  # could not even start
        for _ in range(2):
            await agent._send_metrics_to_outputs([Metric("m", {}, {"n": 1})])
        assert agent.failing_plugins() == ["input_redis"]
        for _ in range(4):
            await agent._send_metrics_to_outputs([Metric("m", {}, {"n": 1})])
        health, text = component_health(agent), prometheus_text(agent)
        assert agent.failing_plugins() == ["input_redis", "output_http"]
        assert health["plugins"]["healthy"] is False and health["plugins"]["error"] == 2
        assert health["outputs"]["healthy"] is False  # although the file output works

        # The /health of the agentic extension, which Kubernetes uses
        ext = MagicMock()
        ext.observer._plugin_manager = V2PluginManagerAdapter(agent)
        ext.observer._history = [MagicMock(timestamp=time.time())]
        ext.episodic_memory.list_open.return_value = []
        result = HealthChecker(ext).check()
        assert result["status"] == "degraded" and result["checks"]["plugins"]["failing"] == 2
        agent.failing_plugins = lambda: []
        assert HealthChecker(ext).check()["status"] == "healthy"
        await agent.stop()
        return text

    lines = asyncio.run(main()).splitlines()
    assert 'telegrafpy_plugin_errors_total{plugin="output_file"} 0' in lines
    assert 'telegrafpy_plugin_errors_total{plugin="output_http"} 5' in lines  # then the breaker opened
    assert "telegrafpy_errors_total 5" in lines
    assert 'telegrafpy_output_metrics_waiting{output="output_http"} 6' in lines
    assert 'telegrafpy_output_metrics_dropped_total{output="output_http"} 0' in lines


def test_plugin_without_a_constructor():
    class Plain(InputPlugin):
        def gather(self):
            return []
    assert isinstance(PluginManager()._create_plugin_instance(Plain, {"interval": 1, "typo": 2}), Plain)


# ------------------------------------------------------------------ logins and TLS

@pytest.fixture(scope="module")
def cert(tmp_path_factory):
    """(certificate, key) for localhost, signed by itself"""
    if not shutil.which("openssl"):
        pytest.skip("needs openssl")
    d = tmp_path_factory.mktemp("cert")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
                    "-keyout", d / "key.pem", "-out", d / "cert.pem"], check=True, capture_output=True)
    return str(d / "cert.pem"), str(d / "key.pem")


def test_tls_settings(cert):
    from plugins.tls import redis_tls, tls_context
    assert tls_context() is None and tls_context(tls_insecure=True) is None and redis_tls() == {}
    assert tls_context(tls=True).verify_mode is ssl.CERT_REQUIRED and tls_context(tls=True).check_hostname
    assert tls_context(tls_ca_cert=cert[0], tls_cert=cert[0], tls_key=cert[1]).verify_mode is ssl.CERT_REQUIRED
    assert tls_context(tls=True, tls_insecure=True).verify_mode is ssl.CERT_NONE


def test_victoriametrics_login_over_https(cert):
    from plugins.outputs.victoriametrics_output import VictoriaMetricsOutput
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            seen.append(self.headers["Authorization"])
            self.do_GET()

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(*cert)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"https://localhost:{server.server_port}"
    try:
        metric = [Metric("m", {}, {"n": 1})]
        VictoriaMetricsOutput(url, username="u", password="p", tls_ca_cert=cert[0]).write(metric)
        VictoriaMetricsOutput(url, bearer_token="t", tls_insecure=True).write(metric)
        with pytest.raises(Exception, match="(?i)certificate"):
            VictoriaMetricsOutput(url, max_retries=1).write(metric)
    finally:
        server.shutdown()
        server.server_close()
    assert seen == ["Basic dTpw", "Bearer t"]


@pytest.mark.skipif(not shutil.which("redis-server"), reason="needs redis-server")
def test_redis_login_over_tls(cert, tmp_path):
    import redis
    from tests.test_network_inputs import free_port
    from plugins.inputs.redis_input import RedisInputPlugin
    from plugins.outputs.redis_output import RedisOutputPlugin
    port = free_port()
    server = subprocess.Popen(["redis-server", "--port", "0", "--tls-port", str(port), "--tls-cert-file", cert[0],
                               "--tls-key-file", cert[1], "--tls-auth-clients", "no", "--save", "", "--dir", str(tmp_path),
                               "--user", "agent", "on", ">pw", "~*", "&*", "+@all"], stdout=subprocess.PIPE, text=True)
    try:
        for line in server.stdout:
            if "Ready to accept" in line:
                break
        else:
            pytest.skip("this redis-server has no TLS")
        login = {"username": "agent", "password": "pw", "tls_ca_cert": cert[0]}
        RedisOutputPlugin("localhost", port, use_streams=False, **login).write([Metric("m", {}, {"n": 1})])
        assert any(m.name == "redis_key" for m in RedisInputPlugin("localhost", port, **login).gather())
        for wrong in ({**login, "password": "x"}, {**login, "tls_ca_cert": None}, {**login, "tls_ca_cert": None, "tls": True}):
            with pytest.raises(redis.RedisError):
                RedisInputPlugin("localhost", port, **wrong)
    finally:
        server.kill()
        server.wait()


@pytest.mark.parametrize("settings, expected", [
    ({}, {}),
    ({"tls": True}, {"sslmode": "verify-full", "sslrootcert": "system"}),
    ({"tls_ca_cert": "ca.pem"}, {"sslmode": "verify-full", "sslrootcert": "ca.pem"}),
    ({"tls": True, "tls_insecure": True}, {"sslmode": "require", "sslrootcert": None}),
])
def test_timescaledb_tls(settings, expected):
    pytest.importorskip("psycopg2")
    from plugins.outputs import timescaledb_output
    with patch.object(timescaledb_output, "SimpleConnectionPool") as pool:
        timescaledb_output.TimescaleDBOutput(**settings)
    used = {k: v for k, v in pool.call_args.kwargs.items() if k in ("sslmode", "sslrootcert")}
    assert used == expected


def test_mqtt_output_login(cert):
    from plugins.outputs.mqtt_output import MQTTOutputPlugin
    with patch("plugins.outputs.mqtt_output.mqtt.Client") as client:
        MQTTOutputPlugin("b", 8883, "t", username="u", password="p", tls_ca_cert=cert[0])
        client.return_value.username_pw_set.assert_called_once_with("u", "p")
        assert isinstance(client.return_value.tls_set_context.call_args.args[0], ssl.SSLContext)
        client.return_value.reset_mock()
        MQTTOutputPlugin("b", 1883, "t")
        client.return_value.username_pw_set.assert_not_called()
        client.return_value.tls_set_context.assert_not_called()


def test_mysql_address_with_scheme():
    from plugins.inputs.database_input import DatabaseInput
    parse = DatabaseInput._parse_mysql_connection_string
    expected = {"host": "db", "port": 3307, "user": "u", "password": "p", "database": "d"}
    assert parse(None, "mysql://u:p@db:3307/d") == parse(None, "u:p@db:3307/d") == expected


def test_amqp_tls(cert):
    pytest.importorskip("pika")
    from tests.test_network_inputs import free_port
    from plugins.inputs.amqp_input import AMQPInputPlugin
    port = free_port()
    assert AMQPInputPlugin("q", "localhost", port).connection_params.ssl_options is None
    params = AMQPInputPlugin("q", "localhost", port, username="u", password="p", tls_ca_cert=cert[0]).connection_params
    assert params.ssl_options.server_hostname == "localhost" and params.credentials.username == "u"
    assert params.ssl_options.context.verify_mode is ssl.CERT_REQUIRED
    params = AMQPInputPlugin("q", "localhost", port, tls=True, tls_insecure=True).connection_params
    assert params.ssl_options.context.verify_mode is ssl.CERT_NONE
