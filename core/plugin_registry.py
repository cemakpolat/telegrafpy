"""
Plugin Registry for instance management
Handles runtime plugin registration, lookup, and lifecycle tracking
"""

import logging
import threading
from typing import Dict, List, Optional, Any


class PluginRegistry:
    """
    Thread-safe registry for managing plugin instances.
    Stores and retrieves plugin instances by name and type.
    """

    def __init__(self):
        """Initialize the plugin registry"""
        self._plugins: Dict[str, Any] = {}
        self._plugin_types: Dict[str, str] = {}  # Maps plugin name to its type (input, output, processor, aggregator)
        self._lock = threading.RLock()
        logging.debug("PluginRegistry initialized")

    def register(self, name: str, plugin: Any, plugin_type: str) -> None:
        """
        Register a plugin instance.

        Args:
            name: Unique identifier for the plugin
            plugin: Plugin instance to register
            plugin_type: Type of plugin ("input", "output", "processor", "aggregator")
        """
        with self._lock:
            if name in self._plugins:
                logging.warning(f"Overwriting existing plugin: {name}")
            self._plugins[name] = plugin
            self._plugin_types[name] = plugin_type
            logging.debug(f"Registered plugin '{name}' of type '{plugin_type}'")

    def get(self, name: str) -> Optional[Any]:
        """
        Retrieve a plugin instance by name.

        Args:
            name: Plugin identifier

        Returns:
            Plugin instance or None if not found
        """
        with self._lock:
            return self._plugins.get(name)

    def list_all(self) -> Dict[str, Any]:
        """
        Get all registered plugin instances.

        Returns:
            Dictionary mapping plugin names to instances
        """
        with self._lock:
            return self._plugins.copy()

    def get_by_type(self, plugin_type: str) -> List[Any]:
        """
        Get all plugins of a specific type.

        Args:
            plugin_type: Type filter ("input", "output", "processor", "aggregator")

        Returns:
            List of plugin instances matching the type
        """
        with self._lock:
            return [
                plugin
                for name, plugin in self._plugins.items()
                if self._plugin_types.get(name) == plugin_type
            ]

    def unregister(self, name: str) -> bool:
        """
        Remove a plugin from the registry.

        Args:
            name: Plugin identifier

        Returns:
            True if plugin was removed, False if it didn't exist
        """
        with self._lock:
            if name in self._plugins:
                del self._plugins[name]
                if name in self._plugin_types:
                    del self._plugin_types[name]
                logging.debug(f"Unregistered plugin: {name}")
                return True
            return False

    def exists(self, name: str) -> bool:
        """
        Check if a plugin is registered.

        Args:
            name: Plugin identifier

        Returns:
            True if plugin exists, False otherwise
        """
        with self._lock:
            return name in self._plugins

    def get_type(self, name: str) -> Optional[str]:
        """
        Get the type of a registered plugin.

        Args:
            name: Plugin identifier

        Returns:
            Plugin type or None if not found
        """
        with self._lock:
            return self._plugin_types.get(name)


# Module-level global registry
_global_registry = PluginRegistry()


def get_global_registry() -> PluginRegistry:
    """Get the global plugin registry instance."""
    return _global_registry
