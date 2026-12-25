# plugins/inputs/docker_input.py
import docker
import logging
from typing import Optional, List
from base import Metric, InputPlugin

logger = logging.getLogger(__name__)


class DockerInputPlugin(InputPlugin):
    def __init__(self,
                 endpoint: Optional[str] = None,
                 gather_services: bool = False,
                 container_name_include: Optional[List[str]] = None,
                 container_name_exclude: Optional[List[str]] = None,
                 container_state_include: Optional[List[str]] = None,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 container_names: Optional[List[str]] = None,
                 timeout: int = 60):
        self.container_names = container_names or []  # exact names; empty = all
        self.timeout = timeout  # seconds per Docker API call (docker SDK default is 60)
        self.gather_services = gather_services
        self.container_name_include = container_name_include or []
        self.container_name_exclude = container_name_exclude or []
        self.container_state_include = container_state_include or ['running']
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        try:
            if endpoint:
                self.client = docker.DockerClient(base_url=endpoint, timeout=timeout)
            else:
                self.client = docker.from_env(timeout=timeout)

            # Test connection
            self.client.ping()
            logger.info("DockerInputPlugin initialized and connected to Docker daemon")
        except docker.errors.DockerException as e:
            logger.error(f"Failed to connect to Docker daemon: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to initialize Docker client: {e}")
            raise

    def _should_include_container(self, container) -> bool:
        """Check if container should be included based on filters"""
        name = container.name

        if self.container_names and name not in self.container_names:
            return False

        # Check name include filter
        if self.container_name_include:
            if not any(pattern in name for pattern in self.container_name_include):
                return False

        # Check name exclude filter
        if self.container_name_exclude:
            if any(pattern in name for pattern in self.container_name_exclude):
                return False

        # Check state filter
        if self.container_state_include:
            if container.status not in self.container_state_include:
                return False

        return True

    def _parse_cpu_stats(self, stats: dict) -> dict:
        """Parse CPU statistics from container stats"""
        cpu_stats = stats.get('cpu_stats', {})
        precpu_stats = stats.get('precpu_stats', {})

        cpu_usage = cpu_stats.get('cpu_usage', {})
        precpu_usage = precpu_stats.get('cpu_usage', {})

        cpu_delta = cpu_usage.get('total_usage', 0) - precpu_usage.get('total_usage', 0)
        system_delta = cpu_stats.get('system_cpu_usage', 0) - precpu_stats.get('system_cpu_usage', 0)

        cpu_count = cpu_stats.get('online_cpus', 0)
        if cpu_count == 0:
            cpu_count = len(cpu_usage.get('percpu_usage', []))
        if cpu_count == 0:
            cpu_count = 1

        cpu_percent = 0.0
        if system_delta > 0 and cpu_delta > 0:
            cpu_percent = (cpu_delta / system_delta) * cpu_count * 100.0

        return {
            'cpu_usage_total': cpu_usage.get('total_usage', 0),
            'cpu_usage_system': cpu_stats.get('system_cpu_usage', 0),
            'cpu_usage_percent': cpu_percent,
            'cpu_throttling_periods': cpu_stats.get('throttling_data', {}).get('periods', 0),
            'cpu_throttling_throttled_periods': cpu_stats.get('throttling_data', {}).get('throttled_periods', 0),
            'cpu_throttling_throttled_time': cpu_stats.get('throttling_data', {}).get('throttled_time', 0),
        }

    def _parse_memory_stats(self, stats: dict) -> dict:
        """Parse memory statistics from container stats"""
        memory_stats = stats.get('memory_stats', {})

        usage = memory_stats.get('usage', 0)
        limit = memory_stats.get('limit', 0)
        cache = memory_stats.get('stats', {}).get('cache', 0)

        usage_percent = 0.0
        if limit > 0:
            usage_percent = (usage / limit) * 100.0

        return {
            'memory_usage': usage,
            'memory_limit': limit,
            'memory_usage_percent': usage_percent,
            'memory_cache': cache,
            'memory_rss': memory_stats.get('stats', {}).get('rss', 0),
            'memory_max_usage': memory_stats.get('max_usage', 0),
        }

    def _parse_network_stats(self, stats: dict) -> dict:
        """Parse network statistics from container stats"""
        networks = stats.get('networks', {})

        total_rx_bytes = 0
        total_tx_bytes = 0
        total_rx_packets = 0
        total_tx_packets = 0
        total_rx_errors = 0
        total_tx_errors = 0
        total_rx_dropped = 0
        total_tx_dropped = 0

        for interface, net_stats in networks.items():
            total_rx_bytes += net_stats.get('rx_bytes', 0)
            total_tx_bytes += net_stats.get('tx_bytes', 0)
            total_rx_packets += net_stats.get('rx_packets', 0)
            total_tx_packets += net_stats.get('tx_packets', 0)
            total_rx_errors += net_stats.get('rx_errors', 0)
            total_tx_errors += net_stats.get('tx_errors', 0)
            total_rx_dropped += net_stats.get('rx_dropped', 0)
            total_tx_dropped += net_stats.get('tx_dropped', 0)

        return {
            'network_rx_bytes': total_rx_bytes,
            'network_tx_bytes': total_tx_bytes,
            'network_rx_packets': total_rx_packets,
            'network_tx_packets': total_tx_packets,
            'network_rx_errors': total_rx_errors,
            'network_tx_errors': total_tx_errors,
            'network_rx_dropped': total_rx_dropped,
            'network_tx_dropped': total_tx_dropped,
        }

    def _parse_blkio_stats(self, stats: dict) -> dict:
        """Parse block I/O statistics from container stats"""
        blkio_stats = stats.get('blkio_stats', {})

        io_service_bytes = blkio_stats.get('io_service_bytes_recursive', [])
        io_serviced = blkio_stats.get('io_serviced_recursive', [])

        read_bytes = 0
        write_bytes = 0
        read_ops = 0
        write_ops = 0

        for entry in io_service_bytes:
            op = entry.get('op', '').lower()
            value = entry.get('value', 0)
            if op == 'read':
                read_bytes += value
            elif op == 'write':
                write_bytes += value

        for entry in io_serviced:
            op = entry.get('op', '').lower()
            value = entry.get('value', 0)
            if op == 'read':
                read_ops += value
            elif op == 'write':
                write_ops += value

        return {
            'blkio_read_bytes': read_bytes,
            'blkio_write_bytes': write_bytes,
            'blkio_read_ops': read_ops,
            'blkio_write_ops': write_ops,
        }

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
            # Get all containers
            containers = self.client.containers.list(all=True)

            for container in containers:
                try:
                    # Check if container should be included
                    if not self._should_include_container(container):
                        continue

                    # Get container attributes
                    container.reload()  # Refresh container data

                    tags = {
                        'container_id': container.id[:12],
                        'container_name': container.name,
                        'container_image': container.image.tags[0] if container.image.tags else container.image.id[:12],
                        'container_status': container.status,
                    }

                    # Add container state metric
                    state_value = 1 if container.status == 'running' else 0
                    metrics.append(Metric(
                        name='docker_container_state',
                        tags=tags,
                        fields={'running': state_value}
                    ))

                    # Only get stats for running containers
                    if container.status == 'running':
                        try:
                            # Get stats (non-blocking, single snapshot)
                            stats = container.stats(stream=False, decode=True)

                            # Parse CPU stats
                            cpu_fields = self._parse_cpu_stats(stats)
                            metrics.append(Metric(
                                name='docker_container_cpu',
                                tags=tags,
                                fields=cpu_fields
                            ))

                            # Parse memory stats
                            memory_fields = self._parse_memory_stats(stats)
                            metrics.append(Metric(
                                name='docker_container_mem',
                                tags=tags,
                                fields=memory_fields
                            ))

                            # Parse network stats
                            network_fields = self._parse_network_stats(stats)
                            metrics.append(Metric(
                                name='docker_container_net',
                                tags=tags,
                                fields=network_fields
                            ))

                            # Parse block I/O stats
                            blkio_fields = self._parse_blkio_stats(stats)
                            metrics.append(Metric(
                                name='docker_container_blkio',
                                tags=tags,
                                fields=blkio_fields
                            ))

                        except Exception as e:
                            logger.error(f"Error getting stats for container {container.name}: {e}")

                except Exception as e:
                    logger.error(f"Error processing container {container.id}: {e}")

            # Gather Docker system info
            try:
                info = self.client.info()
                system_tags = {'engine_host': info.get('Name', 'unknown')}

                metrics.append(Metric(
                    name='docker_system',
                    tags=system_tags,
                    fields={
                        'containers': info.get('Containers', 0),
                        'containers_running': info.get('ContainersRunning', 0),
                        'containers_paused': info.get('ContainersPaused', 0),
                        'containers_stopped': info.get('ContainersStopped', 0),
                        'images': info.get('Images', 0),
                        'n_cpus': info.get('NCPU', 0),
                        'mem_total': info.get('MemTotal', 0),
                    }
                ))
            except Exception as e:
                logger.error(f"Error getting Docker system info: {e}")

        except docker.errors.DockerException as e:
            logger.error(f"Docker error during gather: {e}")
        except Exception as e:
            logger.error(f"Unexpected error in Docker gather: {e}")

        # Apply filters
        return self._apply_filters(metrics)