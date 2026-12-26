"""Logins and tokens in URLs must not get into the log or the database"""
import asyncio
import logging
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aiocoap import CONTENT

from agent import KafkaLogLimit, LogFormatter
from base import hide_secrets
from plugins.inputs.coap_input import CoAPInputPlugin
from plugins.inputs.http_api_input import Http_apiInputPlugin
from plugins.inputs.jenkins_input import JenkinsInput
from plugins.inputs.websocket_input import WebSocketInputPlugin
from plugins.inputs.x509_cert_input import X509CertInput


@pytest.mark.parametrize("text, hidden", [
    ("http://u:S3CRET@host:80/x", "http://***@host:80/x"),
    ("amqp://u:S3@CRET@host, next", "amqp://***@host, next"),
    ("https://S3CRET@host", "https://***@host"),
    ("url: /x?a=1&api_key=S3CRET&b=2 (Caused", "url: /x?a=1&api_key=***&b=2 (Caused"),
    ("ws://h/?Token=S3CRET", "ws://h/?Token=***"),
    ("/write?db=d&u=me&p=S3CRET", "/write?db=d&u=me&p=***"),
    ("url: /services/T0A/B0B/S3CRET (Caused", "url: /services/T0A/B0B/*** (Caused"),
    ("https://discord.com/api/webhooks/12/S3-CR_ET", "https://discord.com/api/webhooks/12/***"),
    ("https://api.telegram.org/bot12:S3-CR_ET/sendMessage", "https://api.telegram.org/bot12:***/sendMessage"),
    ("https://a.webhook.office.com/webhookb2/1-2@3-4/IncomingWebhook/S3CRET/5-6/V2S3-CR_ET, next",
     "https://a.webhook.office.com/webhookb2/1-2@3-4/IncomingWebhook/***, next"),
])
def test_secrets_in_urls_are_hidden(text, hidden):
    assert hide_secrets(text) == hidden


def test_other_text_stays():
    for text in ("http://host:80/a?page=2&db=x", "mail me@example.com", "http://a:1/x, b@c", "key=1 token count=5"):
        assert hide_secrets(text) == text


def test_log_formatter_covers_arguments_and_tracebacks():
    try:
        raise ConnectionError("http://u:S3CRET@host failed")
    except ConnectionError as e:
        record = logging.LogRecord("n", logging.ERROR, "f", 1, "no connection to %s", ("ws://h?token=S3CRET",),
                                   (type(e), e, e.__traceback__))
    text = LogFormatter("%(message)s").format(record)
    assert "S3CRET" not in text and "ConnectionError" in text and "ws://h?token=***" in text


def answer(data):
    response = Mock(status_code=200, headers={"Content-Type": "application/json"}, text="{}")
    response.json.return_value = data
    return patch("requests.get", return_value=response), patch("requests.request", return_value=response)


def test_secrets_do_not_get_into_tags():
    """The tags are stored in the database with every value"""
    login, token = "http://u:S3CRET@127.0.0.1:9", "ws://127.0.0.1:9/?token=S3CRET"
    websocket = WebSocketInputPlugin(token)
    websocket.close()
    found = [websocket._parse_message('{"n": 1}')]
    for data in ({"n": 1}, [1]):
        get, request = answer(data)
        with get, request:
            found += Http_apiInputPlugin(login).gather()
    get, request = answer({"computer": [{"displayName": "a"}]})
    with get, request:
        found += JenkinsInput(login).gather()
    found += X509CertInput(sources=[{"type": "url", "source": login.replace("http", "https")}], timeout=1).gather()

    async def coap(payload):
        plugin = CoAPInputPlugin("coap://127.0.0.1/x?token=S3CRET")
        reply = asyncio.get_running_loop().create_future()
        reply.set_result(Mock(payload=payload, code=CONTENT))
        plugin._get_context = AsyncMock(return_value=Mock(request=Mock(return_value=Mock(response=reply))))
        return await plugin.gather()
    found += asyncio.run(coap(b"1")) + asyncio.run(coap(b"\xff"))

    assert {m.name for m in found} >= {"websocket", "http_api", "jenkins", "jenkins_node", "coap"}
    assert any("x509" in m.name for m in found) and len(found) == 8
    for metric in found:
        assert "S3CRET" not in str(metric.tags) and "***" in str(metric.tags), metric


def test_kafka_does_not_flood_the_log(monkeypatch, caplog):
    def passed(name, level, line):
        return limit.filter(logging.LogRecord(name, level, "f", line, "m", (), None))
    limit, now = KafkaLogLimit(), [5.0]
    monkeypatch.setattr("agent.time.monotonic", lambda: now[0])
    caplog.set_level(logging.INFO)
    assert [passed("kafka.net.manager", logging.ERROR, 1) for _ in range(3)] == [True, False, False]
    assert passed("kafka.net.manager", logging.ERROR, 2)
    assert not passed("kafka.net.manager", logging.INFO, 3)
    assert all(passed("plugins.inputs.kafka_input", logging.INFO, 1) for _ in range(3))
    now[0] += 61
    assert passed("kafka.net.manager", logging.ERROR, 1)
    caplog.set_level(logging.DEBUG)
    assert all(passed("kafka.net.manager", logging.DEBUG, 1) for _ in range(3))
