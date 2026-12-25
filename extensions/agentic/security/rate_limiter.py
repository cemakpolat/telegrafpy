"""
Token-bucket rate limiter + FastAPI ASGI middleware.
"""

import threading
import time
from typing import Optional

try:
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    _STARLETTE_AVAILABLE = True
except ImportError:
    _STARLETTE_AVAILABLE = False


class _Bucket:
    __slots__ = ("tokens", "last_refill")

    def __init__(self, burst: int):
        self.tokens: float = float(burst)
        self.last_refill: float = time.monotonic()


class RateLimiter:
    """
    Per-key token bucket rate limiter.

    Args:
        rate:  Tokens added per second (= sustained requests/sec).
        burst: Maximum token accumulation (= burst size).
    """

    def __init__(self, rate: float = 10.0, burst: int = 30):
        self._rate = rate
        self._burst = burst
        self._buckets: dict = {}
        self._lock = threading.Lock()
        self._last_cleanup = time.monotonic()
        self._cleanup_interval = 300.0  # clean stale buckets every 5 min

    def is_allowed(self, key: str) -> bool:
        with self._lock:
            now = time.monotonic()
            self._maybe_cleanup(now)

            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = _Bucket(self._burst)
                self._buckets[key] = bucket

            elapsed = now - bucket.last_refill
            bucket.tokens = min(self._burst, bucket.tokens + elapsed * self._rate)
            bucket.last_refill = now

            if bucket.tokens >= 1.0:
                bucket.tokens -= 1.0
                return True
            return False

    def _maybe_cleanup(self, now: float) -> None:
        if now - self._last_cleanup < self._cleanup_interval:
            return
        stale_cutoff = now - self._cleanup_interval
        stale = [k for k, b in self._buckets.items() if b.last_refill < stale_cutoff]
        for k in stale:
            del self._buckets[k]
        self._last_cleanup = now


class RateLimitMiddleware:
    """ASGI middleware that enforces per-IP rate limiting."""

    def __init__(self, app, rate: float = 10.0, burst: int = 30):
        self._app = app
        self._limiter = RateLimiter(rate=rate, burst=burst)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            client_ip = self._get_client_ip(scope)
            if not self._limiter.is_allowed(client_ip):
                response = JSONResponse(
                    {"error": "Too many requests"},
                    status_code=429,
                    headers={"Retry-After": "1"},
                )
                await response(scope, receive, send)
                return
        await self._app(scope, receive, send)

    @staticmethod
    def _get_client_ip(scope: dict) -> str:
        headers = dict(scope.get("headers", []))
        forwarded = headers.get(b"x-forwarded-for", b"").decode("latin-1")
        if forwarded:
            return forwarded.split(",")[0].strip()
        client = scope.get("client")
        return client[0] if client else "unknown"


def build_rate_limit_middleware(rate: float = 10.0, burst: int = 30) -> RateLimitMiddleware:
    """Factory used by api.py — returns the middleware class for app.add_middleware()."""
    # Return a partial-like callable that FastAPI's add_middleware can wrap
    def _factory(app):
        return RateLimitMiddleware(app, rate=rate, burst=burst)
    return _factory
