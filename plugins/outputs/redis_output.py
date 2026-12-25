# plugins/outputs/redis_output.py
import redis
import json
import logging
import time
from datetime import datetime
from typing import Optional, List
from base import Metric, OutputPlugin, WriteError
from plugins.tls import redis_tls

logger = logging.getLogger(__name__)


class RedisOutputPlugin(OutputPlugin):
    def __init__(self, host: str, port: int, db: int = 0,
                 password: Optional[str] = None,
                 ttl: int = 86400,  # Default TTL: 24 hours
                 use_streams: bool = True,
                 stream_maxlen: int = 10000,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 key_prefix: str = "metrics:",
                 expiration: Optional[int] = None,  # alias for ttl
                 username: Optional[str] = None,
                 tls: bool = False,
                 tls_ca_cert: Optional[str] = None,
                 tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None,
                 tls_insecure: bool = False):
        self.host = host
        self.port = port
        self.db = db
        self.ttl = ttl if expiration is None else expiration
        self.key_prefix = key_prefix
        self._last_key = 0
        self.use_streams = use_streams
        self.stream_maxlen = stream_maxlen
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        # redis-py connects (and reconnects) by itself on each command
        self.client = redis.Redis(
            host=host,
            port=port,
            db=db,
            username=username,
            password=password,
            decode_responses=False,
            socket_timeout=5,
            socket_connect_timeout=5,
            **redis_tls(tls, tls_ca_cert, tls_cert, tls_key, tls_insecure)
        )
        try:
            self.client.ping()
            logger.info(f"RedisOutputPlugin connected to {host}:{port}/{db}")
        except redis.RedisError as e:
            logger.error(f"Redis {host}:{port} not reachable yet, will retry on write: {e}")

    def _apply_filters(self, metrics: List[Metric]) -> List[Metric]:
        """Apply namespace, namedrop, fielddrop, fieldpass filters"""
        filtered = []
        for metric in metrics:
            # namespace filter
            if self.namespace and not metric.name.startswith(self.namespace):
                continue

            # namedrop filter (exclude these metric names)
            if self.namedrop and metric.name in self.namedrop:
                continue

            # fielddrop filter (remove these fields)
            if self.fielddrop:
                metric.fields = {k: v for k, v in metric.fields.items() if k not in self.fielddrop}

            # fieldpass filter (keep only these fields)
            if self.fieldpass:
                metric.fields = {k: v for k, v in metric.fields.items() if k in self.fieldpass}

            # Skip metrics with no fields after filtering
            if metric.fields:
                filtered.append(metric)

        return filtered

    def _serialize_metric(self, metric: Metric) -> str:
        """Serialize metric to JSON with proper datetime handling"""
        def json_serializer(obj):
            if isinstance(obj, datetime):
                return obj.isoformat()
            raise TypeError(f"Object of type {type(obj)} is not JSON serializable")

        metric_data = {
            "name": metric.name,
            "tags": metric.tags if hasattr(metric, 'tags') else {},
            "fields": metric.fields,
            "timestamp": getattr(metric.timestamp, 'isoformat', lambda: metric.timestamp)() if hasattr(metric, 'timestamp') and metric.timestamp else datetime.utcnow().isoformat()
        }
        return json.dumps(metric_data, default=json_serializer)

    def _write_to_stream(self, metric: Metric):
        """Write metric to Redis Stream"""
        stream_key = f"{self.key_prefix}stream:{metric.name}"
        metric_data = {
            "name": metric.name,
            "tags": json.dumps(metric.tags if hasattr(metric, 'tags') else {}),
            "fields": json.dumps(metric.fields),
            "timestamp": getattr(metric.timestamp, 'isoformat', lambda: metric.timestamp)() if hasattr(metric, 'timestamp') and metric.timestamp else datetime.utcnow().isoformat()
        }

        # Add to stream with maxlen to prevent unbounded growth
        self.client.xadd(
            stream_key,
            metric_data,
            maxlen=self.stream_maxlen,
            approximate=True
        )

        # Set TTL on the stream key
        if self.ttl > 0:
            self.client.expire(stream_key, self.ttl)

    def _write_to_key(self, metric: Metric):
        """Write metric to Redis key with timestamp"""
        # Use timestamp in key to make it unique
        # Milliseconds; metrics written within the same one must not overwrite each other
        timestamp = self._last_key = max(int(time.time() * 1000), self._last_key + 1)
        key = f"{self.key_prefix}{metric.name}:{timestamp}"

        # Use pipeline for atomic operations
        pipe = self.client.pipeline()
        pipe.set(key, self._serialize_metric(metric))

        # Set TTL to prevent unbounded growth
        if self.ttl > 0:
            pipe.expire(key, self.ttl)

        pipe.execute()

    def write(self, metrics: list[Metric]):
        """Write metrics; raises WriteError with the rest when Redis stops accepting them"""
        metrics = self._apply_filters(metrics)
        for i, metric in enumerate(metrics):
            try:
                if self.use_streams:
                    self._write_to_stream(metric)
                else:
                    self._write_to_key(metric)
            except redis.RedisError as e:
                # A metric Redis can never take is skipped; anything else (down, out of
                # memory, read-only, wrong password) affects every metric
                if isinstance(e, redis.DataError) or "WRONGTYPE" in str(e):
                    logger.error(f"Redis rejected metric {metric.name}: {e}")
                    continue
                raise WriteError(f"Redis write failed: {e}", undelivered=metrics[i:]) from e
            except (TypeError, ValueError) as e:
                logger.error(f"Cannot serialize metric {metric.name} for Redis: {e}")

    def close(self):
        """Close Redis connection"""
        try:
            if self.client:
                self.client.close()
                logger.info("Closed Redis connection")
        except Exception as e:
            logger.error(f"Error closing Redis connection: {e}")
