"""
Plugin Health Monitoring
Tracks plugin health status and maintains check history
"""

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any
from collections import deque

from .plugin_lifecycle import PluginState


@dataclass
class PluginHealth:
    """Health status snapshot for a plugin"""
    name: str
    state: PluginState
    last_check: float
    healthy: bool
    error_msg: Optional[str] = None
    uptime_seconds: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        """Convert health status to dictionary"""
        return {
            "name": self.name,
            "state": self.state.value,
            "last_check": self.last_check,
            "healthy": self.healthy,
            "error_msg": self.error_msg,
            "uptime_seconds": self.uptime_seconds,
        }


class PluginHealthMonitor:
    """
    Monitors plugin health status.
    Maintains health check history and provides aggregate health information.
    """

    DEFAULT_HISTORY_SIZE = 10

    def __init__(self, history_size: int = DEFAULT_HISTORY_SIZE):
        """
        Initialize the health monitor.

        Args:
            history_size: Number of health checks to retain per plugin
        """
        self._plugins: Dict[str, Any] = {}  # Map of plugin name to instance
        self._lifecycle = None  # Reference to PluginLifecycle (set externally)
        self._health_history: Dict[str, deque] = {}  # Circular buffers of PluginHealth
        self._history_size = history_size
        self._lock = threading.RLock()
        logging.debug("PluginHealthMonitor initialized")

    def set_lifecycle(self, lifecycle: Any) -> None:
        """
        Set the lifecycle manager reference.

        Args:
            lifecycle: PluginLifecycle instance to query state and uptime
        """
        with self._lock:
            self._lifecycle = lifecycle

    def register_plugin(self, name: str, plugin: Any) -> None:
        """
        Register a plugin for health monitoring.

        Args:
            name: Plugin identifier
            plugin: Plugin instance
        """
        with self._lock:
            self._plugins[name] = plugin
            if name not in self._health_history:
                self._health_history[name] = deque(maxlen=self._history_size)
            logging.debug(f"Registered plugin for health monitoring: {name}")

    def check_plugin(self, name: str) -> Optional[PluginHealth]:
        """
        Check the health status of a single plugin.

        Args:
            name: Plugin identifier

        Returns:
            PluginHealth snapshot or None if plugin not found
        """
        with self._lock:
            if name not in self._plugins:
                logging.warning(f"Plugin not found for health check: {name}")
                return None

            plugin = self._plugins[name]
            timestamp = time.time()

            try:
                # Get current state and uptime from lifecycle
                state = PluginState.UNINITIALIZED
                uptime = 0.0

                if self._lifecycle:
                    state = self._lifecycle.get_state(name)
                    uptime = self._lifecycle.get_uptime(name)

                # Check if plugin has a custom health_check method
                is_healthy = True
                error_msg = None

                if hasattr(plugin, 'health_check'):
                    try:
                        is_healthy = plugin.health_check()
                    except Exception as e:
                        is_healthy = False
                        error_msg = str(e)
                else:
                    # Default health check: plugin is healthy if it's RUNNING
                    is_healthy = state == PluginState.RUNNING

                # Create health snapshot
                health = PluginHealth(
                    name=name,
                    state=state,
                    last_check=timestamp,
                    healthy=is_healthy,
                    error_msg=error_msg,
                    uptime_seconds=uptime,
                )

                # Store in history
                self._health_history[name].append(health)

                logging.debug(
                    f"Health check for {name}: healthy={is_healthy}, "
                    f"state={state.value}, uptime={uptime:.1f}s"
                )
                return health

            except Exception as e:
                error_msg = f"Health check failed: {str(e)}"
                health = PluginHealth(
                    name=name,
                    state=PluginState.ERROR,
                    last_check=timestamp,
                    healthy=False,
                    error_msg=error_msg,
                    uptime_seconds=0.0,
                )
                self._health_history[name].append(health)
                logging.error(f"Error checking health of {name}: {e}")
                return health

    def check_all(self) -> Dict[str, PluginHealth]:
        """
        Check health status of all registered plugins.

        Returns:
            Dictionary mapping plugin names to PluginHealth snapshots
        """
        with self._lock:
            result = {}
            for name in self._plugins.keys():
                health = self.check_plugin(name)
                if health:
                    result[name] = health
            return result

    def get_history(self, name: str) -> List[PluginHealth]:
        """
        Get health check history for a plugin.

        Args:
            name: Plugin identifier

        Returns:
            List of PluginHealth snapshots (oldest first), or empty list if not found
        """
        with self._lock:
            if name not in self._health_history:
                return []
            return list(self._health_history[name])

    def get_latest_health(self, name: str) -> Optional[PluginHealth]:
        """
        Get the most recent health check for a plugin.

        Args:
            name: Plugin identifier

        Returns:
            Latest PluginHealth or None if not found
        """
        with self._lock:
            if name not in self._health_history or not self._health_history[name]:
                return None
            return self._health_history[name][-1]

    def clear_history(self, name: str) -> None:
        """
        Clear health check history for a plugin.

        Args:
            name: Plugin identifier
        """
        with self._lock:
            if name in self._health_history:
                self._health_history[name].clear()
            logging.debug(f"Cleared health history for plugin: {name}")

    def unregister_plugin(self, name: str) -> None:
        """
        Unregister a plugin from health monitoring.

        Args:
            name: Plugin identifier
        """
        with self._lock:
            if name in self._plugins:
                del self._plugins[name]
            if name in self._health_history:
                del self._health_history[name]
            logging.debug(f"Unregistered plugin from health monitoring: {name}")


# Module-level global health monitor
_global_health_monitor = PluginHealthMonitor()


def get_global_health_monitor() -> PluginHealthMonitor:
    """Get the global plugin health monitor instance."""
    return _global_health_monitor
