# plugins/inputs/network_input_advanced.py
"""
Advanced Network Interface Monitoring Input Plugin
Monitors network interfaces and computes bandwidth metrics
"""

import logging
import threading
import time
from typing import Optional, List, Dict, Any
from base import Metric, InputPlugin

logger = logging.getLogger(__name__)


class NetworkInput(InputPlugin):
    """
    Network interface monitoring plugin.

    Features:
    - Per-interface statistics (bytes, packets, errors, drops)
    - Optional rate calculations (bytes/sec, packets/sec)
    - Monitor all interfaces or specific ones
    - Delta-based rate calculation
    - Thread-safe operation
    """

    def __init__(self,
                 interfaces: Optional[List[str]] = None,
                 monitor_all: bool = False,
                 compute_rates: bool = False,
                 rate_interval: float = 1.0,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        """
        Initialize network input plugin.

        Args:
            interfaces: List of interface names to monitor (e.g., ["eth0", "wlan0"])
            monitor_all: Monitor all interfaces (overrides interfaces list)
            compute_rates: Calculate bytes/sec and packets/sec rates
            rate_interval: Interval for rate calculation in seconds
            namespace: Optional namespace for metrics
            namedrop: Optional name drop filter
            fielddrop: Optional field drop filter
            fieldpass: Optional field pass filter
        """
        self.interfaces = interfaces or []
        self.monitor_all = monitor_all
        self.compute_rates = compute_rates
        self.rate_interval = rate_interval
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        self._lock = threading.RLock()
        self._last_stats: Dict[str, Dict[str, Any]] = {}
        self._last_read_time = 0

        # Try to import psutil
        try:
            import psutil
            self._psutil = psutil
            self._use_psutil = True
            logger.info("NetworkInput using psutil for network monitoring")
        except ImportError:
            self._use_psutil = False
            logger.warning("psutil not available, will attempt /proc/net parsing on Linux")

    def _get_interfaces_to_monitor(self) -> List[str]:
        """Get list of interfaces to monitor."""
        if self.monitor_all:
            # Get all available interfaces
            if self._use_psutil:
                try:
                    return list(self._psutil.net_if_stats().keys())
                except Exception as e:
                    logger.warning(f"Failed to get interface list from psutil: {e}")
                    return []
            else:
                # Try to read from /proc/net/dev
                try:
                    import os
                    interfaces = []
                    if os.path.exists('/proc/net/dev'):
                        with open('/proc/net/dev', 'r') as f:
                            for line in f:
                                if ':' in line:
                                    interfaces.append(line.split(':')[0].strip())
                    return interfaces
                except Exception as e:
                    logger.warning(f"Failed to get interface list from /proc/net: {e}")
                    return []
        else:
            return self.interfaces

    def _gather_with_psutil(self) -> List[Metric]:
        """Gather network metrics using psutil."""
        metrics = []

        try:
            interfaces = self._get_interfaces_to_monitor()

            if not interfaces:
                logger.warning("No network interfaces found or configured")
                return metrics

            io_counters = self._psutil.net_io_counters(pernic=True)

            for iface in interfaces:
                if iface not in io_counters:
                    continue

                stats = io_counters[iface]

                fields = {
                    'bytes_sent': stats.bytes_sent,
                    'bytes_recv': stats.bytes_recv,
                    'packets_sent': stats.packets_out,
                    'packets_recv': stats.packets_in,
                    'errors_in': stats.errin,
                    'errors_out': stats.errout,
                    'dropped_in': stats.dropin,
                    'dropped_out': stats.dropout,
                }

                # Compute rates if configured
                if self.compute_rates:
                    current_time = time.time()
                    if iface in self._last_stats and self._last_read_time > 0:
                        last = self._last_stats[iface]
                        time_delta = current_time - self._last_read_time

                        if time_delta > 0:
                            fields['bytes_sent_per_sec'] = (stats.bytes_sent - last['bytes_sent']) / time_delta
                            fields['bytes_recv_per_sec'] = (stats.bytes_recv - last['bytes_recv']) / time_delta
                            fields['packets_sent_per_sec'] = (stats.packets_out - last['packets_sent']) / time_delta
                            fields['packets_recv_per_sec'] = (stats.packets_in - last['packets_recv']) / time_delta

                    self._last_stats[iface] = {
                        'bytes_sent': stats.bytes_sent,
                        'bytes_recv': stats.bytes_recv,
                        'packets_sent': stats.packets_out,
                        'packets_recv': stats.packets_in,
                    }
                    self._last_read_time = current_time

                metric = Metric(
                    name="network_interface",
                    tags={"interface": iface},
                    fields=fields,
                )
                metrics.append(metric)

        except Exception as e:
            logger.error(f"Error gathering network metrics with psutil: {e}")

        return metrics

    def _gather_with_proc(self) -> List[Metric]:
        """Gather network metrics from /proc/net/dev (Linux fallback)."""
        metrics = []

        try:
            import os

            if not os.path.exists('/proc/net/dev'):
                logger.warning("/proc/net/dev not found")
                return metrics

            interfaces = self._get_interfaces_to_monitor()

            with open('/proc/net/dev', 'r') as f:
                lines = f.readlines()

            # Skip header lines
            for line in lines[2:]:
                parts = line.split()
                if ':' not in line:
                    continue

                iface_name = line.split(':')[0].strip()

                # Check if this interface should be monitored
                if interfaces and iface_name not in interfaces:
                    continue

                # Parse fields: bytes_recv, packets_recv, errin, dropin, fifo, frame,
                #               compressed, multicast, bytes_sent, packets_sent, errout,
                #               dropout, fifo, colls, carrier, compressed
                if len(parts) < 16:
                    continue

                try:
                    fields = {
                        'bytes_recv': int(parts[1]),
                        'packets_recv': int(parts[2]),
                        'errors_in': int(parts[3]),
                        'dropped_in': int(parts[4]),
                        'bytes_sent': int(parts[9]),
                        'packets_sent': int(parts[10]),
                        'errors_out': int(parts[11]),
                        'dropped_out': int(parts[12]),
                    }

                    # Compute rates if configured
                    if self.compute_rates:
                        current_time = time.time()
                        if iface_name in self._last_stats and self._last_read_time > 0:
                            last = self._last_stats[iface_name]
                            time_delta = current_time - self._last_read_time

                            if time_delta > 0:
                                fields['bytes_sent_per_sec'] = (fields['bytes_sent'] - last['bytes_sent']) / time_delta
                                fields['bytes_recv_per_sec'] = (fields['bytes_recv'] - last['bytes_recv']) / time_delta
                                fields['packets_sent_per_sec'] = (fields['packets_sent'] - last['packets_sent']) / time_delta
                                fields['packets_recv_per_sec'] = (fields['packets_recv'] - last['packets_recv']) / time_delta

                        self._last_stats[iface_name] = {
                            'bytes_sent': fields['bytes_sent'],
                            'bytes_recv': fields['bytes_recv'],
                            'packets_sent': fields['packets_sent'],
                            'packets_recv': fields['packets_recv'],
                        }
                        self._last_read_time = current_time

                    metric = Metric(
                        name="network_interface",
                        tags={"interface": iface_name},
                        fields=fields,
                    )
                    metrics.append(metric)

                except (ValueError, IndexError) as e:
                    logger.debug(f"Error parsing interface {iface_name}: {e}")
                    continue

        except Exception as e:
            logger.error(f"Error gathering network metrics from /proc/net: {e}")

        return metrics

    def gather(self) -> List[Metric]:
        """Gather network interface metrics."""
        with self._lock:
            if self._use_psutil:
                return self._gather_with_psutil()
            else:
                return self._gather_with_proc()
