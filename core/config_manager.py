"""
Configuration Management with Hot Reload Support
Handles configuration loading, validation, and runtime updates without restart
"""

import asyncio
import difflib
import logging
import signal
import threading
import time
import toml
from pathlib import Path
from typing import Dict, Any, Optional, List, Callable, Set
from dataclasses import dataclass
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
import hashlib
from base import call_in_thread
from .secret_manager import SecretManager, SecretConfig, unresolved


# Sections with fixed settings, and what kind of value each takes
KNOWN_SETTINGS = {
    "global": {"interval": "number", "log_level": "level", "debug": "bool", "shutdown_timeout": "number"},
    "logging": {"log_file": "text", "max_bytes": "number", "backup_count": "number", "level": "level"},
    "buffer": {"max_size": "number", "batch_size": "number", "flush_interval": "number",
               "num_partitions": "number", "backpressure_policy": "text"},
    "output_manager": {"timeout": "number", "circuit_breaker": "bool", "retry_attempts": "number",
                       "retry_delay": "number", "metric_buffer_limit": "number", "undelivered_path": "text",
                       "crash_safe": "bool"},
    "plugin_manager": {"health_check_interval": "number", "auto_restart_failed": "bool",
                       "max_restart_attempts": "number"},
}
# Sections that are checked where they are used
OTHER_SECTIONS = {"inputs", "processors", "aggregators", "outputs", "extensions", "secrets", "agentic", "devices"}
EXTENSIONS = {"ml", "streaming", "web", "cloud", "agentic"}
LOG_LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


def unknown_settings(config: Dict[str, Any]) -> List[str]:
    """Sections and settings that nothing reads, most likely typing errors, and missing secrets"""
    from extensions.agentic.config import AgenticConfig
    allowed = {**{section: set(keys) for section, keys in KNOWN_SETTINGS.items()},
               "agentic": set(AgenticConfig.__dataclass_fields__),
               "extensions": EXTENSIONS | {f"{name}_enabled" for name in EXTENSIONS}}

    def unknown(what, name, known):
        similar = difflib.get_close_matches(name, known, 1)
        return f"{what} is unknown and ignored" + (f", did you mean '{similar[0]}'?" if similar else "")

    found = []
    for section, settings in config.items():
        if section not in KNOWN_SETTINGS and section not in OTHER_SECTIONS:
            found.append(unknown(f"[{section}]", section, [*KNOWN_SETTINGS, *OTHER_SECTIONS]))
        elif section in allowed and isinstance(settings, dict):
            found += [unknown(f"[{section}] {key}", key, allowed[section])
                      for key in settings if key not in allowed[section]]
    # Plugins with a missing secret are not started (see PluginManager.bind_config)
    enabled = {name for name in EXTENSIONS if config.get("extensions", {}).get(f"{name}_enabled")}
    for section, settings in [*((s, v) for s, v in config.items() if s in (*KNOWN_SETTINGS, "agentic")),
                              *((f"extensions.{n}", config["extensions"].get(n)) for n in sorted(enabled))]:
        if section != "agentic" or settings.get("enabled"):
            found += [f"[{section}] secret not found: {name}" for name in unresolved(settings)]
    return found


@dataclass
class ConfigChangeEvent:
    """Represents a configuration change event"""
    config_path: str
    old_config: Dict[str, Any]
    new_config: Dict[str, Any]
    changed_sections: Set[str]
    timestamp: float


class ConfigValidator:
    """Validates TelegrafPy configuration"""

    REQUIRED_SECTIONS = ['global']
    OPTIONAL_SECTIONS = ['buffer', 'output_manager', 'plugin_manager', 'inputs', 'outputs', 'processors', 'aggregators']

    def validate(self, config: Dict[str, Any]) -> tuple[bool, List[str]]:
        """
        Validate configuration structure and values

        Returns:
            (is_valid, error_messages)
        """
        errors = []

        # Check required sections
        for section in self.REQUIRED_SECTIONS:
            if section not in config:
                errors.append(f"Required section '{section}' is missing")

        for section, settings in KNOWN_SETTINGS.items():
            values = config.get(section, {})
            if not isinstance(values, dict):
                errors.append(f"'{section}' must be a section: [{section}]")
                continue
            for key, kind in settings.items():
                if key not in values:
                    continue
                value, name = values[key], f"[{section}] {key}"
                is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
                if kind == "number" and not (is_number and value >= 0):
                    errors.append(f"{name} must be a number, 0 or more, got {value!r}")
                elif kind == "bool" and not isinstance(value, bool):
                    errors.append(f"{name} must be true or false, got {value!r}")
                elif kind == "level" and str(value).upper() not in LOG_LEVELS:
                    errors.append(f"{name} must be one of {', '.join(LOG_LEVELS)}, got {value!r}")
                elif value == 0 and name in ("[global] interval", "[buffer] max_size", "[buffer] batch_size",
                                             "[buffer] num_partitions"):
                    errors.append(f"{name} must be greater than 0")

        # Validate plugin sections
        for plugin_type in ['inputs', 'outputs', 'processors', 'aggregators']:
            if plugin_type in config:
                self._validate_plugin_section(config[plugin_type], plugin_type, errors)

        if 'devices' in config:
            from extensions.agentic.tools.device_tools import device_errors
            errors += device_errors(config['devices'])

        return len(errors) == 0, errors

    def _validate_plugin_section(self, section: Dict[str, Any], section_type: str, errors: List[str]):
        """Validate a plugin configuration section"""
        if not isinstance(section, dict):
            errors.append(f"Section '{section_type}' must be a dictionary")
            return

        for plugin_name, plugin_config in section.items():
            # [inputs.x] is one table; [[inputs.x]] is a list of tables (several instances)
            instances = plugin_config if isinstance(plugin_config, list) else [plugin_config]
            if not instances or not all(isinstance(c, dict) for c in instances):
                errors.append(f"Plugin '{plugin_name}' in '{section_type}' must be a table "
                              f"([{section_type}.{plugin_name}]) or an array of tables ([[{section_type}.{plugin_name}]])")


class ConfigFileWatcher(FileSystemEventHandler):
    """Watches configuration file for changes"""

    def __init__(self, config_manager: 'ConfigManager'):
        self.config_manager = config_manager
        self._pending: Optional[asyncio.TimerHandle] = None

    def on_modified(self, event):
        """Handle file modification events"""
        self._changed(event, event.src_path)

    def on_created(self, event):
        self._changed(event, event.src_path)

    def on_moved(self, event):
        # Many editors save by renaming a new file over the old one
        self._changed(event, event.dest_path)

    def _changed(self, event, file_path: str):
        name = Path(file_path).name
        if name == "..data":
            # Kubernetes updates a mounted ConfigMap by swapping this link
            file_path = str(self.config_manager.config_path)
        elif event.is_directory or not name.endswith(('.toml', '.conf')):
            return

        # This runs on the watchdog thread; hand the reload to the agent's event loop
        loop = self.config_manager.loop
        if loop and not loop.is_closed():
            loop.call_soon_threadsafe(self._schedule, loop, file_path)

    def _schedule(self, loop: asyncio.AbstractEventLoop, file_path: str):
        """Reload 0.5s after the *last* event, so a burst of writes gives one reload
        and it reads the final content."""
        config_path = getattr(self.config_manager, "config_path", None)
        if config_path and Path(file_path).name != Path(config_path).name:
            return  # another file in the directory must not cancel a pending reload
        if self._pending:
            self._pending.cancel()
        self._pending = loop.call_later(
            0.5, lambda: loop.create_task(self.config_manager.handle_file_change(file_path)))


class ConfigManager:
    """
    Configuration manager with hot reload support

    Features:
    - File watching for automatic reload
    - Configuration validation
    - Graceful updates without restart
    - Rollback on validation failure
    - Change notifications to components
    """

    def __init__(self, config_path: str):
        self.config_path = Path(config_path)
        self.current_config: Dict[str, Any] = {}
        self.config_hash: str = ""

        # Components
        self.validator = ConfigValidator()
        self.secret_manager: Optional[SecretManager] = None

        # File watching
        self.observer: Optional[Observer] = None
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.file_watcher: Optional[ConfigFileWatcher] = None

        # Change handlers
        self.change_handlers: List[Callable[[ConfigChangeEvent], None]] = []

        # State
        self.reload_enabled = False
        self._lock = threading.Lock()
        self._reload_lock = asyncio.Lock()  # one reload after the other

        # Setup signal handlers
        self._setup_signal_handlers()

    def _setup_signal_handlers(self):
        """Setup signal handlers for manual reload"""
        def reload_handler(signum, frame):
            logging.info(f"Received signal {signum}, reloading configuration...")
            asyncio.create_task(self.reload_config())

        if hasattr(signal, 'SIGHUP'):  # not on Windows; the file watcher still reloads there
            signal.signal(signal.SIGHUP, reload_handler)

    def _initialize_secret_manager(self, config: Dict[str, Any]):
        """Initialize secret manager with configuration"""
        secret_configs = []

        # Check if secret management is configured
        if 'secrets' in config:
            # Their own keys and tokens may come from environment variables
            secrets_config = SecretManager().resolve_config_secrets(config['secrets'])

            # Parse secret backend configurations
            for backend_name, backend_config in secrets_config.items():
                if isinstance(backend_config, dict) and backend_config.get('enabled', True):
                    secret_configs.append(SecretConfig(
                        backend=backend_name,
                        config=backend_config,
                        cache_ttl=backend_config.get('cache_ttl', 300)
                    ))

        # Initialize secret manager
        self.secret_manager = SecretManager(secret_configs)
        logging.info("Secret manager initialized")

    def load_initial_config(self) -> bool:
        """Load initial configuration"""
        try:
            with open(self.config_path, 'r', encoding='utf-8') as f:
                config_content = f.read()
                self.current_config = toml.loads(config_content)

                # Initialize secret manager
                self._initialize_secret_manager(self.current_config)

                # Resolve secrets in configuration
                self.current_config = self.secret_manager.resolve_config_secrets(self.current_config)

                self.config_hash = self._calculate_config_hash(config_content)

            # Validate configuration
            is_valid, errors = self.validator.validate(self.current_config)
            if not is_valid:
                logging.error(f"Configuration validation failed: {errors}")
                return False
            for problem in unknown_settings(self.current_config):
                logging.warning(problem)

            logging.info(f"Configuration loaded successfully from {self.config_path}")
            return True

        except Exception as e:
            logging.error(f"Failed to load configuration: {e}")
            return False

    def enable_hot_reload(self):
        """Enable hot reload functionality"""
        if not self.config_path.exists():
            logging.warning(f"Configuration file {self.config_path} does not exist. Hot reload disabled.")
            return

        try:
            # The loop reloads run on (watchdog calls back on its own thread)
            try:
                self.loop = asyncio.get_running_loop()
            except RuntimeError:
                self.loop = None
                logging.warning("No running event loop: config file changes will not be reloaded")

            # Setup file watcher
            self.file_watcher = ConfigFileWatcher(self)
            self.observer = Observer()
            self.observer.schedule(
                self.file_watcher,
                str(self.config_path.parent),
                recursive=False
            )
            self.observer.start()

            self.reload_enabled = True
            logging.info("Configuration hot reload enabled")

        except Exception as e:
            logging.error(f"Failed to enable hot reload: {e}")

    def disable_hot_reload(self):
        """Disable hot reload functionality"""
        self.reload_enabled = False

        if self.observer:
            self.observer.stop()
            self.observer.join(timeout=5.0)
            self.observer = None

        logging.info("Configuration hot reload disabled")

    def register_change_handler(self, handler: Callable[[ConfigChangeEvent], None]):
        """Register a handler for configuration changes"""
        self.change_handlers.append(handler)
        logging.debug(f"Registered configuration change handler: {handler.__name__}")

    def unregister_change_handler(self, handler: Callable[[ConfigChangeEvent], None]):
        """Unregister a configuration change handler"""
        if handler in self.change_handlers:
            self.change_handlers.remove(handler)
            logging.debug(f"Unregistered configuration change handler: {handler.__name__}")

    def _calculate_config_hash(self, content: str) -> str:
        """Calculate hash of configuration content"""
        return hashlib.md5(content.encode(), usedforsecurity=False).hexdigest()

    def _detect_changed_sections(self, old_config: Dict[str, Any], new_config: Dict[str, Any]) -> Set[str]:
        """Detect which configuration sections have changed"""
        changed_sections = set()

        # Check all sections in both configs
        all_sections = set(old_config.keys()) | set(new_config.keys())

        for section in all_sections:
            old_value = old_config.get(section, {})
            new_value = new_config.get(section, {})

            if old_value != new_value:
                changed_sections.add(section)

        return changed_sections

    async def handle_file_change(self, file_path: str):
        """Handle configuration file change"""
        if not self.reload_enabled:
            return

        # Only process changes to our config file
        if Path(file_path).resolve() != self.config_path.resolve():
            return

        await self.reload_config()

    def _read_config(self) -> tuple[str, Optional[Dict[str, Any]]]:
        """(hash, configuration with its secrets), without the latter if the file has not changed"""
        content = self.config_path.read_text(encoding='utf-8')
        new_hash = self._calculate_config_hash(content)
        if new_hash == self.config_hash:
            return new_hash, None
        config = toml.loads(content)
        if config.get('secrets', {}) != self.current_config.get('secrets', {}):
            self._initialize_secret_manager(config)
        return new_hash, self.secret_manager.resolve_config_secrets(config)

    def reject(self, change_event: ConfigChangeEvent):
        """The agent keeps the previous configuration. Saving the same file again gives it
        another try: a server with secrets may have been down."""
        with self._lock:
            self.current_config = change_event.old_config
            self.config_hash = ""

    async def reload_config(self) -> bool:
        """Reload configuration from file. False if it was not accepted"""
        async with self._reload_lock:
            return await self._reload()

    async def _reload(self) -> bool:
        try:
            # In a thread: a server with secrets may not answer
            new_hash, new_config = await asyncio.wrap_future(call_in_thread(self._read_config))
            if new_config is None:
                logging.debug("Configuration file changed but content is identical")
                return True

            with self._lock:
                # Validate new configuration
                is_valid, errors = self.validator.validate(new_config)
                if not is_valid:
                    logging.error(f"New configuration is invalid: {errors}")
                    return False
                for problem in unknown_settings(new_config):
                    logging.warning(problem)

                # Detect changes
                changed_sections = self._detect_changed_sections(self.current_config, new_config)

                # Create change event
                change_event = ConfigChangeEvent(
                    config_path=str(self.config_path),
                    old_config=self.current_config.copy(),
                    new_config=new_config.copy(),
                    changed_sections=changed_sections,
                    timestamp=time.time()
                )

                # Apply new configuration
                self.current_config = new_config
                self.config_hash = new_hash

        except Exception as e:
            logging.error(f"Failed to reload configuration: {e}")
            return False

        # Outside the lock: handlers may take seconds, and anything on the event loop
        # that called get_config() meanwhile would freeze the agent.
        logging.info(f"Configuration file reloaded. Changed sections: {changed_sections}")
        await self._notify_change_handlers(change_event)
        return self.config_hash == new_hash  # see reject()

    async def _notify_change_handlers(self, change_event: ConfigChangeEvent):
        """Notify all registered change handlers"""
        for handler in self.change_handlers:
            try:
                if asyncio.iscoroutinefunction(handler):
                    await handler(change_event)
                else:
                    handler(change_event)
            except Exception as e:
                logging.error(f"Error in configuration change handler {handler.__name__}: {e}")

    def get_config(self) -> Dict[str, Any]:
        """Get current configuration (thread-safe copy)"""
        with self._lock:
            return self.current_config.copy()

    def get_section(self, section_name: str, default: Dict[str, Any] = None) -> Dict[str, Any]:
        """Get a specific configuration section"""
        with self._lock:
            return self.current_config.get(section_name, default or {})

    def update_section(self, section_name: str, new_section: Dict[str, Any]) -> bool:
        """Update a specific configuration section programmatically"""
        with self._lock:
            try:
                # Create updated config for validation
                updated_config = self.current_config.copy()
                updated_config[section_name] = new_section

                # Validate updated configuration
                is_valid, errors = self.validator.validate(updated_config)
                if not is_valid:
                    logging.error(f"Updated configuration would be invalid: {errors}")
                    return False

                # Apply update
                old_config = self.current_config.copy()
                self.current_config = updated_config

                # Create change event
                change_event = ConfigChangeEvent(
                    config_path=str(self.config_path),
                    old_config=old_config,
                    new_config=self.current_config.copy(),
                    changed_sections={section_name},
                    timestamp=time.time()
                )

                # Notify handlers
                asyncio.create_task(self._notify_change_handlers(change_event))

                logging.info(f"Configuration section '{section_name}' updated programmatically")
                return True

            except Exception as e:
                logging.error(f"Failed to update configuration section '{section_name}': {e}")
                return False

    def get_status(self) -> Dict[str, Any]:
        """Get configuration manager status"""
        return {
            'config_path': str(self.config_path),
            'config_hash': self.config_hash,
            'hot_reload_enabled': self.reload_enabled,
            'registered_handlers': len(self.change_handlers),
            'last_modified': self.config_path.stat().st_mtime if self.config_path.exists() else None,
            'sections': list(self.current_config.keys())
        }

    def shutdown(self):
        """Shutdown configuration manager"""
        self.disable_hot_reload()
        self.change_handlers.clear()
        logging.info("Configuration manager shut down")