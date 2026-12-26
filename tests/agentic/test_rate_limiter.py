"""The request limit of the AI agents' API"""
import asyncio

import pytest

from extensions.agentic.security import rate_limiter
from extensions.agentic.security.rate_limiter import RateLimiter, RateLimitMiddleware


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(rate_limiter.time, "monotonic", lambda: now[0])
    return now


def test_limit_per_client_refills_over_time(clock):
    limiter = RateLimiter(rate=2, burst=3)
    assert [limiter.is_allowed("a") for _ in range(4)] == [True, True, True, False]
    assert limiter.is_allowed("b")  # has its own limit
    clock[0] += 0.5
    assert [limiter.is_allowed("a") for _ in range(2)] == [True, False]
    clock[0] += 100  # never more than the burst
    assert [limiter.is_allowed("a") for _ in range(4)] == [True, True, True, False]
    clock[0] += 301
    limiter.is_allowed("c")
    assert set(limiter._buckets) == {"c"}  # clients that are gone are forgotten


def test_api_answers_429(clock):
    pytest.importorskip("starlette")

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
    limited = RateLimitMiddleware(app, rate=1, burst=2)

    def get(client="10.0.0.1", forwarded="x"):
        """The start of the answer"""
        sent = []

        async def send(message):
            sent.append(message)
        asyncio.run(limited({"type": "http", "client": (client, 1),
                             "headers": [(b"x-forwarded-for", forwarded.encode())]}, None, send))
        return sent[0]

    # A forged address must not give a client a new limit
    answers = [get(forwarded=str(i)) for i in range(3)]
    assert [a["status"] for a in answers] == [200, 200, 429]
    assert (b"retry-after", b"1") in answers[2]["headers"]
    assert get("10.0.0.2")["status"] == 200
    clock[0] += 1
    assert get()["status"] == 200
