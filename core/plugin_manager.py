"""
Plugin Lifecycle Management
Handles plugin registration, health monitoring, and dynamic management
"""

import asyncio
import logging
import threading
import time
import importlib
import inspect
from typing import Dict, List, Any, Optional, Type, Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from base import InputPlugin, OutputPlugin, Processor, AggregatorPlugin, Metric, hide_secrets
from core.secret_manager import unresolved
from .plugin_registry import PluginRegistry as InstanceRegistry, get_global_registry
from .plugin_lifecycle import PluginLifecycle, PluginState as LifecycleState, get_global_lifecycle
from .plugin_health_monitor import PluginHealthMonitor, get_global_health_monitor


class PluginState(Enum):
    """Plugin states (for backward compatibility)"""
    INITIALIZING = "initializing"
    RUNNING = "running"
    PAUSED = "paused"
    ERROR = "error"
    STOPPED = "stopped"


@dataclass
class PluginInfo:
    """Plugin information and metadata"""
    name: str
    plugin_type: str  # input, output, processor, aggregator
    class_name: str
    state: PluginState
    instance: Any
    config: Dict[str, Any]
    last_health_check: float = 0.0
    error_count: int = 0
    last_error: str = ""
    metrics_processed: int = 0
    start_time: float = 0.0


class HealthChecker:
    """Plugin health monitoring"""

    def __init__(self, check_interval: float = 30.0):
        self.check_interval = check_interval
        self.health_checks: Dict[str, Callable] = {}
        self.failures: Dict[str, int] = {}  # failed checks in a row; no entry: not checked yet
        self.timeout = 5.0  # seconds; a check that takes longer counts as failed
        self._checks: Dict[str, threading.Thread] = {}  # the latest check of each plugin
        self._running = False
        self._thread: Optional[threading.Thread] = None

    def register_plugin(self, plugin_name: str, health_check: Optional[Callable] = None):
        """Register a plugin for health monitoring, if it has a check of its own"""
        self.unregister_plugin(plugin_name)
        if health_check:
            self.health_checks[plugin_name] = health_check

    def unregister_plugin(self, plugin_name: str):
        self.health_checks.pop(plugin_name, None)
        self.failures.pop(plugin_name, None)
        self._checks.pop(plugin_name, None)

    def passed(self, plugin_name: str) -> bool:
        """False if the plugin has a check that failed or has not run yet"""
        return plugin_name not in self.health_checks or self.failures.get(plugin_name) == 0

    def start(self):
        """Start health monitoring"""
        self._running = True
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._health_check_worker,
            name="PluginHealthChecker",
            daemon=True
        )
        self._thread.start()
        logging.info("Plugin health checker started")

    def stop(self):
        """Stop health monitoring"""
        self._running = False
        if self._thread:
            self._stop_event.set()
            self._thread.join(timeout=5.0)
        logging.info("Plugin health checker stopped")

    def check_all(self):
        """Check all plugins at the same time, so that one that hangs does not stop the others"""
        started = {}
        for plugin_name, health_check in list(self.health_checks.items()):
            thread = self._checks.get(plugin_name)
            if thread is None or not thread.is_alive():  # no second check while one hangs
                thread = threading.Thread(target=self._check, args=(plugin_name, health_check),
                                          name=f"HealthCheck-{plugin_name}", daemon=True)
                self._checks[plugin_name] = thread
                thread.start()
            started[plugin_name] = thread
        deadline = time.monotonic() + self.timeout
        for plugin_name, thread in started.items():
            thread.join(max(0, deadline - time.monotonic()))
            if thread.is_alive() and self._checks.get(plugin_name) is thread:  # not replaced meanwhile
                logging.warning(f"Health check of {plugin_name} has not answered within {self.timeout:g}s")
                self.failures[plugin_name] = self.failures.get(plugin_name, 0) + 1

    def _check(self, plugin_name: str, health_check: Callable):
        try:
            is_healthy = health_check()
            if not is_healthy:
                logging.warning(f"Plugin {plugin_name} failed health check")
        except Exception as e:
            is_healthy = False
            logging.error(f"Health check error for {plugin_name}: {hide_secrets(str(e))}")
        if self._checks.get(plugin_name) is threading.current_thread():  # not replaced meanwhile
            self.failures[plugin_name] = 0 if is_healthy else self.failures.get(plugin_name, 0) + 1

    def _health_check_worker(self):
        """Background health check worker"""
        while self._running:
            try:
                self.check_all()
                self._stop_event.wait(self.check_interval)

            except Exception as e:
                logging.error(f"Health checker error: {e}")
                time.sleep(1.0)


class PluginRegistry:
    """Registry for plugin discovery and management"""

    def __init__(self):
        self.registered_inputs: Dict[str, Type[InputPlugin]] = {}
        self.registered_outputs: Dict[str, Type[OutputPlugin]] = {}
        self.registered_processors: Dict[str, Type[Processor]] = {}
        self.registered_aggregators: Dict[str, Type[AggregatorPlugin]] = {}

    def register_input(self, name: str, plugin_class: Type[InputPlugin]):
        """Register an input plugin"""
        self.registered_inputs[name] = plugin_class
        logging.debug(f"Registered input plugin: {name}")

    def register_output(self, name: str, plugin_class: Type[OutputPlugin]):
        """Register an output plugin"""
        self.registered_outputs[name] = plugin_class
        logging.debug(f"Registered output plugin: {name}")

    def register_processor(self, name: str, plugin_class: Type[Processor]):
        """Register a processor plugin"""
        self.registered_processors[name] = plugin_class
        logging.debug(f"Registered processor plugin: {name}")

    def register_aggregator(self, name: str, plugin_class: Type[AggregatorPlugin]):
        """Register an aggregator plugin"""
        self.registered_aggregators[name] = plugin_class
        logging.debug(f"Registered aggregator plugin: {name}")

    def get_input_class(self, name: str) -> Optional[Type[InputPlugin]]:
        """Get input plugin class by name"""
        return self.registered_inputs.get(name)

    def get_output_class(self, name: str) -> Optional[Type[OutputPlugin]]:
        """Get output plugin class by name"""
        return self.registered_outputs.get(name)

    def get_processor_class(self, name: str) -> Optional[Type[Processor]]:
        """Get processor plugin class by name"""
        return self.registered_processors.get(name)

    def get_aggregator_class(self, name: str) -> Optional[Type[AggregatorPlugin]]:
        """Get aggregator plugin class by name"""
        return self.registered_aggregators.get(name)

    def discover_plugins(self, plugin_dir: str = "plugins"):
        """Automatically discover and register plugins"""
        plugin_path = Path(plugin_dir)
        if not plugin_path.is_absolute():
            # Relative to the installation, not the current working directory
            plugin_path = Path(__file__).resolve().parent.parent / plugin_dir

        if not plugin_path.exists():
            logging.warning(f"Plugin directory {plugin_dir} not found")
            return

        # Discover input plugins
        self._discover_plugin_type(plugin_path / "inputs", "input")

        # Discover output plugins
        self._discover_plugin_type(plugin_path / "outputs", "output")

        # Discover processor plugins
        self._discover_plugin_type(plugin_path / "processors", "processor")

        # Discover aggregator plugins
        self._discover_plugin_type(plugin_path / "aggregators", "aggregator")

        logging.info(f"Plugin discovery complete: "
                    f"{len(self.registered_inputs)} inputs, "
                    f"{len(self.registered_outputs)} outputs, "
                    f"{len(self.registered_processors)} processors, "
                    f"{len(self.registered_aggregators)} aggregators")

    def _discover_plugin_type(self, plugin_type_path: Path, plugin_type: str):
        """Discover plugins of a specific type"""
        if not plugin_type_path.exists():
            return

        # Sorted, because the last of two classes with the same name wins: network_input
        # over network_input_advanced, whatever order the file system has
        for plugin_file in sorted(plugin_type_path.glob("*.py"), reverse=True):
            if plugin_file.name.startswith("__"):
                continue

            try:
                # Import module
                module_name = f"plugins.{plugin_type}s.{plugin_file.stem}"
                module = importlib.import_module(module_name)

                # Find plugin classes
                for name, obj in inspect.getmembers(module, inspect.isclass):
                    if self._is_plugin_class(obj, plugin_type):
                        plugin_name = name.lower().replace("plugin", "").replace(plugin_type, "")
                        self._register_discovered_plugin(plugin_name, obj, plugin_type)

            except Exception as e:
                logging.error(f"Error discovering plugin {plugin_file}: {e}")

    def _is_plugin_class(self, cls: Type, plugin_type: str) -> bool:
        """Check if class is a valid plugin of given type"""
        if plugin_type == "input":
            return (issubclass(cls, InputPlugin) and
                   cls != InputPlugin and
                   hasattr(cls, 'gather'))
        elif plugin_type == "output":
            return (issubclass(cls, OutputPlugin) and
                   cls != OutputPlugin and
                   hasattr(cls, 'write'))
        elif plugin_type == "processor":
            return (issubclass(cls, Processor) and
                   cls != Processor and
                   hasattr(cls, 'process'))
        elif plugin_type == "aggregator":
            return (issubclass(cls, AggregatorPlugin) and
                   cls != AggregatorPlugin and
                   hasattr(cls, 'aggregate'))
        return False

    def _register_discovered_plugin(self, name: str, plugin_class: Type, plugin_type: str):
        """Register a discovered plugin"""
        if plugin_type == "input":
            self.register_input(name, plugin_class)
        elif plugin_type == "output":
            self.register_output(name, plugin_class)
        elif plugin_type == "processor":
            self.register_processor(name, plugin_class)
        elif plugin_type == "aggregator":
            self.register_aggregator(name, plugin_class)


# Config keys every plugin may carry; the agent applies them (see agent._apply_common_config)
AGENT_KEYS = {"interval", "namepass", "namedrop", "tagpass", "tagdrop", "namespace", "fieldpass", "fielddrop",
              "process_timeout"}


class PluginManager:
    """Comprehensive plugin lifecycle management"""

    def __init__(self, enable_health_checks: bool = True, health_check_interval: float = 30.0):
        # Legacy registry for plugin class discovery
        self.registry = PluginRegistry()

        # New refactored components (SOLID architecture)
        self.instance_registry = InstanceRegistry()
        self.lifecycle = PluginLifecycle()
        self.health_monitor = PluginHealthMonitor()

        # Connect health monitor to lifecycle for state querying
        self.health_monitor.set_lifecycle(self.lifecycle)

        # Legacy: plugins dict and health checker for backward compatibility
        self.plugins: Dict[str, PluginInfo] = {}
        self.enable_health_checks = enable_health_checks
        self.health_checker = HealthChecker(health_check_interval) if enable_health_checks else None

        # Plugin coordination
        self._lock = threading.RLock()
        self._shutdown_event = threading.Event()

        logging.info("PluginManager initialized")

    def start(self):
        """Start the plugin manager"""
        # Discover plugins automatically
        self.registry.discover_plugins()

        # Start health checker
        if self.health_checker:
            self.health_checker.start()

        logging.info("PluginManager started")

    def stop(self, timeout: float = 10.0):
        """Stop the plugin manager and all plugins, all at once: one that hangs while it
        closes does not keep the others from closing"""
        logging.info("Stopping PluginManager...")

        self._shutdown_event.set()

        def stop_plugin(name, info):
            try:
                self._stop_plugin(info)
            except Exception as e:
                logging.error(f"Error stopping plugin {name}: {e}")

        threads = {name: threading.Thread(target=stop_plugin, args=(name, info), daemon=True)
                   for name, info in self.get_all_plugins().items()}
        if self.health_checker:
            threads["health checker"] = threading.Thread(target=self.health_checker.stop, daemon=True)
        for thread in threads.values():
            thread.start()
        deadline = time.monotonic() + timeout
        for name, thread in threads.items():
            thread.join(max(0, deadline - time.monotonic()))
            if thread.is_alive():
                logging.error(f"Closing {name} takes too long, leaving it behind")

        logging.info("PluginManager stopped")

    def create_input_plugin(self, plugin_type: str, name: str, config: Dict[str, Any]) -> Optional[InputPlugin]:
        """Create and register an input plugin"""
        plugin_class = self.registry.get_input_class(plugin_type)
        if not plugin_class:
            logging.error(f"Unknown input plugin type: {plugin_type}")
            return None

        try:
            # Create plugin instance
            instance = self._create_plugin_instance(plugin_class, config)

            # Register with new instance registry
            self.instance_registry.register(name, instance, "input")

            # Initialize plugin
            self.lifecycle.initialize_plugin(name, instance, config)

            # Register for health monitoring
            self.health_monitor.register_plugin(name, instance)

            # Start plugin
            self.lifecycle.start_plugin(name)

            # Legacy: Register plugin (for backward compatibility)
            plugin_info = PluginInfo(
                name=name,
                plugin_type="input",
                class_name=plugin_class.__name__,
                state=PluginState.RUNNING,
                instance=instance,
                config=config,
                start_time=time.time()
            )

            with self._lock:
                self.plugins[name] = plugin_info

            # Register for legacy health monitoring
            if self.health_checker:
                health_check = getattr(instance, 'is_healthy', None)
                self.health_checker.register_plugin(name, health_check)

            logging.info(f"Created input plugin: {name} ({plugin_type})")
            return instance

        except Exception as e:
            logging.error(f"Failed to create input plugin {name}: {e}")
            # Clean up on failure
            self.instance_registry.unregister(name)
            self.lifecycle.clear_state(name)
            self.health_monitor.unregister_plugin(name)
            return None

    def create_output_plugin(self, plugin_type: str, name: str, config: Dict[str, Any]) -> Optional[OutputPlugin]:
        """Create and register an output plugin"""
        plugin_class = self.registry.get_output_class(plugin_type)
        if not plugin_class:
            logging.error(f"Unknown output plugin type: {plugin_type}")
            return None

        try:
            # Create plugin instance
            instance = self._create_plugin_instance(plugin_class, config)

            # Register with new instance registry
            self.instance_registry.register(name, instance, "output")

            # Initialize plugin
            self.lifecycle.initialize_plugin(name, instance, config)

            # Register for health monitoring
            self.health_monitor.register_plugin(name, instance)

            # Start plugin
            self.lifecycle.start_plugin(name)

            # Legacy: Register plugin (for backward compatibility)
            plugin_info = PluginInfo(
                name=name,
                plugin_type="output",
                class_name=plugin_class.__name__,
                state=PluginState.RUNNING,
                instance=instance,
                config=config,
                start_time=time.time()
            )

            with self._lock:
                self.plugins[name] = plugin_info

            # Register for legacy health monitoring
            if self.health_checker:
                health_check = getattr(instance, 'is_healthy', None)
                self.health_checker.register_plugin(name, health_check)

            logging.info(f"Created output plugin: {name} ({plugin_type})")
            return instance

        except Exception as e:
            logging.error(f"Failed to create output plugin {name}: {e}")
            # Clean up on failure
            self.instance_registry.unregister(name)
            self.lifecycle.clear_state(name)
            self.health_monitor.unregister_plugin(name)
            return None

    def create_processor_plugin(self, plugin_type: str, name: str, config: Dict[str, Any]) -> Optional[Processor]:
        """Create and register a processor plugin"""
        plugin_class = self.registry.get_processor_class(plugin_type)
        if not plugin_class:
            logging.error(f"Unknown processor plugin type: {plugin_type}")
            return None

        try:
            # Create plugin instance
            instance = self._create_plugin_instance(plugin_class, config)

            # Register with new instance registry
            self.instance_registry.register(name, instance, "processor")

            # Initialize plugin
            self.lifecycle.initialize_plugin(name, instance, config)

            # Register for health monitoring
            self.health_monitor.register_plugin(name, instance)

            # Start plugin
            self.lifecycle.start_plugin(name)

            # Legacy: Register plugin (for backward compatibility)
            plugin_info = PluginInfo(
                name=name,
                plugin_type="processor",
                class_name=plugin_class.__name__,
                state=PluginState.RUNNING,
                instance=instance,
                config=config,
                start_time=time.time()
            )

            with self._lock:
                self.plugins[name] = plugin_info

            logging.info(f"Created processor plugin: {name} ({plugin_type})")
            return instance

        except Exception as e:
            logging.error(f"Failed to create processor plugin {name}: {e}")
            # Clean up on failure
            self.instance_registry.unregister(name)
            self.lifecycle.clear_state(name)
            self.health_monitor.unregister_plugin(name)
            return None

    def create_aggregator_plugin(self, plugin_type: str, name: str, config: Dict[str, Any]) -> Optional[AggregatorPlugin]:
        """Create and register an aggregator plugin"""
        plugin_class = self.registry.get_aggregator_class(plugin_type)
        if not plugin_class:
            logging.error(f"Unknown aggregator plugin type: {plugin_type}")
            return None

        try:
            # Create plugin instance
            instance = self._create_plugin_instance(plugin_class, config)

            # Register with new instance registry
            self.instance_registry.register(name, instance, "aggregator")

            # Initialize plugin
            self.lifecycle.initialize_plugin(name, instance, config)

            # Register for health monitoring
            self.health_monitor.register_plugin(name, instance)

            # Start plugin
            self.lifecycle.start_plugin(name)

            # Legacy: Register plugin (for backward compatibility)
            plugin_info = PluginInfo(
                name=name,
                plugin_type="aggregator",
                class_name=plugin_class.__name__,
                state=PluginState.RUNNING,
                instance=instance,
                config=config,
                start_time=time.time()
            )

            with self._lock:
                self.plugins[name] = plugin_info

            logging.info(f"Created aggregator plugin: {name} ({plugin_type})")
            return instance

        except Exception as e:
            logging.error(f"Failed to create aggregator plugin {name}: {e}")
            # Clean up on failure
            self.instance_registry.unregister(name)
            self.lifecycle.clear_state(name)
            self.health_monitor.unregister_plugin(name)
            return None

    def _create_plugin_instance(self, plugin_class: Type, config: Dict[str, Any]):
        """Create plugin instance with proper parameter binding"""
        return plugin_class(**self.bind_config(plugin_class, config))

    def bind_config(self, plugin_class: Type, config: Dict[str, Any], strict: bool = False) -> Dict[str, Any]:
        """Map config onto the constructor's parameters without instantiating.
        Raises ValueError if a required parameter is missing, with strict also if one is unknown."""
        if missing := unresolved(config):  # else the reference itself would be sent as the password
            raise ValueError(f"secret not found: {', '.join(missing)}")
        if issubclass(plugin_class, InputPlugin) and "interval" in config:
            interval = config["interval"]
            if isinstance(interval, bool) or not isinstance(interval, (int, float)) or not interval > 0:
                raise ValueError(f"interval must be a number of seconds above 0, got {interval!r}")
        # Applied by the agent, never passed on (see agent._limit_process_time)
        if "process_timeout" in config:
            limit = config["process_timeout"]
            if not issubclass(plugin_class, Processor):
                raise ValueError("process_timeout is only supported for processors")
            if isinstance(limit, bool) or not isinstance(limit, (int, float)) or limit <= 0:
                raise ValueError(f"process_timeout must be a number of seconds above 0, got {limit!r}")
            config = {k: v for k, v in config.items() if k != "process_timeout"}

        # Get constructor signature
        sig = inspect.signature(plugin_class.__init__)

        params = sig.parameters.values()
        # object.__init__ claims to take any argument, but takes none
        accepts_kwargs = (plugin_class.__init__ is not object.__init__
                          and any(p.kind is p.VAR_KEYWORD for p in params))

        valid_params = {}
        for param in params:
            if param.name == 'self' or param.kind in (param.VAR_KEYWORD, param.VAR_POSITIONAL):
                continue

            if param.name in config:
                valid_params[param.name] = config[param.name]
            elif param.default == inspect.Parameter.empty:
                # Required parameter missing
                raise ValueError(f"Required parameter '{param.name}' missing for {plugin_class.__name__}")

        extra = {k: v for k, v in config.items() if k not in valid_params}
        if accepts_kwargs:
            valid_params.update(extra)
        else:
            # AGENT_KEYS are applied by the agent itself (agent), not the plugin
            unknown = set(extra) - AGENT_KEYS
            if issubclass(plugin_class, AggregatorPlugin):
                unknown |= set(extra) & {"fieldpass", "fielddrop"}  # aggregators apply these themselves
            unknown = sorted(unknown)
            if unknown and strict:
                raise ValueError(f"unknown settings: {', '.join(unknown)}")
            if unknown:
                logging.warning(f"{plugin_class.__name__}: ignoring unknown config keys: {', '.join(unknown)}")

        return valid_params

    def pause_plugin(self, name: str) -> bool:
        """Pause a plugin"""
        with self._lock:
            if name not in self.plugins:
                return False

            plugin_info = self.plugins[name]
            if plugin_info.state == PluginState.RUNNING:
                plugin_info.state = PluginState.PAUSED
                logging.info(f"Paused plugin: {name}")
                return True
            return False

    def resume_plugin(self, name: str) -> bool:
        """Resume a paused plugin"""
        with self._lock:
            if name not in self.plugins:
                return False

            plugin_info = self.plugins[name]
            if plugin_info.state == PluginState.PAUSED:
                plugin_info.state = PluginState.RUNNING
                logging.info(f"Resumed plugin: {name}")
                return True
            return False

    def remove_plugin(self, name: str) -> bool:
        """Close a plugin and forget it. (Restarting one means building a new instance
        and swapping it into the pipeline: see TelegrafPyV2.restart_plugin.)"""
        with self._lock:
            plugin_info = self.plugins.pop(name, None)
        if not plugin_info:
            return False
        if self.health_checker:
            self.health_checker.unregister_plugin(name)
        self.health_monitor.unregister_plugin(name)
        try:
            self._stop_plugin(plugin_info)  # outside the lock: close() may block
        except Exception as e:
            logging.error(f"Error closing plugin {name}: {e}")
        # Unless a replacement has taken the name while close() was blocking
        with self._lock:
            if name not in self.plugins:
                self.instance_registry.unregister(name)
                self.lifecycle.clear_state(name)
        logging.info(f"Removed plugin: {name}")
        return True

    def _stop_plugin(self, plugin_info: PluginInfo):
        """Stop a plugin instance"""
        # Call close method if available
        if hasattr(plugin_info.instance, 'close'):
            plugin_info.instance.close()

        # Use new lifecycle manager
        self.lifecycle.stop_plugin(plugin_info.name)

        # Update legacy state
        plugin_info.state = PluginState.STOPPED

    def get_plugin_info(self, name: str) -> Optional[PluginInfo]:
        """Get information about a specific plugin"""
        with self._lock:
            return self.plugins.get(name)

    def get_all_plugins(self) -> Dict[str, PluginInfo]:
        """Get information about all plugins"""
        with self._lock:
            return self.plugins.copy()

    def get_performance_metrics(self) -> Dict[str, Any]:
        """Get plugin performance metrics"""
        with self._lock:
            plugin_stats = {}

            for name, plugin_info in self.plugins.items():
                uptime = time.time() - plugin_info.start_time
                plugin_stats[name] = {
                    "type": plugin_info.plugin_type,
                    "class": plugin_info.class_name,
                    "state": plugin_info.state.value,
                    "uptime_seconds": uptime,
                    "metrics_processed": plugin_info.metrics_processed,
                    "error_count": plugin_info.error_count,
                    "last_error": plugin_info.last_error,
                    "last_health_check": plugin_info.last_health_check
                }

            return {
                "total_plugins": len(self.plugins),
                "running_plugins": len([p for p in self.plugins.values() if p.state == PluginState.RUNNING]),
                "error_plugins": len([p for p in self.plugins.values() if p.state == PluginState.ERROR]),
                "plugin_details": plugin_stats
            }