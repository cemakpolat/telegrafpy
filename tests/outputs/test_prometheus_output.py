"""Prometheus output: the default address must work on Linux, which cannot resolve ''."""

from unittest.mock import MagicMock, patch

import pytest

from plugins.outputs.prometheus_output import PrometheusOutputPlugin


@pytest.mark.parametrize("config", [{}, {"listen_address": ""}])
def test_default_listen_address(config):
    with patch("plugins.outputs.prometheus_output.start_http_server",
               return_value=(MagicMock(), None)) as start:
        PrometheusOutputPlugin(port=9999, **config)
    assert start.call_args.kwargs["addr"] == "0.0.0.0"
