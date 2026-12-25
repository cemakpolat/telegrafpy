"""Logins and tokens in URLs must not get into the log"""
import logging

import pytest

from agent import LogFormatter
from base import hide_secrets


@pytest.mark.parametrize("text, hidden", [
    ("http://u:S3CRET@host:80/x", "http://***@host:80/x"),
    ("amqp://u:S3@CRET@host, next", "amqp://***@host, next"),
    ("https://S3CRET@host", "https://***@host"),
    ("url: /x?a=1&api_key=S3CRET&b=2 (Caused", "url: /x?a=1&api_key=***&b=2 (Caused"),
    ("ws://h/?Token=S3CRET", "ws://h/?Token=***"),
    ("/write?db=d&u=me&p=S3CRET", "/write?db=d&u=me&p=***"),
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
