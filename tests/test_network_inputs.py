"""SNMP, CoAP, AMQP, Redis and Kubernetes inputs, plus secret backends. SNMP, CoAP and
Redis talk to a real local server; the others use stand-ins."""

import asyncio
import json
import shutil
import socket
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from base import ReadError
from core.secret_manager import AWSSecretsManagerBackend, FileSecretBackend, SecretConfig, SecretManager, encrypt


def free_port(kind=socket.SOCK_STREAM):
    while True:
        with socket.socket(socket.AF_INET, kind) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        if port <= 65535 - 3000:  # aiocoap listens on port + 3000 as well
            return port


def test_snmp_reads_values_from_a_real_agent(caplog):
    pytest.importorskip("pysnmp")
    from pysnmp.carrier.asyncio.dgram import udp
    from pysnmp.entity import config, engine
    from pysnmp.entity.rfc3413 import cmdrsp, context
    from plugins.inputs.snmp_input import SNMPInputPlugin

    async def run():
        port = free_port(socket.SOCK_DGRAM)
        agent = engine.SnmpEngine()
        config.add_transport(agent, udp.DOMAIN_NAME, udp.UdpTransport().open_server_mode(("127.0.0.1", port)))
        config.add_v1_system(agent, "area", "s3cret")
        config.add_vacm_user(agent, 2, "area", "noAuthNoPriv", (1, 3, 6), (1, 3, 6))
        cmdrsp.GetCommandResponder(agent, context.SnmpContext(agent))
        try:
            oids = ["1.3.6.1.2.1.1.3.0", "1.3.6.1.2.1.1.1.0", "1.3.6.1.4.1.99999.1.0"]
            good = await SNMPInputPlugin("127.0.0.1", "s3cret", oids, port, timeout=2, retries=0).gather()
            with pytest.raises(ReadError, match="No SNMP response"):
                await SNMPInputPlugin("127.0.0.1", "wrong", oids, port, timeout=0.3, retries=0).gather()
            return good
        finally:
            agent.close_dispatcher()

    good = asyncio.run(run())
    assert [m.tags["oid"] for m in good] == ["1.3.6.1.2.1.1.3.0", "1.3.6.1.2.1.1.1.0"]
    assert isinstance(good[0].fields["value"], int)  # uptime
    assert isinstance(good[1].fields["value"], str)  # description
    assert "no value for 1.3.6.1.4.1.99999.1.0" in caplog.text
    assert "s3cret" not in str([m.tags for m in good])  # the community is a password


@pytest.mark.skipif(sys.platform == "win32", reason="aiocoap has no server transport on Windows")
def test_coap_reads_json_from_a_real_server():
    aiocoap = pytest.importorskip("aiocoap")
    from aiocoap import resource
    from plugins.inputs.coap_input import CoAPInputPlugin

    class Sensor(resource.Resource):
        async def render_get(self, request):
            return aiocoap.Message(payload=b'{"temp": 21.5}')

    async def run():
        port = free_port(socket.SOCK_DGRAM)
        site = resource.Site()
        site.add_resource(["sensor"], Sensor())
        server = await aiocoap.Context.create_server_context(site, bind=("127.0.0.1", port))
        plugin = CoAPInputPlugin(f"coap://127.0.0.1:{port}/sensor", request_interval=0, timeout=5)
        try:
            return await plugin.gather() + await plugin.gather()
        finally:
            await plugin.context.shutdown()
            await server.shutdown()

    assert [m.fields for m in asyncio.run(run())] == [{"temp": 21.5}] * 2


def test_amqp_drains_the_queue_and_recovers_from_a_broker_that_was_down(monkeypatch):
    pika = pytest.importorskip("pika")
    from plugins.inputs.amqp_input import AMQPInputPlugin

    messages = [b'{"temp": 1}', b"7", b"not json", b'{"temp": 2}']
    acked, tags, up = [], [], []

    class Channel:
        is_closed = False

        def queue_declare(self, **kwargs):
            return SimpleNamespace(method=SimpleNamespace(message_count=len(messages)))

        def basic_qos(self, prefetch_count):
            pass

        def consume(self, queue, inactivity_timeout):
            while messages:
                tags.append(len(tags) + 1)
                yield SimpleNamespace(exchange="e", routing_key="r", delivery_tag=tags[-1]), None, messages.pop(0)

        def cancel(self):
            pass

        def basic_ack(self, tag, multiple):
            assert multiple and tag not in acked  # the broker closes the channel for that
            acked[:] = range(1, tag + 1)

    def connect(params):
        if not up:
            raise pika.exceptions.AMQPConnectionError("down")
        return SimpleNamespace(is_closed=False, channel=Channel)

    monkeypatch.setattr(pika, "BlockingConnection", connect)
    monkeypatch.setattr("plugins.inputs.amqp_input.PREFETCH", 2)  # confirms every message
    plugin = AMQPInputPlugin("q", max_messages=3)
    with pytest.raises(ReadError, match="No connection to AMQP broker"):
        plugin.gather()
    up.append(True)
    first = plugin.gather()
    assert [m.fields for m in first] == [{"temp": 1}, {"value": 7}, {"message": "not json"}]
    assert first[0].tags == first[1].tags  # nothing unique per message in the tags
    assert [m.fields for m in plugin.gather()] == [{"temp": 2}] and len(acked) == 4
    assert plugin.gather() == []


@pytest.mark.skipif(not shutil.which("redis-server"), reason="needs redis-server")
def test_redis_reads_keys_and_info_from_a_real_server(tmp_path):
    redis = pytest.importorskip("redis")
    from plugins.inputs.redis_input import RedisInputPlugin

    port = free_port()
    server = subprocess.Popen(["redis-server", "--port", str(port), "--save", "", "--dir", str(tmp_path)],
                              stdout=subprocess.DEVNULL)
    try:
        client = redis.Redis(port=port)
        for _ in range(100):
            try:
                client.ping()
                break
            except redis.ConnectionError:
                time.sleep(0.05)
        client.set("n", 5)
        client.set("s", "text")
        client.hset("h", mapping={"a": 1, "b": "x"})
        client.rpush("l", 1, 2, 3)
        metrics = RedisInputPlugin("127.0.0.1", port).gather()
        keys = {m.tags["key"]: m.fields for m in metrics if m.name == "redis_key"}
        assert keys == {"n": {"value": 5.0}, "s": {"value_str": "text"},
                        "h": {"hash_a": 1.0, "hash_b_str": "x"}, "l": {"list_length": 3}}
        assert {"redis_server", "redis_memory", "redis_stats", "redis_keyspace"} <= {m.name for m in metrics}
        only = RedisInputPlugin("127.0.0.1", port, pattern="n", gather_info=False).gather()
        assert [m.tags["key"] for m in only] == ["n"]
    finally:
        server.terminate()
        server.wait(5)


@pytest.fixture
def k8s(monkeypatch):
    pytest.importorskip("kubernetes")
    from kubernetes import client as c
    from plugins.inputs.kubernetes_input import KubernetesInput
    monkeypatch.setattr(KubernetesInput, "_initialize_clients", lambda self: None)

    meta = c.V1ObjectMeta(name="web", namespace="prod", labels={"app": "shop", "secret": "x"})
    resources = c.V1ResourceRequirements(requests={"cpu": "250m", "memory": "128Mi"}, limits={"cpu": "1", "memory": "1G"})
    pod = c.V1Pod(metadata=meta, spec=c.V1PodSpec(containers=[c.V1Container(name="app", resources=resources)]),
                  status=c.V1PodStatus(phase="Running", container_statuses=[c.V1ContainerStatus(
                      name="app", image="shop:1", image_id="i", ready=True, restart_count=3,
                      state=c.V1ContainerState(running=c.V1ContainerStateRunning()))]))
    quota = c.V1ResourceQuota(metadata=meta, status=c.V1ResourceQuotaStatus(
        hard={"requests.cpu": "10", "pods": "50"}, used={"requests.cpu": "1500m", "pods": "7"}))
    deployment = c.V1Deployment(metadata=meta, spec=c.V1DeploymentSpec(
        replicas=4, selector=c.V1LabelSelector(), template=c.V1PodTemplateSpec()),
        status=c.V1DeploymentStatus(available_replicas=3))
    service = c.V1Service(metadata=meta, spec=c.V1ServiceSpec(type="ClusterIP", ports=[c.V1ServicePort(port=80)]))
    node = c.V1Node(metadata=c.V1ObjectMeta(name="n1"), status=c.V1NodeStatus(
        capacity={"cpu": "8", "memory": "16Gi", "pods": "110"},
        conditions=[c.V1NodeCondition(type="Ready", status="True")]))
    objects = {"node": node, "pod": pod, "resource_quota": quota, "deployment": deployment, "service": service}
    calls = []

    class Api:
        def __getattr__(self, method):
            def call(*args, **kwargs):
                calls.append((method, args, kwargs))
                if "custom_object" in method:
                    return {"items": [{}, {}]}
                kind = method.replace("list_", "").replace("namespaced_", "").replace("_for_all_namespaces", "")
                return SimpleNamespace(items=[objects[kind]])
            return call

    # The stand-in accepts any method name, so check the names against the real client
    def make(**config):
        plugin = KubernetesInput(**config)
        plugin.core_client = plugin.apps_client = plugin.custom_objects_client = Api()
        metrics = {m.name: m for m in plugin.gather()}
        for method, _, _ in calls:
            assert any(hasattr(api, method) for api in (c.CoreV1Api, c.AppsV1Api, c.CustomObjectsApi)), method
        return metrics, calls
    return make


def test_kubernetes_metrics(k8s):
    metrics, _ = k8s(custom_resources=["example.com/v1/widgets"])
    assert metrics["kubernetes_node"].fields["capacity_memory_bytes"] == 16 * 2**30
    assert metrics["kubernetes_pod"].fields["cpu_requests_cores"] == 0.25
    assert metrics["kubernetes_pod"].tags["label_app"] == "shop" and "label_secret" not in metrics["kubernetes_pod"].tags
    container = metrics["kubernetes_container"].fields
    assert (container["restarts"], container["running"], container["memory_requests_bytes"]) == (3, 1, 128 * 2**20)
    assert metrics["kubernetes_resource_quota"].fields == {
        "hard_requests.cpu": 10, "hard_pods": 50, "used_requests.cpu": 1.5, "used_pods": 7}
    assert metrics["kubernetes_deployment"].fields["health_percentage"] == 75
    assert metrics["kubernetes_custom_resource"].fields == {"count": 2}


def test_kubernetes_reports_what_could_not_be_read(k8s):
    with pytest.raises(ReadError, match="'malformed'") as failure:
        k8s(custom_resources=["malformed", "example.com/v1/widgets"])
    assert {"kubernetes_pod", "kubernetes_custom_resource"} <= {m.name for m in failure.value.metrics}


def test_kubernetes_settings_select_what_is_collected(k8s):
    metrics, calls = k8s(namespace="prod", label_selectors={"app": "shop"}, container_metrics=False,
                         field_selectors={"spec.nodeName": "n1"}, resource_quotas=False, node_metrics=False)
    assert set(metrics) == {"kubernetes_pod", "kubernetes_service", "kubernetes_deployment"}
    assert calls[0] == ("list_namespaced_pod", ("prod",),
                        {"label_selector": "app=shop", "field_selector": "spec.nodeName=n1"})
    assert calls[1][2] == {"label_selector": "app=shop"}


@pytest.mark.parametrize("text,value", [
    ("500m", 0.5), ("2", 2), ("250u", 0.00025), ("128974848000m", 128974848), ("1M", 10**6), ("1k", 1000), ("2Ei", 2**61)])
def test_kubernetes_quantities(text, value):
    from plugins.inputs.kubernetes_input import KubernetesInput
    assert KubernetesInput._parse_quantity(text) == pytest.approx(value)


def test_secret_references_resolve_from_env_and_file(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAFPY_DB", "from-env")
    plain = tmp_path / "secrets.json"
    plain.write_text(json.dumps({"db": "from-file"}))
    manager = SecretManager([SecretConfig("file", {"file_path": str(plain)})])
    config = {"a": "${secret:env:db}", "b": ["${secret:file:db}", 1], "c": "${secret:file:missing}", "d": "plain"}
    assert manager.resolve_config_secrets(config) == {
        "a": "from-env", "b": ["from-file", 1], "c": "${secret:file:missing}", "d": "plain"}

    encoded = tmp_path / "encoded"
    encoded.write_text(encrypt(plain.read_text(), "k"))
    assert FileSecretBackend({"file_path": str(encoded), "encryption_key": "k"}).get_secret("db") == "from-file"
    assert FileSecretBackend({"file_path": str(encoded), "encryption_key": "other"}).get_secret("db") is None


def test_aws_secrets_may_be_plain_text_or_json(monkeypatch):
    boto3 = pytest.importorskip("boto3")
    stored = {"plain": "p@ss", "db": '{"password": "x1"}'}
    client = SimpleNamespace(get_secret_value=lambda SecretId: {"SecretString": stored[SecretId]})
    monkeypatch.setattr(boto3, "Session", lambda **k: SimpleNamespace(client=lambda *a, **k: client))
    backend = AWSSecretsManagerBackend({})
    assert backend.get_secret("plain") == "p@ss"
    assert backend.get_secret("db:password") == "x1"


def test_kafka_input_connects_late_and_reports_failed_reads(monkeypatch):
    kafka_input = pytest.importorskip("plugins.inputs.kafka_input")
    message = SimpleNamespace(topic="t", partition=0, value={"v": 1})
    polls = iter([{}, OSError("broker gone"), {"t-0": [message, SimpleNamespace(value=None)]}])
    state = {"up": False, "created": 0}

    def poll(timeout_ms):
        result = next(polls)
        if isinstance(result, Exception):
            raise result
        return result

    def consumer(*args, **kwargs):
        if not state["up"]:
            raise OSError("no broker")
        state["created"] += 1
        return SimpleNamespace(poll=poll, assignment=set)

    monkeypatch.setattr(kafka_input, "KafkaConsumer", consumer)
    source = kafka_input.KafkaInputPlugin("broker:9092", "t")
    with pytest.raises(ReadError, match="no broker"):
        source.gather()
    state["up"] = True
    assert source.gather() == []
    with pytest.raises(ReadError, match="broker gone"):
        source.gather()
    assert [m.fields for m in source.gather()] == [{"v": 1}]
    assert state["created"] == 1  # the same consumer goes on, so no message is skipped


@pytest.mark.parametrize("settings, expected", [
    ({}, {"security_protocol": "PLAINTEXT"}),
    ({"tls": True}, {"security_protocol": "SSL"}),
    ({"username": "u", "password": "p"}, {
        "security_protocol": "SASL_PLAINTEXT", "sasl_mechanism": "PLAIN",
        "sasl_plain_username": "u", "sasl_plain_password": "p"}),
    ({"username": "u", "password": "p", "sasl_mechanism": "SCRAM-SHA-512", "tls": True}, {
        "security_protocol": "SASL_SSL", "sasl_mechanism": "SCRAM-SHA-512",
        "sasl_plain_username": "u", "sasl_plain_password": "p"}),
])
def test_kafka_login_and_tls_settings_reach_the_client(monkeypatch, settings, expected):
    kafka_input = pytest.importorskip("plugins.inputs.kafka_input")
    from plugins.outputs import kafka_output
    calls = []
    monkeypatch.setattr(kafka_input, "KafkaConsumer", lambda *args, **kwargs: calls.append(kwargs))
    monkeypatch.setattr(kafka_output, "KafkaProducer", lambda **kwargs: calls.append(kwargs))
    kafka_input.KafkaInputPlugin("broker:9093", "t", **settings)
    kafka_output.KafkaOutputPlugin("broker:9093", "t", **settings)
    assert len(calls) == 2
    for call in calls:
        assert (call.pop("ssl_context", None) is not None) == ("tls" in settings)
        assert {k: v for k, v in call.items() if k.startswith(("sasl", "security"))} == expected


def test_kafka_output_connects_late_and_reports_undelivered_metrics(monkeypatch):
    kafka_output = pytest.importorskip("plugins.outputs.kafka_output")
    from base import Metric
    state = {"up": False, "delivered": True}

    def producer(**config):
        if not state["up"]:
            raise kafka_output.KafkaError("no broker")
        future = SimpleNamespace(succeeded=lambda: state["delivered"], exception=None)
        return SimpleNamespace(send=lambda topic, **message: future, flush=lambda timeout: None)

    monkeypatch.setattr(kafka_output, "KafkaProducer", producer)
    output = kafka_output.KafkaOutputPlugin("broker:9092", "t")
    batch = [Metric("cpu", {}, {"v": 1})]
    with pytest.raises(kafka_output.KafkaError):
        output.write(batch)
    state["up"] = True
    output.write(batch)
    state["delivered"] = False
    with pytest.raises(kafka_output.KafkaError, match="1 of 1 metrics not delivered"):
        output.write(batch)


def test_kubernetes_fields_keep_their_type():
    """InfluxDB refuses a field that is an integer in one point and a float in the next"""
    from types import SimpleNamespace as N
    from unittest.mock import MagicMock, patch
    from plugins.inputs.kubernetes_input import KubernetesInput

    def pod(name, resources):
        return N(metadata=N(name=name, namespace="n", labels={}, annotations={}),
                 spec=N(containers=[N(name="c", resources=resources)]),
                 status=N(phase="Running", container_statuses=[], conditions=[]))

    def deployment(name, replicas):
        return N(metadata=N(name=name, namespace="n", labels={}, annotations={}), spec=N(replicas=replicas),
                 status=N(available_replicas=replicas, ready_replicas=0, updated_replicas=0, unavailable_replicas=0))
    amounts = {"cpu": "250m", "memory": "1Mi"}
    with patch.object(KubernetesInput, "_initialize_clients"):
        plugin = KubernetesInput()
    plugin.core_client, plugin.apps_client = MagicMock(), MagicMock()
    plugin.core_client.list_pod_for_all_namespaces.return_value.items = [
        pod("a", N(requests=amounts, limits=amounts)), pod("b", None)]
    plugin.apps_client.list_deployment_for_all_namespaces.return_value.items = [deployment("a", 3), deployment("b", 0)]
    for read in (plugin._collect_pod_metrics, plugin._collect_deployment_metrics):
        first, second = [{name: type(value) for name, value in m.fields.items()} for m in read()]
        assert first == second
