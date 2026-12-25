# plugins/inputs/redis_input.py
import redis
import logging
from typing import Optional, List
from base import Metric, InputPlugin

logger = logging.getLogger(__name__)


class RedisInputPlugin(InputPlugin):
    def __init__(self, host: str, port: int, db: int = 0,
                 password: Optional[str] = None,
                 pattern: str = "*",
                 scan_count: int = 100,
                 gather_info: bool = True,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.host = host
        self.port = port
        self.db = db
        self.pattern = pattern
        self.scan_count = scan_count
        self.gather_info = gather_info
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        try:
            self.client = redis.Redis(
                host=host,
                port=port,
                db=db,
                password=password,
                decode_responses=True,
                socket_timeout=5,
                socket_connect_timeout=5
            )
            # Test connection
            self.client.ping()
            logger.info(f"RedisInputPlugin connected to {host}:{port}/{db}")
        except redis.ConnectionError as e:
            logger.error(f"Failed to connect to Redis at {host}:{port}: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to initialize Redis client: {e}")
            raise

    def _get_value_by_type(self, key: str) -> dict:
        """Get Redis value based on its type"""
        try:
            key_type = self.client.type(key)

            if key_type == 'string':
                value = self.client.get(key)
                try:
                    # Try to convert to number if possible
                    return {"value": float(value)}
                except (ValueError, TypeError):
                    return {"value_str": str(value)}

            elif key_type == 'hash':
                hash_data = self.client.hgetall(key)
                fields = {}
                for hkey, hval in hash_data.items():
                    try:
                        fields[f"hash_{hkey}"] = float(hval)
                    except (ValueError, TypeError):
                        fields[f"hash_{hkey}_str"] = str(hval)
                return fields

            elif key_type == 'list':
                list_len = self.client.llen(key)
                return {"list_length": list_len}

            elif key_type == 'set':
                set_size = self.client.scard(key)
                return {"set_size": set_size}

            elif key_type == 'zset':
                zset_size = self.client.zcard(key)
                return {"zset_size": zset_size}

            else:
                return {"type": key_type}

        except Exception as e:
            logger.error(f"Error getting value for key {key}: {e}")
            return {"error": str(e)}

    def _gather_redis_info(self) -> List[Metric]:
        """Gather Redis INFO metrics"""
        metrics = []

        try:
            info = self.client.info()

            # Server metrics
            if 'Server' in info or 'redis_version' in info:
                metrics.append(Metric(
                    name="redis_server",
                    tags={"host": self.host, "port": str(self.port)},
                    fields={
                        "uptime_seconds": info.get("uptime_in_seconds", 0),
                        "connected_clients": info.get("connected_clients", 0),
                    }
                ))

            # Memory metrics
            if 'used_memory' in info:
                metrics.append(Metric(
                    name="redis_memory",
                    tags={"host": self.host, "port": str(self.port)},
                    fields={
                        "used_memory": info.get("used_memory", 0),
                        "used_memory_rss": info.get("used_memory_rss", 0),
                        "used_memory_peak": info.get("used_memory_peak", 0),
                        "mem_fragmentation_ratio": info.get("mem_fragmentation_ratio", 0),
                    }
                ))

            # Stats metrics
            if 'total_connections_received' in info:
                metrics.append(Metric(
                    name="redis_stats",
                    tags={"host": self.host, "port": str(self.port)},
                    fields={
                        "total_connections_received": info.get("total_connections_received", 0),
                        "total_commands_processed": info.get("total_commands_processed", 0),
                        "instantaneous_ops_per_sec": info.get("instantaneous_ops_per_sec", 0),
                        "keyspace_hits": info.get("keyspace_hits", 0),
                        "keyspace_misses": info.get("keyspace_misses", 0),
                    }
                ))

            # Keyspace metrics
            for db_key in info.keys():
                if db_key.startswith('db'):
                    db_info = info[db_key]
                    if isinstance(db_info, dict):
                        metrics.append(Metric(
                            name="redis_keyspace",
                            tags={"host": self.host, "port": str(self.port), "database": db_key},
                            fields={
                                "keys": db_info.get("keys", 0),
                                "expires": db_info.get("expires", 0),
                            }
                        ))

        except Exception as e:
            logger.error(f"Error gathering Redis INFO metrics: {e}")

        return metrics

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

    def gather(self) -> list[Metric]:
        metrics = []

        try:
            # Gather Redis INFO metrics if enabled
            if self.gather_info:
                info_metrics = self._gather_redis_info()
                metrics.extend(info_metrics)

            # Use SCAN instead of KEYS for production safety
            cursor = 0
            while True:
                cursor, keys = self.client.scan(
                    cursor=cursor,
                    match=self.pattern,
                    count=self.scan_count
                )

                for key in keys:
                    try:
                        fields = self._get_value_by_type(key)

                        metrics.append(
                            Metric(
                                name="redis_key",
                                tags={
                                    "host": self.host,
                                    "port": str(self.port),
                                    "key": key,
                                    "type": self.client.type(key)
                                },
                                fields=fields,
                            )
                        )
                    except Exception as e:
                        logger.error(f"Error processing key {key}: {e}")

                # Break when cursor returns to 0
                if cursor == 0:
                    break

        except redis.RedisError as e:
            logger.error(f"Redis error during gather: {e}")
        except Exception as e:
            logger.error(f"Unexpected error in Redis gather: {e}")

        # Apply filters
        return self._apply_filters(metrics)

    def close(self):
        """Close the connections to the server"""
        client, self.client = self.client, None
        if client:
            client.close()
