"""Config parameters of the console/prometheus/redis/s3/slack outputs and add_tag.
Each test fails if the parameter is ignored. No network: redis/boto3/requests are
mocked; prometheus binds an ephemeral localhost port."""
import gzip
import json
import urllib.error
import urllib.request
from unittest.mock import MagicMock, patch

import pytest

from base import Metric
from plugins.outputs.console_output import ConsoleOutputPlugin, to_line_protocol
from plugins.outputs.prometheus_output import PrometheusOutputPlugin
from plugins.outputs.redis_output import RedisOutputPlugin
from plugins.outputs.s3_output import S3OutputPlugin
from plugins.outputs.slack_output import SlackOutputPlugin
from plugins.processors.add_tag import Add_tagProcessor


def metric(name="cpu", tags=None, fields=None, ts=1700000000):
    return Metric(name, {"host": "a"} if tags is None else tags,
                  {"usage": 1.5} if fields is None else fields, ts)


# ---- line protocol -------------------------------------------------------

def test_line_protocol_typing_and_ns_timestamp():
    m = metric(fields={"f": 1.5, "i": 3, "b": True, "s": "hi"})
    assert to_line_protocol(m) == 'cpu,host=a f=1.5,i=3i,b=true,s="hi" 1700000000000000000'


def test_line_protocol_false_is_bool_not_int():
    assert to_line_protocol(metric(tags={}, fields={"up": False})) == "cpu up=false 1700000000000000000"


def test_line_protocol_escaping():
    m = metric(name="my cpu,x", tags={"k y,=": "v 1,=2"}, fields={"f k,=": 'say "hi" \\ there'})
    assert to_line_protocol(m) == (
        'my\\ cpu\\,x,k\\ y\\,\\==v\\ 1\\,\\=2 f\\ k\\,\\=="say \\"hi\\" \\\\ there" 1700000000000000000')


def test_line_protocol_measurement_keeps_equals_and_string_keeps_spaces():
    assert to_line_protocol(metric(name="a=b", tags={}, fields={"s": "a b,c=d"})) == \
        'a=b s="a b,c=d" 1700000000000000000'


def test_line_protocol_sorts_tags_and_skips_empty_tag_values():
    m = metric(tags={"z": "1", "a": "2", "empty": ""}, fields={"v": 1})
    assert to_line_protocol(m) == "cpu,a=2,z=1 v=1i 1700000000000000000"


def test_line_protocol_skips_unrepresentable_fields():
    m = metric(tags={}, fields={"nan": float("nan"), "none": None, "ok": 2})
    assert to_line_protocol(m) == "cpu ok=2i 1700000000000000000"
    assert to_line_protocol(metric(fields={"nan": float("inf")})) is None


# ---- console format ------------------------------------------------------

def test_console_default_is_text(capsys):
    ConsoleOutputPlugin().write([metric()])
    assert capsys.readouterr().out == "Metric(name=cpu, tags={host=a}, fields={usage=1.5}, timestamp=1700000000)\n"
    ConsoleOutputPlugin(format="text").write([metric()])
    assert capsys.readouterr().out.startswith("Metric(name=cpu")


def test_console_json_is_one_object_per_line(capsys):
    ConsoleOutputPlugin(format="json").write([metric(), metric(name="ram")])
    lines = capsys.readouterr().out.splitlines()
    assert [json.loads(line) for line in lines] == [
        {"name": "cpu", "tags": {"host": "a"}, "fields": {"usage": 1.5}, "timestamp": 1700000000},
        {"name": "ram", "tags": {"host": "a"}, "fields": {"usage": 1.5}, "timestamp": 1700000000},
    ]


def test_console_influx(capsys):
    ConsoleOutputPlugin(format="influx").write([metric()])
    assert capsys.readouterr().out == "cpu,host=a usage=1.5 1700000000000000000\n"


def test_console_rejects_unknown_format():
    with pytest.raises(ValueError):
        ConsoleOutputPlugin(format="xml")


# ---- prometheus ----------------------------------------------------------

@pytest.fixture
def prom():
    plugins = []

    def make(**kw):
        p = PrometheusOutputPlugin(port=0, listen_address="127.0.0.1", **kw)
        plugins.append(p)
        return p
    yield make
    for p in plugins:
        p.close()


def scrape(p, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{p.httpd.server_port}{path}", timeout=5) as r:
        return r.read().decode()


def test_prometheus_path_serves_only_that_path(prom):
    p = prom(path="/custom")
    p.write([metric()])
    assert 'cpu_usage{host="a"} 1.5' in scrape(p, "/custom")
    with pytest.raises(urllib.error.HTTPError) as e:
        scrape(p, "/metrics")
    assert e.value.code == 404


def test_prometheus_without_path_serves_everywhere(prom):
    p = prom()
    p.write([metric()])
    assert "cpu_usage" in scrape(p, "/metrics")
    assert "cpu_usage" in scrape(p, "/")


def test_prometheus_expiration_interval_drops_stale_series(prom):
    p = prom(expiration_interval="60s")
    assert p.expiration_interval == 60.0
    p.write([metric(tags={"host": "old"}), metric(name="mem", tags={})])
    p._last_seen = {k: t - 61 for k, t in p._last_seen.items()}  # age both series past the interval
    p.write([metric(tags={"host": "new"})])
    body = scrape(p, "/metrics")
    assert 'cpu_usage{host="new"}' in body
    assert 'host="old"' not in body
    assert "mem_usage" not in body
    # an expired unlabelled metric can come back
    p.write([metric(name="mem", tags={})])
    assert "mem_usage 1.5" in scrape(p, "/metrics")


def test_prometheus_keeps_fresh_series_and_never_expires_by_default(prom):
    fresh = prom(expiration_interval=60)
    fresh.write([metric(tags={"host": "x"})])
    fresh.write([metric(tags={"host": "y"})])
    assert 'host="x"' in scrape(fresh, "/metrics")

    p = prom()
    p.write([metric(tags={"host": "x"})])
    assert p._last_seen == {} and p.expiration_interval == 0


@pytest.mark.parametrize("value,seconds", [("5m", 300), ("1h", 3600), ("500ms", 0.5), (30, 30), ("45", 45)])
def test_prometheus_expiration_interval_units(value, seconds):
    assert PrometheusOutputPlugin._parse_seconds(value) == seconds


def test_prometheus_rejects_bad_expiration_interval():
    with pytest.raises(ValueError):
        PrometheusOutputPlugin._parse_seconds("soon")


# ---- redis ---------------------------------------------------------------

@pytest.fixture
def redis_client():
    with patch("plugins.outputs.redis_output.redis.Redis") as cls:
        yield cls.return_value


def test_redis_key_prefix_and_expiration_on_streams(redis_client):
    RedisOutputPlugin("h", 6379, key_prefix="telegrafpy:", expiration=3600).write([metric()])
    assert redis_client.xadd.call_args.args[0] == "telegrafpy:stream:cpu"
    redis_client.expire.assert_called_once_with("telegrafpy:stream:cpu", 3600)


def test_redis_key_prefix_and_expiration_on_keys(redis_client):
    RedisOutputPlugin("h", 6379, use_streams=False, key_prefix="tp:", expiration=42).write([metric()])
    pipe = redis_client.pipeline.return_value
    key = pipe.set.call_args.args[0]
    assert key.startswith("tp:cpu:")
    pipe.expire.assert_called_once_with(key, 42)


def test_redis_defaults_unchanged(redis_client):
    RedisOutputPlugin("h", 6379).write([metric()])
    redis_client.expire.assert_called_once_with("metrics:stream:cpu", 86400)
    RedisOutputPlugin("h", 6379, ttl=7).write([metric()])
    assert redis_client.expire.call_args.args == ("metrics:stream:cpu", 7)


# ---- s3 ------------------------------------------------------------------

@pytest.fixture
def boto_client():
    with patch("plugins.outputs.s3_output.boto3.client") as factory:
        yield factory


def put_kwargs(boto_client, **kw):
    out = S3OutputPlugin("bucket", batch_size=2, **kw)
    out.write([metric(), metric(name="ram")])
    return boto_client.return_value.put_object.call_args.kwargs


def test_s3_defaults_unchanged(boto_client):
    kw = put_kwargs(boto_client)
    boto_client.assert_called_once_with("s3", region_name="us-east-1")
    assert kw["Key"].startswith("metrics/") and kw["Key"].endswith(".jsonl")
    assert kw["ContentType"] == "application/jsonlines" and "ContentEncoding" not in kw
    assert [json.loads(line)["name"] for line in kw["Body"].decode().split("\n")] == ["cpu", "ram"]


def test_s3_path_prefix(boto_client):
    assert put_kwargs(boto_client, path_prefix="telegrafpy/")["Key"].startswith("telegrafpy/2")


def test_s3_path_prefix_date_placeholders(boto_client):
    from datetime import datetime
    key = put_kwargs(boto_client, path_prefix="t/year={{.Year}}/month={{.Month}}/day={{.Day}}/")["Key"]
    now = datetime.utcnow()
    # ponytail: can mismatch if run across UTC midnight
    assert key.startswith(now.strftime("t/year=%Y/month=%m/day=%d/%Y%m%d_"))


def test_s3_gzip_compression(boto_client):
    kw = put_kwargs(boto_client, compression="gzip")
    assert kw["Key"].endswith(".jsonl.gz") and kw["ContentEncoding"] == "gzip"
    assert [json.loads(line)["name"] for line in gzip.decompress(kw["Body"]).decode().split("\n")] == ["cpu", "ram"]


def test_s3_file_format_json_is_an_array(boto_client):
    kw = put_kwargs(boto_client, file_format="json")
    assert kw["Key"].endswith(".json") and kw["ContentType"] == "application/json"
    assert [m["name"] for m in json.loads(kw["Body"])] == ["cpu", "ram"]


def test_s3_explicit_credentials(boto_client):
    S3OutputPlugin("bucket", access_key="AK", secret_key="SK")
    boto_client.assert_called_once_with("s3", region_name="us-east-1",
                                        aws_access_key_id="AK", aws_secret_access_key="SK")


@pytest.mark.parametrize("kw", [{"compression": "zip"}, {"file_format": "csv"}, {"access_key": "AK"}])
def test_s3_rejects_bad_values(boto_client, kw):
    with pytest.raises(ValueError):
        S3OutputPlugin("bucket", **kw)


# ---- slack ---------------------------------------------------------------

HOOK = "https://hooks.slack.com/services/T/B/X"


def slack_payload(**kw):
    out = SlackOutputPlugin(HOOK, batch_size=1, rate_limit=1000, **kw)
    out.session = MagicMock()
    out.session.post.return_value.status_code = 200
    out.write([metric()])
    return out.session.post.call_args.kwargs["json"]


def test_slack_channel_and_username_in_payload():
    payload = slack_payload(channel="#alerts", username="TelegrafPy")
    assert payload["channel"] == "#alerts" and payload["username"] == "TelegrafPy"
    assert "cpu" in payload["text"]


def test_slack_default_payload_unchanged():
    assert set(slack_payload()) == {"text"}


# ---- add_tag -------------------------------------------------------------

def test_add_tag_tags_table():
    out = Add_tagProcessor(tags={"datacenter": "dc1", "cluster": "prod"}).process([metric()])
    assert out[0].tags == {"host": "a", "datacenter": "dc1", "cluster": "prod"}


def test_add_tag_key_value_together_with_tags():
    out = Add_tagProcessor(key="environment", value="production", tags={"cluster": "prod"}).process([metric()])
    assert out[0].tags == {"host": "a", "environment": "production", "cluster": "prod"}


def test_add_tag_key_value_alone_still_works():
    assert Add_tagProcessor("environment", "test").process([metric()])[0].tags["environment"] == "test"


def test_add_tag_tags_respect_filter():
    out = Add_tagProcessor(tags={"dc": "1"}, namepass=["ram"]).process([metric(), metric(name="ram")])
    assert "dc" not in out[0].tags and out[1].tags["dc"] == "1"


@pytest.mark.parametrize("kw", [{}, {"key": "k"}, {"value": "v"}, {"tags": {}}])
def test_add_tag_requires_something_to_add(kw):
    with pytest.raises(ValueError):
        Add_tagProcessor(**kw)


def test_console_output_is_not_held_back_without_a_terminal(monkeypatch):
    import io
    import sys
    from base import Metric
    from plugins.outputs.console_output import ConsoleOutputPlugin
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(io.BufferedWriter(raw), encoding="utf-8"))
    ConsoleOutputPlugin().write([Metric("m", {}, {"n": 1})])
    assert b"name=m" in raw.getvalue()
