"""Redis output: a server that is down at start or later is reported, not fatal."""

from unittest.mock import patch

import pytest
import redis

from base import Metric, WriteError
from plugins.outputs.redis_output import RedisOutputPlugin


@pytest.mark.parametrize("use_streams", [True, False])
@patch("plugins.outputs.redis_output.redis.Redis")
def test_late_server(redis_class, use_streams):
    client = redis_class.return_value
    down = redis.ConnectionError("refused")
    client.ping.side_effect = client.xadd.side_effect = down
    client.pipeline.return_value.execute.side_effect = down
    plugin = RedisOutputPlugin("h", 6379, use_streams=use_streams)  # does not raise

    metric = Metric("cpu", {}, {"value": 1})
    with pytest.raises(WriteError):
        plugin.write([metric])

    client.xadd.side_effect = client.pipeline.return_value.execute.side_effect = None
    plugin.write([metric])


@patch("plugins.outputs.redis_output.redis.Redis")
def test_only_undelivered_metrics_are_handed_back(redis_class):
    metrics = [Metric(n, {}, {"value": 1}) for n in ("ok", "wrongtype", "unserializable", "oom", "later")]
    metrics[2].fields["value"] = object()
    errors = {"wrongtype": redis.ResponseError("WRONGTYPE Operation against a key"),
              "oom": redis.ResponseError("OOM command not allowed")}

    def xadd(key, *args, **kwargs):
        if key.rsplit(":", 1)[1] in errors:
            raise errors[key.rsplit(":", 1)[1]]

    redis_class.return_value.xadd.side_effect = xadd
    with pytest.raises(WriteError) as failure:
        RedisOutputPlugin("h", 6379).write(metrics)
    assert [m.name for m in failure.value.undelivered] == ["oom", "later"]
