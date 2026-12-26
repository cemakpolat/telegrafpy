"""
Plugin Lifecycle Management
Handles plugin state transitions and initialization
"""

import logging
import threading
import time
from enum import Enum
from typing import Dict, Optional, Any


class PluginState(Enum):
    """Plugin runtime state enumeration"""
    UNINITIALIZED = "uninitialized"
    INITIALIZED = "initialized"
    RUNNING = "running"
    STOPPED = "stopped"
    ERROR = "error"


class PluginLifecycle:
    """
    Manages plugin lifecycle state transitions and initialization.
    Thread-safe state tracking for all registered plugins.
    """

    def __init__(self):
        """Initialize the plugin lifecycle manager"""
        self._states: Dict[str, PluginState] = {}
        self._start_times: Dict[str, float] = {}
        self._error_messages: Dict[str, str] = {}
        self._lock = threading.RLock()
        logging.debug("PluginLifecycle initialized")

    def initialize_plugin(self, name: str, plugin: Any, config: Optional[Dict[str, Any]] = None) -> bool:
        """
        Initialize a plugin with the given configuration.

        Args:
            name: Plugin identifier
            plugin: Plugin instance to initialize
            config: Configuration dictionary for initialization

        Returns:
            True if initialization succeeded, False otherwise
        """
        error = None
        if hasattr(plugin, 'initialize'):
            try:
                plugin.initialize(config or {})  # outside the lock: it may block
            except Exception as e:
                error = e

        with self._lock:
            try:
                if error:
                    raise error

                self._states[name] = PluginState.INITIALIZED
                self._start_times[name] = time.time()
                if name in self._error_messages:
                    del self._error_messages[name]

                logging.info(f"Initialized plugin: {name}")
                return True

            except Exception as e:
                error_msg = str(e)
                self._states[name] = PluginState.ERROR
                self._error_messages[name] = error_msg
                logging.error(f"Failed to initialize plugin {name}: {error_msg}")
                return False

    def start_plugin(self, name: str) -> bool:
        """
        Start a plugin (transition to RUNNING state).

        Args:
            name: Plugin identifier

        Returns:
            True if successfully started, False otherwise
        """
        with self._lock:
            try:
                current_state = self._states.get(name, PluginState.UNINITIALIZED)

                # Can only start from INITIALIZED or STOPPED states
                if current_state not in (PluginState.INITIALIZED, PluginState.STOPPED):
                    logging.warning(
                        f"Cannot start plugin '{name}': current state is {current_state.value}"
                    )
                    return False

                self._states[name] = PluginState.RUNNING
                self._start_times[name] = time.time()
                if name in self._error_messages:
                    del self._error_messages[name]

                logging.info(f"Started plugin: {name}")
                return True

            except Exception as e:
                error_msg = str(e)
                self._states[name] = PluginState.ERROR
                self._error_messages[name] = error_msg
                logging.error(f"Failed to start plugin {name}: {error_msg}")
                return False

    def stop_plugin(self, name: str) -> bool:
        """
        Stop a plugin (transition to STOPPED state).

        Args:
            name: Plugin identifier

        Returns:
            True if successfully stopped, False otherwise
        """
        with self._lock:
            try:
                current_state = self._states.get(name, PluginState.UNINITIALIZED)

                # Can stop from RUNNING, INITIALIZED, or ERROR states
                if current_state not in (PluginState.RUNNING, PluginState.INITIALIZED, PluginState.ERROR):
                    logging.warning(
                        f"Cannot stop plugin '{name}': current state is {current_state.value}"
                    )
                    return False

                self._states[name] = PluginState.STOPPED
                if name in self._error_messages:
                    del self._error_messages[name]

                logging.info(f"Stopped plugin: {name}")
                return True

            except Exception as e:
                error_msg = str(e)
                self._states[name] = PluginState.ERROR
                self._error_messages[name] = error_msg
                logging.error(f"Failed to stop plugin {name}: {error_msg}")
                return False

    def restart_plugin(self, name: str) -> bool:
        """
        Restart a plugin (stop then start).

        Args:
            name: Plugin identifier

        Returns:
            True if successfully restarted, False otherwise
        """
        with self._lock:
            try:
                # First stop the plugin
                if not self.stop_plugin(name):
                    logging.warning(f"Could not stop plugin {name} during restart")
                    return False

                # Then start it again
                if not self.start_plugin(name):
                    logging.warning(f"Could not start plugin {name} during restart")
                    return False

                logging.info(f"Restarted plugin: {name}")
                return True

            except Exception as e:
                error_msg = str(e)
                self._states[name] = PluginState.ERROR
                self._error_messages[name] = error_msg
                logging.error(f"Failed to restart plugin {name}: {error_msg}")
                return False

    def get_state(self, name: str) -> PluginState:
        """
        Get the current state of a plugin.

        Args:
            name: Plugin identifier

        Returns:
            Current PluginState (defaults to UNINITIALIZED if not found)
        """
        with self._lock:
            return self._states.get(name, PluginState.UNINITIALIZED)

    def get_error_message(self, name: str) -> Optional[str]:
        """
        Get the last error message for a plugin (if any).

        Args:
            name: Plugin identifier

        Returns:
            Error message or None if no error
        """
        with self._lock:
            return self._error_messages.get(name)

    def get_uptime(self, name: str) -> float:
        """
        Get the uptime of a plugin in seconds.

        Args:
            name: Plugin identifier

        Returns:
            Uptime in seconds, or 0.0 if plugin hasn't been started
        """
        with self._lock:
            if name not in self._start_times:
                return 0.0
            return time.time() - self._start_times[name]

    def clear_state(self, name: str) -> None:
        """
        Clear all state information for a plugin.

        Args:
            name: Plugin identifier
        """
        with self._lock:
            if name in self._states:
                del self._states[name]
            if name in self._start_times:
                del self._start_times[name]
            if name in self._error_messages:
                del self._error_messages[name]
            logging.debug(f"Cleared state for plugin: {name}")


# Module-level global lifecycle manager
_global_lifecycle = PluginLifecycle()


def get_global_lifecycle() -> PluginLifecycle:
    """Get the global plugin lifecycle manager instance."""
    return _global_lifecycle
