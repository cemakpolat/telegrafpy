"""Plugins against real services. Skipped unless the address is given, e.g.

docker run -d -p 5672:5672 rabbitmq:4-alpine
TEST_AMQP=localhost:5672 pytest tests/test_live_services.py

TEST_AMQP, TEST_KAFKA: host:port. TEST_POSTGRES: host:port of a TimescaleDB, user postgres,
password pw. TEST_INFLUXDB: host:port, 1.x or 2.x with database or bucket "metrics", password or
token "admin-token" of user admin. If Docker opens ports on IPv4 only, use 127.0.0.1: localhost can mean IPv6."""

import os
import time
import uuid

import pytest

from base import Metric, ReadError


def address(variable):
    if variable not in os.environ:
        pytest.skip(f"set {variable} to run")
    host, port = os.environ[variable].split(":")
    return host, int(port)


def gather_until(plugin, count, timeout=30):
    metrics, deadline = [], time.monotonic() + timeout
    while len(metrics) < count and time.monotonic() < deadline:
        metrics += plugin.gather()
    return metrics


def test_amqp_input():
    host, port = address("TEST_AMQP")
    import pika
    from plugins.inputs.amqp_input import AMQPInputPlugin

    plugin = AMQPInputPlugin(f"q{uuid.uuid4().hex}", host, port)
    connection = pika.BlockingConnection(pika.ConnectionParameters(host, port))
    channel = connection.channel()
    for i in range(50):
        channel.basic_publish("", plugin.queue, b'{"n": %d}' % i)
    connection.close()
    assert [m.fields["n"] for m in gather_until(plugin, 50)] == list(range(50))
    plugin.connection.close()  # as after a broker restart or missed heartbeats
    assert plugin.gather() == [] and plugin.connection.is_open


def test_kafka_output_to_kafka_input():
    host, port = address("TEST_KAFKA")
    from plugins.inputs.kafka_input import KafkaInputPlugin
    from plugins.outputs.kafka_output import KafkaOutputPlugin

    topic = f"t{uuid.uuid4().hex}"
    output = KafkaOutputPlugin(f"{host}:{port}", topic, acks="all", compression_type="gzip")
    output.write([Metric("first", {}, {"v": 0})])  # creates the topic
    source = KafkaInputPlugin(f"{host}:{port}", topic, group_id=topic)
    deadline = time.monotonic() + 30
    while not source.consumer.assignment() and time.monotonic() < deadline:
        source.gather()
    source.gather()  # sets the starting position ("latest")
    output.write([Metric("cpu", {"host": "a"}, {"v": i}, 1700000000) for i in range(20)])
    received = gather_until(source, 20)
    assert sorted(m.fields["fields"]["v"] for m in received) == list(range(20))
    assert received[0].fields["tags"] == {"host": "a"}
    output.close()


def test_timescaledb_output_and_database_input():
    host, port = address("TEST_POSTGRES")
    pytest.importorskip("psycopg2")
    from plugins.inputs.database_input import DatabaseInput
    from plugins.outputs.timescaledb_output import TimescaleDBOutput

    table = f"m{uuid.uuid4().hex}"
    output = TimescaleDBOutput(host, port, "postgres", "postgres", "pw", table_name=table)
    assert output.write([Metric("cpu", {"host": "a"}, {"load": 1.5, "n": i}, 1700000000 + i) for i in range(250)]) == 500
    with pytest.raises(ReadError, match="broken") as error:
        DatabaseInput(f"postgresql://postgres:pw@{host}:{port}/postgres", queries=[
            {"name": "check", "query": f"SELECT metric_name, tags->>'host' AS host, count(*) AS n, sum(value) AS total "
                                       f"FROM {table} GROUP BY 1, 2 ORDER BY 1"},
            {"name": "broken", "query": "SELECT nope"},
            {"name": "hyper", "query": f"SELECT count(*) AS n FROM timescaledb_information.hypertables "
                                       f"WHERE hypertable_name = '{table}'"}]).gather()
    rows = error.value.metrics  # the other queries are still delivered
    assert [m.fields for m in rows] == [{"n": 250, "total": 375.0}, {"n": 250, "total": 31125.0}, {"n": 1}]
    assert rows[0].tags["host"] == "a"
    output.close()


def test_influxdb_output_stores_the_exact_time():
    host, port = address("TEST_INFLUXDB")
    from plugins.outputs.influxdb_output import InfluxdbOutputPlugin

    name, now = f"m{uuid.uuid4().hex}", round(time.time(), 3)
    output = InfluxdbOutputPlugin(host, port, "metrics", username="admin", password="admin-token")
    output.write([Metric(name, {"host": "a"}, {"v": 1}, now)])
    points = list(output.client.query(f'SELECT * FROM "{name}"', epoch="ms").get_points())
    assert points == [{"time": round(now * 1000), "host": "a", "v": 1}]


def test_amqp_and_kafka_inputs_read_more_than_one_portion():
    """Several thousand messages in one read, and none of them twice"""
    if "TEST_AMQP" not in os.environ and "TEST_KAFKA" not in os.environ:
        pytest.skip("set TEST_AMQP or TEST_KAFKA to run")
    if "TEST_AMQP" in os.environ:
        from plugins.inputs.amqp_input import AMQPInputPlugin
        host, port = address("TEST_AMQP")
        plugin = AMQPInputPlugin(f"q{uuid.uuid4().hex}", host, port, max_messages=4000)
        for i in range(5000):
            plugin.channel.basic_publish("", plugin.queue, str(i).encode())
        time.sleep(1)
        first = plugin.gather()
        second = gather_until(plugin, 1000, 10)  # the broker takes a moment to offer the rest again
        assert (len(first), len(second), plugin.gather()) == (4000, 1000, [])
        assert sorted(m.fields["value"] for m in first + second) == list(range(5000))
        plugin.close()
    if "TEST_KAFKA" in os.environ:
        from kafka import KafkaProducer
        from plugins.inputs.kafka_input import KafkaInputPlugin
        host, port = address("TEST_KAFKA")
        topic, producer = f"t{uuid.uuid4().hex}", KafkaProducer(bootstrap_servers=f"{host}:{port}")
        producer.send(topic, b"0").get(30)
        plugin, deadline = KafkaInputPlugin(f"{host}:{port}", topic, group_id=topic), time.monotonic() + 30
        while not plugin.consumer.assignment() and time.monotonic() < deadline:
            plugin.gather()
        for i in range(5000):
            producer.send(topic, str(i).encode())
        producer.flush()
        assert [m.fields["value"] for m in gather_until(plugin, 5000, 5)] == list(range(5000))
        plugin.close()
