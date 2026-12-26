#!/usr/bin/env python3
"""
TelegrafPy V2 - High-Performance, Scalable Metric Collection
Production-ready implementation with async processing and fault tolerance
"""

import asyncio
import argparse
import copy
import logging
import logging.handlers
import math
import os
import signal
import sys
import threading
import time
import json
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Any, Optional

import toml

import functools

from base import Metric, __version__, call_in_thread, hide_secrets
from filter import Filter
from core.buffer import MetricBuffer, BackpressurePolicy
from core.pipeline_journal import STATE, WINDOWS, PipelineJournal, fingerprint
from core.output_manager import AsyncOutputManager
from core.plugin_manager import PluginManager, PluginState
from core.config_manager import ConfigManager, ConfigChangeEvent, unknown_settings
from core.secret_manager import unresolved

# Phase 2 - Optional extension manager
try:
    from extensions.extension_manager import ExtensionManager
    EXTENSIONS_AVAILABLE = True
except ImportError:
    EXTENSIONS_AVAILABLE = False
    ExtensionManager = None

# Phase 3 - Optional agentic extension
try:
    from extensions.agentic.main import AgenticExtension
    from extensions.agentic.observation.v2_adapter import V2PipelineAdapter, V2PluginManagerAdapter
    AGENTIC_IMPORT_OK = True
except ImportError:
    AGENTIC_IMPORT_OK = False
    AgenticExtension = None
from plugins.inputs import *
from plugins.outputs import *
from plugins.processors.add_tag import Add_tagProcessor as AddTagProcessor
from plugins.processors.python_code import Python_codeProcessor as PythonCodeProcessor
from plugins.processors.external_executable import External_executableProcessor as ExternalExecutableProcessor


# config section -> (plugin kind, the method the pipeline calls)
SECTIONS = {
    "inputs": ("input", "gather"),
    "processors": ("processor", "process"),
    "aggregators": ("aggregator", "process_metrics"),
    "outputs": ("output", "write"),
}


@dataclass
class LoadedPlugin:
    """A configured plugin; `plugin` is None if it could not be created"""
    section: str
    plugin_type: str
    config: Dict[str, Any]
    default_interval: Any = None  # [global] interval, for inputs that rely on it
    plugin: Any = None

    def same_config(self, other: "LoadedPlugin") -> bool:
        return ((self.section, self.plugin_type, self.config, self.default_interval)
                == (other.section, other.plugin_type, other.config, other.default_interval))


# Seconds to wait for an input or output to be created before going on without it
START_LIMIT = 5.0


class LogFormatter(logging.Formatter):
    def format(self, record):
        return hide_secrets(super().format(record))


class KafkaLogLimit(logging.Filter):
    """kafka-python logs some ten messages with a traceback for each attempt to connect, about one
    per second. Outside debug mode, each of its warnings and errors comes once a minute at most."""
    # ponytail: with several brokers down, the reason may appear for one of them only

    def __init__(self):
        super().__init__()
        self.last = {}

    def filter(self, record):
        if not record.name.startswith("kafka.") or logging.getLogger().isEnabledFor(logging.DEBUG):
            return True
        place, now = (record.name, record.lineno), time.monotonic()
        if record.levelno < logging.WARNING or now - self.last.get(place, -math.inf) < 60:
            return False
        self.last[place] = now
        return True


class TelegrafPyV2:
    """High-performance, scalable metric collection agent"""

    def __init__(self, config_path: str, debug: bool = False):
        self.config_path = config_path
        self.debug = debug
        self.config = {}

        # Core components
        self.config_manager: Optional[ConfigManager] = None
        self.metric_buffer: Optional[MetricBuffer] = None
        self.output_manager: Optional[AsyncOutputManager] = None
        self.plugin_manager: Optional[PluginManager] = None

        # Phase 2 - Optional extension manager
        self.extension_manager: Optional[ExtensionManager] = None

        # Phase 3 - Optional agentic extension
        self.agentic: Optional[Any] = None

        # Plugin instances
        self.input_plugins = []
        self.processor_plugins = []
        self.aggregator_plugins = []
        self.output_plugins = []
        # Inputs and outputs still being created: name -> (future, spec, settings to go back to)
        self._late: Dict[str, tuple] = {}
        self._join_tasks = set()
        self._stop_by: Optional[float] = None  # see _stop_time_left()
        self._loaded: Dict[str, LoadedPlugin] = {}  # by plugin name, in config order

        # Changing plugins at runtime (config reload, restart)
        self._reload_lock = asyncio.Lock()        # one change at a time
        self._pipeline_lock = threading.Lock()    # held while a batch is in processors/aggregators
        self._input_tasks: Dict[str, asyncio.Task] = {}
        self._input_stops: Dict[int, asyncio.Event] = {}  # by id(plugin)
        self._failures: Dict[str, int] = {}       # consecutive errors per plugin
        self._restarts: Dict[str, int] = {}       # automatic restarts since it last worked

        # Runtime state
        self.running = False
        self.shutdown_event = asyncio.Event()
        self.event_loop = None
        self._stopped = False
        self._pending_sends = set()  # in-flight output writes, awaited on stop

        # Internal metrics
        self.internal_metrics = {
            "start_time": 0.0,
            "total_metrics_received": 0,
            "total_metrics_processed": 0,
            "total_metrics_sent": 0,
            "errors": 0
        }

        # Configure logging
        self._log_handlers = []
        self._setup_logging()

        logging.info("TelegrafPy V2 initialized")

    def _initialize_agentic(self):
        """Initialize Phase 3 agentic extension (optional — requires anthropic package)."""
        if not AGENTIC_IMPORT_OK:
            return
        agentic_config = self.config.get("agentic", {})
        if not agentic_config.get("enabled", False):
            logging.debug("Agentic extension disabled in config")
            return
        try:
            pipeline_adapter = V2PipelineAdapter(self)
            plugin_adapter = V2PluginManagerAdapter(self)
            self.agentic = AgenticExtension(
                config_dict=agentic_config,
                pipeline=pipeline_adapter,
                plugin_manager=plugin_adapter,
                output_manager=self.output_manager,
                config_path=self.config_path,
                get_devices=lambda: self.config.get("devices", []),
            )
            self.agentic.start()
            logging.info("Phase 3 agentic extension started")
        except Exception as e:
            logging.warning(f"Agentic extension failed to initialize: {e}")
            self.agentic = None

    def _initialize_extensions(self):
        """Initialize Phase 2 extensions (optional and modular)"""
        try:
            if not EXTENSIONS_AVAILABLE:
                logging.debug("Phase 2 extensions not available")
                return

            # Check if extensions are enabled in configuration
            extensions_config = self.config.get('extensions', {})
            if not any(extensions_config.values()):
                logging.debug("No extensions enabled in configuration")
                return

            # Initialize extension manager
            self.extension_manager = ExtensionManager(self.config)
            self.extension_manager.load_extensions()

            extension_status = self.extension_manager.get_extension_status()
            loaded_extensions = list(extension_status['loaded_extensions'].keys())

            if loaded_extensions:
                logging.info(f"Phase 2 extensions loaded: {loaded_extensions}")
            else:
                logging.info("Phase 2 extensions available but none loaded")

        except Exception as e:
            logging.warning(f"Phase 2 extensions failed to initialize: {e}")
            # Continue without extensions - no impact on core functionality
            self.extension_manager = None

    def _log_level(self) -> int:
        """--debug, then the environment, then the configuration"""
        settings = self.config.get("global", {})
        if self.debug or settings.get("debug"):
            return logging.DEBUG
        name = (os.environ.get("TELEGRAFPY_LOG_LEVEL") or self.config.get("logging", {}).get("level")
                or settings.get("log_level") or "INFO")
        return getattr(logging, name.upper(), logging.INFO)

    def _setup_logging(self):
        """Set up logging with optional log rotation. Called twice: before and after the
        configuration is read. TELEGRAFPY_LOG_FILE and TELEGRAFPY_LOG_LEVEL win over it.

        Config keys (under [logging] in TOML):
          log_file           path to log file           (default: telegrafpy.log)
          max_bytes          max size before rotation    (default: 10MB)
          backup_count       rotated files to keep       (default: 5)
          level              log level string            (default: INFO)
        """
        first = not self._log_handlers
        log_cfg = self.config.get("logging", {}) if self.config else {}
        log_file    = os.environ.get("TELEGRAFPY_LOG_FILE") or log_cfg.get("log_file")
        max_bytes   = int(log_cfg.get("max_bytes",    10 * 1024 * 1024))   # 10 MB
        backup_count = int(log_cfg.get("backup_count", 5))

        fmt = LogFormatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")

        handlers = [logging.StreamHandler(sys.stdout)]
        if log_file or not first:  # the configuration may still name another file
            # Rotating file handler — prevents unbounded log growth
            path = Path(log_file or "telegrafpy.log")
            path.parent.mkdir(parents=True, exist_ok=True)
            handlers.append(logging.handlers.RotatingFileHandler(
                path, maxBytes=max_bytes, backupCount=backup_count))

        root = logging.getLogger()
        root.setLevel(self._log_level())
        logging.getLogger("botocore").setLevel(logging.INFO)  # debug shows whole requests, with the session token
        # Avoid duplicate handlers if called more than once
        if first:
            root.handlers.clear()
        for old in self._log_handlers:
            root.removeHandler(old)
            old.close()
        self._log_handlers = handlers
        for handler in handlers:
            handler.setFormatter(fmt)
            handler.addFilter(KafkaLogLimit())
            root.addHandler(handler)

    def validate_config_only(self) -> List[str]:
        """Validate configuration without starting the pipeline.

        Returns a list of validation errors (empty = all OK).
        """
        errors = []

        if not self.load_config():
            return ["Config load failed (see log output above)"]
        errors += unknown_settings(self.config)

        # Discover plugin classes and check each config against its constructor.
        # Nothing is instantiated, so validation opens no connections and creates no files.
        self.plugin_manager = PluginManager(enable_health_checks=False)
        registry = self.plugin_manager.registry
        registry.discover_plugins()
        self._initialize_extensions()  # imports extension classes only

        for section, get_class, found in (
            ("inputs", registry.get_input_class, self.input_plugins),
            ("processors", registry.get_processor_class, self.processor_plugins),
            ("aggregators", registry.get_aggregator_class, self.aggregator_plugins),
            ("outputs", registry.get_output_class, self.output_plugins),
        ):
            for label, _, plugin_type, plugin_config in self._plugin_specs(section):
                plugin_class = get_class(plugin_type)
                if not plugin_class:
                    errors.append(f"[{label}] unknown plugin type")
                    continue
                try:
                    self.plugin_manager.bind_config(plugin_class, plugin_config, strict=True)
                    found.append(plugin_class)  # counted in the summary only
                except Exception as e:
                    errors.append(f"[{label}] {e}")

        # Validate agentic config if enabled
        agentic_cfg = self.config.get('agentic', {})
        # The MCP server runs without the LLM agents, so it needs neither of these
        if agentic_cfg.get('enabled', False) and not agentic_cfg.get('mcp_enabled', False):
            if not AGENTIC_IMPORT_OK:
                errors.append("Agentic extension enabled but 'anthropic' package not installed")
            elif not agentic_cfg.get('anthropic_api_key') and not os.environ.get('ANTHROPIC_API_KEY'):
                errors.append("Agentic extension enabled but ANTHROPIC_API_KEY not set")

        return errors

    def load_config(self):
        """Load configuration using ConfigManager"""
        try:
            # Initialize config manager
            self.config_manager = ConfigManager(self.config_path)

            # Load initial configuration
            if not self.config_manager.load_initial_config():
                return False

            # Get current configuration
            self.config = self.config_manager.get_config()
            self._setup_logging()  # again: now [logging] and [global] are known

            # Register for configuration changes
            self.config_manager.register_change_handler(self._handle_config_change)

            # Enable hot reload
            self.config_manager.enable_hot_reload()

            logging.info(f"Configuration loaded from {self.config_path} with hot reload enabled")
            return True

        except Exception as e:
            logging.error(f"Failed to load configuration: {e}")
            return False

    def initialize_components(self):
        """Initialize all core components"""
        try:
            # Initialize plugin manager
            self.plugin_manager = PluginManager(
                enable_health_checks=True,
                health_check_interval=self.config.get('plugin_manager', {}).get('health_check_interval', 30.0))
            self.plugin_manager.start()

            # Initialize metric buffer
            buffer_config = self.config.get('buffer', {})
            self.metric_buffer = MetricBuffer(
                max_size=buffer_config.get('max_size', 10000),
                batch_size=buffer_config.get('batch_size', 100),
                flush_interval=buffer_config.get('flush_interval', 1.0),
                num_partitions=buffer_config.get('num_partitions', 4),
                backpressure_policy=BackpressurePolicy(
                    buffer_config.get('backpressure_policy', 'drop_oldest')
                )
            )

            # Initialize Phase 2 extensions (optional)
            self._initialize_extensions()

            # Initialize plugins
            self._initialize_section("processors")
            self._initialize_section("aggregators")
            self._initialize_connections("inputs", "outputs")

            # Initialize output manager
            output_config = self.config.get('output_manager', {})
            self.output_manager = AsyncOutputManager(
                outputs=self.output_plugins,
                output_timeout=output_config.get('timeout', 30.0),
                enable_circuit_breaker=output_config.get('circuit_breaker', True),
                retry_attempts=output_config.get('retry_attempts', 3),
                retry_delay=output_config.get('retry_delay', 1.0),
                metric_buffer_limit=output_config.get('metric_buffer_limit', 10000),
                undelivered_path=output_config.get('undelivered_path'),
                crash_safe=output_config.get('crash_safe', False)
            )

            for name, (_, spec, _) in self._late.items():
                if spec.section == "outputs":
                    self.output_manager.add_output(None, name)  # keeps the metrics until it is ready

            self.journal = (PipelineJournal(self.output_manager.undelivered_path / "pipeline")
                            if self.output_manager.crash_safe else None)

            # Agentic extension (optional); last, because it is handed the components above
            self._initialize_agentic()

            logging.info("All components initialized successfully")
            return True

        except Exception as e:
            logging.error(f"Failed to initialize components: {e}")
            return False

    @staticmethod
    def _limit_process_time(plugin, limit: float):
        """Make plugin.process() and flush() raise once they take longer than `limit`
        seconds. The pipeline then skips the processor for that batch.

        A thread cannot be killed, so the late call keeps running and its result is
        thrown away. Until it ends every new call raises at once: the processor is
        never entered twice at the same time."""
        running = None

        def limited(func):
            @functools.wraps(func)
            def call(*args):
                nonlocal running
                if running and not running.done():
                    raise RuntimeError("still busy with an earlier batch")
                future = running = call_in_thread(func, *args)
                if not wait([future], timeout=limit).done:
                    raise RuntimeError(f"exceeded process_timeout of {limit}s")
                return future.result()
            return call

        process = limited(plugin.process)

        @functools.wraps(plugin.process)
        def process_copies(metrics):
            # Copies, so a late call cannot edit metrics that have already moved on
            return process([Metric(m.name, dict(m.tags), dict(m.fields), m.timestamp) for m in metrics])

        plugin.process = process_copies
        if hasattr(plugin, "flush"):
            plugin.flush = limited(plugin.flush)

    def _apply_common_config(self, plugin, plugin_config: Dict[str, Any], method: str):
        """Apply interval and the filters (namepass, namedrop, tagpass, tagdrop, namespace,
        fieldpass, fielddrop) for any plugin, whether or not it knows about them."""
        if method == "gather":
            interval = plugin_config.get("interval")
            if interval is None and not hasattr(plugin, "collection_interval"):  # cloud inputs: requests cost money
                interval = self.config.get("global", {}).get("interval")
            if interval is not None:
                plugin.interval = interval
            elif not hasattr(plugin, "interval"):
                plugin.interval = 5.0

        if method == "process" and plugin_config.get("process_timeout"):
            self._limit_process_time(plugin, plugin_config["process_timeout"])

        def setting(key):
            return None if key in getattr(plugin, "own_settings", ()) else plugin_config.get(key)

        names = [setting(k) for k in ("namepass", "namedrop", "tagpass", "tagdrop")]
        namespace = setting("namespace")
        # Aggregators only ignore these fields, the original metrics must keep them
        fieldpass, fielddrop = (None, None) if method == "process_metrics" else (
            setting("fieldpass"), setting("fielddrop"))
        if not (any(names) or namespace or fieldpass or fielddrop):
            return
        matches = Filter(*names).filter_metric
        original = getattr(plugin, method)

        def keep(metric):
            return matches(metric) and (not namespace or metric.name.startswith(namespace))

        def select(metrics):
            """The matching metrics, with only the wanted fields"""
            selected = [m for m in metrics if keep(m)]
            if fieldpass or fielddrop:
                # Copies: if a processor fails, the batch goes on without its changes
                selected = [Metric(m.name, m.tags, fields, m.timestamp) for m in selected if (fields := {
                    k: v for k, v in m.fields.items()
                    if (not fieldpass or k in fieldpass) and k not in (fielddrop or ())})]
            return selected

        if method == "gather":
            # Inputs: drop the rest after gathering, also from a read that failed partly
            def select_partial(error):
                if getattr(error, "metrics", None):
                    error.metrics = select(error.metrics)

            if asyncio.iscoroutinefunction(original):
                @functools.wraps(original)
                async def wrapped():
                    try:
                        metrics = await original()
                    except Exception as e:
                        select_partial(e)
                        raise
                    return None if metrics is None else select(metrics)
            else:
                @functools.wraps(original)
                def wrapped():
                    try:
                        metrics = original()
                    except Exception as e:
                        select_partial(e)
                        raise
                    return None if metrics is None else select(metrics)
        elif method == "write":
            # Outputs: only write what matches
            @functools.wraps(original)
            def wrapped(metrics):
                selected = select(metrics)
                return original(selected) if selected else None
        else:
            # Processors/aggregators: non-matching metrics pass through untouched
            @functools.wraps(original)
            def wrapped(metrics):
                rest = [m for m in metrics if not keep(m)]
                return (original(select(metrics)) or []) + rest

        setattr(plugin, method, wrapped)

    def _plugin_specs(self, section: str):
        """(config label, plugin name, plugin type, config) for every [<section>.*]
        plugin ([[<section>.x]] gives one per table), then for every [extensions.<ext>.<section>.*] plugin of a loaded
        extension. Extension classes are registered as "<ext>.<key>" so they are
        created, filtered and health-checked exactly like built-in plugins."""
        kind = section[:-1]
        specs = []
        taken = set()

        def add(label, base_name, plugin_type, tables):
            """One spec per table. Instances are named <base>_<alias>, else <base>,
            <base>_2, <base>_3, ... in config order."""
            many = isinstance(tables, list)
            for i, table in enumerate(tables if many else [tables], 1):
                table = dict(table)
                alias = table.pop("alias", None)
                name = f"{base_name}_{alias}" if alias else base_name
                if name in taken:
                    if alias:
                        logging.warning(f"[{label}] alias '{alias}' is used twice, adding a number")
                    n = 2
                    while f"{name}_{n}" in taken:
                        n += 1
                    name = f"{name}_{n}"
                taken.add(name)
                specs.append((f"{label} #{i}" if many else label, name, plugin_type, table))

        for plugin_type, tables in self.config.get(section, {}).items():
            add(f"{section}.{plugin_type}", f"{kind}_{plugin_type}", plugin_type, tables)
        if self.extension_manager and section in ("inputs", "processors"):
            register = getattr(self.plugin_manager.registry, f"register_{kind}")
            for ext, key, plugin_class, plugin_config in self.extension_manager.plugin_specs(section):
                plugin_type = f"{ext}.{key}"
                if plugin_class:
                    register(plugin_type, plugin_class)
                add(f"extensions.{ext}.{section}.{key}", f"{kind}_{ext}_{key}",
                    plugin_type, plugin_config)
        return specs

    def _build_plugin(self, name: str, spec: LoadedPlugin):
        """Create one plugin and apply the settings every plugin may carry.
        Returns None (and logs why) if that fails."""
        kind, method = SECTIONS[spec.section]
        config = copy.deepcopy(spec.config)  # the plugin manager's copy may be reconfigured
        try:
            plugin = getattr(self.plugin_manager, f"create_{kind}_plugin")(spec.plugin_type, name, config)
            if plugin:
                self._apply_common_config(plugin, config, method)
                if kind == "output":
                    plugin.name = name  # keys its stats and circuit breaker
                logging.info(f"Initialized {kind} plugin: {name}")
                return plugin
            logging.error(f"Failed to create {kind} plugin: {name}")
        except Exception as e:
            logging.error(f"Error initializing {kind} plugin {name}: {e}")
        return None

    def _configured(self, section: str) -> Dict[str, LoadedPlugin]:
        """What the current config asks for, not created yet"""
        interval = self.config.get("global", {}).get("interval") if section == "inputs" else None
        return {name: LoadedPlugin(section, plugin_type, config, None if "interval" in config else interval)
                for _, name, plugin_type, config in self._plugin_specs(section)}

    def _initialize_section(self, section: str):
        """Create the processors or aggregators (core and extensions) from the configuration.
        They are waited for: without one of them, wrong data would be sent."""
        for name, spec in self._configured(section).items():
            spec.plugin = self._build_plugin(name, spec)
            self._loaded[name] = spec
            if spec.plugin:
                getattr(self, f"{SECTIONS[section][0]}_plugins").append(spec.plugin)

    def _initialize_connections(self, *sections: str):
        """Create inputs and outputs all at the same time: many connect to a server at once,
        and one that does not answer must not hold up the others"""
        for section in sections:
            for name, spec in self._configured(section).items():
                self._loaded[name] = spec
                self._late[name] = (call_in_thread(self._build_plugin, name, spec), spec, None)
        wait([future for future, _, _ in self._late.values()], timeout=START_LIMIT)
        for name, (future, spec, _) in list(self._late.items()):
            if not future.done():
                self._log_late(name)
                continue
            del self._late[name]
            spec.plugin = future.result()
            if spec.plugin:
                getattr(self, f"{SECTIONS[spec.section][0]}_plugins").append(spec.plugin)

    @staticmethod
    def _log_late(name: str):
        logging.warning(f"Plugin {name} is still starting after {START_LIMIT:g}s, "
                        "the others run without it until it is ready")

    async def _build_limited(self, name: str, spec: LoadedPlugin, fallback: Optional[LoadedPlugin] = None):
        """Create a plugin while the agent runs. If an input or output takes too long, return
        None; _join_late() adds it later, or `fallback` if it fails. Needs _reload_lock."""
        future = call_in_thread(self._build_plugin, name, spec)
        waiting = asyncio.wrap_future(future)
        if spec.section in ("inputs", "outputs"):
            await asyncio.wait([waiting], timeout=START_LIMIT)
            if not waiting.done():
                self._log_late(name)
                self._late[name] = (future, spec, fallback)
                self._watch_late(name)
                return None
        return await waiting

    def _watch_late(self, name: str):
        def done(task):
            self._join_tasks.discard(task)
            if not task.cancelled() and task.exception():
                logging.error(f"Could not add plugin {name}: {task.exception()!r}")
        task = asyncio.get_running_loop().create_task(self._join_late(name))
        self._join_tasks.add(task)
        task.add_done_callback(done)

    async def _join_late(self, name: str):
        """Add a plugin that took long to start. Until then its name stays in _late and nobody
        creates it again, so there are never two attempts at once."""
        future, spec, fallback = self._late[name]
        plugin = await asyncio.wrap_future(future)
        async with self._reload_lock:
            del self._late[name]
            if self._stopped:
                return
            current = self._loaded.get(name)
            unchanged = current is not None and current.same_config(spec)
            if plugin and unchanged:
                current.plugin = plugin
                if spec.section == "inputs":
                    self.input_plugins.append(plugin)
                    self._start_input(name, plugin)
                else:
                    async def swap():
                        return plugin
                    self.output_plugins.append(plugin)
                    await self.output_manager.replace_output(name, swap)
                logging.info(f"Plugin {name} is ready now")
                return
            if plugin:
                await self._close_plugin(name)
            if current is None:  # removed from the configuration meanwhile
                return
            if unchanged:
                if not fallback:
                    if spec.section == "outputs":
                        await self.output_manager.remove_output(name)
                    return
                logging.error(f"Plugin {name} does not start with its new settings, going back to the old ones")
                current = fallback
            wanted = LoadedPlugin(current.section, current.plugin_type, current.config, current.default_interval)
            await self._replace_plugins({**self._loaded, name: wanted}, {name})

    # ── Changing plugins while running ───────────────────────────────────────

    async def _apply_plugin_config(self):
        """Make the running plugins match self.config: start new ones, stop removed ones
        and rebuild changed ones. Unchanged plugins are not touched.
        Raises ValueError, before changing anything, if the configuration is invalid."""
        async with self._reload_lock:
            if self._stopped:
                return
            wanted = {}
            for section in SECTIONS:
                wanted.update(self._configured(section))
            changed = {name for name, spec in wanted.items()
                       if name not in self._loaded or not spec.same_config(self._loaded[name])}

            errors = []
            for name in changed:
                spec = wanted[name]
                plugin_class = getattr(self.plugin_manager.registry, f"get_{SECTIONS[spec.section][0]}_class")(
                    spec.plugin_type)
                try:
                    if not plugin_class:
                        raise ValueError("unknown plugin type")
                    self.plugin_manager.bind_config(plugin_class, spec.config)
                except Exception as e:
                    errors.append(f"{name}: {e}")
            if errors:
                raise ValueError("; ".join(errors))

            await self._replace_plugins(wanted, changed)

    async def _replace_plugins(self, wanted: Dict[str, LoadedPlugin], changed: set):
        """Rebuild the `changed` plugins and drop those not in `wanted`, in an order that
        loses no metrics: outputs, then the pipeline, then inputs. Needs _reload_lock."""
        old = self._loaded
        result = {name: spec if name in changed else old[name] for name, spec in wanted.items()}
        gone = set(old) - set(wanted)

        def touched(*sections):
            return [n for n in [*result, *gone] if (n in changed or n in gone)
                    and (result.get(n) or old[n]).section in sections]

        async def rebuild(name):
            """Close the old instance, then create the new one: they may need the same
            port or file. If the new one cannot start, go back to the old settings."""
            previous = old.get(name)
            if previous and previous.plugin:
                await self._close_plugin(name)
            if name in gone:
                return None
            if name in self._late:  # _join_late() will see the new settings
                return None
            spec = result[name]
            fallback = previous if previous and previous.plugin and not spec.same_config(previous) else None
            spec.plugin = await self._build_limited(name, spec, fallback)
            if not spec.plugin and fallback and name not in self._late:
                logging.error(f"Plugin {name} does not start with its new settings, going back to the old ones")
                previous.plugin = await self._build_limited(name, previous)
                result[name] = previous
            self._failures.pop(name, None)
            return result[name].plugin

        for name in touched("outputs"):
            known = self.output_manager.has_output(name)
            if known and name not in gone:
                await self.output_manager.replace_output(name, functools.partial(rebuild, name),
                                                         still_starting=lambda: name in self._late)
                continue
            if known:
                await self.output_manager.remove_output(name)
            plugin = await rebuild(name)
            if plugin or (name in self._late and name not in gone):
                self.output_manager.add_output(plugin, name)

        def running_plugins(section):
            return [s.plugin for s in result.values() if s.section == section and s.plugin]

        stages = touched("processors", "aggregators")
        order = [n for n in old if n in result and old[n].section in ("processors", "aggregators")]
        leftovers = []
        if stages or order != [n for n in result if n in order]:
            # Batches wait in the buffer meanwhile, so none skips a processor
            if not await asyncio.to_thread(self._pipeline_lock.acquire, True, 30.0):
                raise RuntimeError("a processor or aggregator is stuck; processors and aggregators "
                                   "were not changed, restart the agent")
            try:
                for name in stages:
                    flush = getattr(old[name].plugin, "flush", None) if name in old else None
                    if flush:
                        try:
                            leftovers += await self._call_limited(10.0, flush) or []
                        except Exception as e:
                            logging.error(f"Error flushing {name}: {e!r}")
                    await rebuild(name)
                self.processor_plugins = running_plugins("processors")
                self.aggregator_plugins = running_plugins("aggregators")
            finally:
                self._pipeline_lock.release()

        async def change_input(name):
            if name in old and old[name].plugin:
                await self._stop_input(name, old[name].plugin)
            plugin = await rebuild(name)
            if plugin:
                self._start_input(name, plugin)
        await asyncio.gather(*(change_input(n) for n in touched("inputs")))

        self._loaded = result
        self.input_plugins = running_plugins("inputs")
        self.output_plugins = running_plugins("outputs")
        for name in gone:
            self._failures.pop(name, None)
            self._restarts.pop(name, None)
        if leftovers:
            await self._send_metrics_to_outputs(leftovers)
        # Not created, or running again with its old settings
        late = changed & set(self._late)
        failed = {n for n in changed - late if result[n] is not wanted[n] or not result[n].plugin}
        logging.info(f"Plugins (re)started: {sorted(changed - failed - late) or 'none'}, removed: {sorted(gone) or 'none'}")
        if failed:
            logging.error(f"Plugins that did not start with their new settings: {sorted(failed)}, see the errors above")

    @staticmethod
    async def _call_limited(seconds: float, func, *args):
        """Call plugin code that may hang, without blocking the event loop"""
        return await asyncio.wait_for(asyncio.wrap_future(call_in_thread(func, *args)), seconds)

    async def _close_plugin(self, name: str):
        try:
            await self._call_limited(10.0, self.plugin_manager.remove_plugin, name)
        except asyncio.TimeoutError:
            logging.error(f"Plugin {name} did not close within 10s, leaving it behind")

    def _start_input(self, name: str, plugin):
        run = (self._run_async_input_plugin if asyncio.iscoroutinefunction(plugin.gather)
               else self._run_sync_input_plugin)
        self._input_tasks[name] = asyncio.get_running_loop().create_task(run(plugin))

    async def _stop_inputs(self):
        await asyncio.gather(*(self._stop_input(name, spec.plugin) for name, spec in list(self._loaded.items())
                               if spec.section == "inputs" and spec.plugin))

    async def _stop_input(self, name: str, plugin):
        """Let a running gather() finish and deliver its metrics, but not for ever"""
        task = self._input_tasks.pop(name, None)
        if not task:
            return
        self._input_stop(plugin).set()
        limit = min(5.0, self._stop_time_left()) if self._stopped or self.shutdown_event.is_set() else 5.0
        _, pending = await asyncio.wait([task], timeout=limit)
        for t in pending:
            logging.warning(f"Input {name} did not finish within {limit:.0f}s, what it still held is lost")
            t.cancel()
        self._input_stops.pop(id(plugin), None)

    def _input_stop(self, plugin) -> asyncio.Event:
        return self._input_stops.setdefault(id(plugin), asyncio.Event())

    async def _input_sleep(self, plugin, seconds: float):
        try:
            await asyncio.wait_for(self._input_stop(plugin).wait(), seconds)
        except asyncio.TimeoutError:
            pass

    async def _find_secrets(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """Ask again for the secrets that were not found when the configuration was loaded"""
        if not unresolved(config):
            return config
        return await asyncio.wrap_future(call_in_thread(
            self.config_manager.secret_manager.resolve_config_secrets, config))

    async def _restart_plugin(self, name: str) -> bool:
        async with self._reload_lock:
            if self._stopped or name not in self._loaded or name in self._late:
                return False
            current = self._loaded[name]
            info = self.plugin_manager.get_plugin_info(name)
            if info and current.plugin:  # keep settings changed at runtime
                current.config = copy.deepcopy(info.config)
            wanted = dict(self._loaded)
            wanted[name] = LoadedPlugin(current.section, current.plugin_type,
                                        await self._find_secrets(current.config), current.default_interval)
            await self._replace_plugins(wanted, {name})
            return self._loaded[name].plugin is not None

    def restart_plugin(self, name: str) -> bool:
        """Replace a plugin by a fresh instance with the same settings.
        For other threads (web API, agentic tools): waits for the result."""
        if not self.event_loop or name not in self._loaded:
            return False
        try:
            if asyncio.get_running_loop() is self.event_loop:
                raise RuntimeError("restart_plugin() would block the event loop, await _restart_plugin()")
        except RuntimeError as e:
            if "would block" in str(e):
                raise
        return asyncio.run_coroutine_threadsafe(self._restart_plugin(name), self.event_loop).result(120)

    def pause_plugin(self, name: str) -> bool:
        """Leave a plugin out until resumed: an input stops gathering, an output receives
        nothing, and metrics pass a processor or aggregator unchanged."""
        paused = bool(self.plugin_manager) and self.plugin_manager.pause_plugin(name)
        if paused and self.output_manager:
            self.output_manager.disable_output(name)  # ignores names that are not outputs
        return paused

    def resume_plugin(self, name: str) -> bool:
        resumed = bool(self.plugin_manager) and self.plugin_manager.resume_plugin(name)
        if resumed and self.output_manager:
            self.output_manager.enable_output(name)
        return resumed

    def _paused(self, plugin) -> bool:
        manager = getattr(self, "plugin_manager", None)
        return any(info.instance is plugin and getattr(info, "state", None) is PluginState.PAUSED
                   for info in (manager.get_all_plugins().values() if manager else ()))

    def failing_plugins(self) -> List[str]:
        """Plugins that could not be created, or whose last 3 calls or own health checks all failed"""
        checker = getattr(getattr(self, "plugin_manager", None), "health_checker", None)
        unhealthy = checker.failures if checker else {}
        return [name for name, spec in list(self._loaded.items())
                if not spec.plugin or self._failures.get(name, 0) >= 3 or unhealthy.get(name, 0) >= 3]

    async def _supervisor(self):
        """Every health_check_interval, start the plugins whose missing secrets can be found now.
        [plugin_manager] auto_restart_failed: also restart the failing plugins, at most
        max_restart_attempts times until they work again."""
        while self.running:
            settings = self.config.get("plugin_manager", {})
            await asyncio.sleep(settings.get("health_check_interval", 30.0))
            limit = settings.get("max_restart_attempts", 3)
            failing = [n for n in self.failing_plugins() if n not in self._late]  # those are still being created
            missing = await self._find_secrets({n: self._loaded[n].config for n in failing
                                                if unresolved(self._loaded[n].config)})
            for name in failing:
                if name in missing:
                    if not unresolved(missing[name]):
                        logging.info(f"The secrets of plugin {name} are there now, starting it")
                        try:
                            await asyncio.shield(asyncio.ensure_future(self._restart_plugin(name)))
                        except Exception as e:
                            logging.error(f"Starting plugin {name} failed: {e}")
                    continue
                if not settings.get("auto_restart_failed", False):
                    continue
                attempt = self._restarts.get(name, 0) + 1
                if attempt > limit:
                    continue
                self._restarts[name] = attempt
                logging.warning(f"Plugin {name} is failing, restarting it (attempt {attempt} of {limit})")
                try:
                    # Shielded: a shutdown must not interrupt a half-finished swap
                    if await asyncio.shield(asyncio.ensure_future(self._restart_plugin(name))):
                        logging.info(f"Plugin {name} restarted")
                    elif attempt == limit:
                        logging.error(f"Giving up on plugin {name} after {limit} restarts")
                except Exception as e:
                    logging.error(f"Restarting plugin {name} failed: {e}")

    async def start(self):
        """Start the TelegrafPy agent"""
        # Store the event loop reference for use in threads
        self.event_loop = asyncio.get_running_loop()

        if not self.load_config():
            return False

        if not self.initialize_components():
            return False

        self.running = True
        self.internal_metrics["start_time"] = time.time()

        # Extension services that run next to the pipeline (web API)
        if self.extension_manager:
            self.extension_manager.start_services(self)

        if self.journal:
            await self._recover_pipeline()

        # Start metric buffer with processing callback
        self.metric_buffer.start(self._process_metrics_batch)

        # One thread per input: a slow or blocked gather() can only hold up itself,
        # never another input or the shared default executor. Threads are only created
        # when needed; the limit is high because a reload can add inputs.
        self._input_executor = ThreadPoolExecutor(max_workers=1000, thread_name_prefix="input")

        # Start input plugins
        names = {id(spec.plugin): name for name, spec in self._loaded.items()}
        for i, plugin in enumerate(self.input_plugins):
            self._start_input(names.get(id(plugin), f"input_{i}"), plugin)

        for name in list(self._late):
            self._watch_late(name)

        # Start monitoring tasks
        monitor_tasks = [asyncio.create_task(self._monitoring_worker()),
                         asyncio.create_task(self._supervisor())]

        logging.info("TelegrafPy V2 started successfully")

        try:
            # Wait for shutdown signal
            await self.shutdown_event.wait()

        finally:
            await self._stop_inputs()  # not cancelled: what they are reading would be lost
            # Cancel all tasks
            tasks = [*self._input_tasks.values(), *monitor_tasks]
            for task in tasks:
                task.cancel()

            # Wait for tasks to finish
            await asyncio.gather(*tasks, return_exceptions=True)

        return True

    def _record_plugin(self, plugin, metrics: int = 0, error: Any = None, partly: bool = False):
        """Add to a plugin's own counters: metrics gathered (inputs), received
        (processors, aggregators) or written (outputs), and failures. A call that failed
        only partly counts as an error, but not towards an automatic restart."""
        if error is not None:
            self.internal_metrics["errors"] += 1
        manager = getattr(self, "plugin_manager", None)
        # By instance: only outputs carry their configured name
        for name, info in manager.get_all_plugins().items() if manager else ():
            if info.instance is plugin:
                info.metrics_processed += metrics
                if error is not None:
                    info.error_count += 1
                    info.last_error = hide_secrets(str(error))
                if error is not None and not partly:
                    self._failures[name] = self._failures.get(name, 0) + 1
                else:
                    self._failures.pop(name, None)
                    checker = getattr(manager, "health_checker", None)
                    if not checker or checker.passed(name):  # else it would be restarted for ever
                        self._restarts.pop(name, None)

    async def _run_async_input_plugin(self, plugin):
        """Run an async input plugin"""
        await self._run_input_plugin(plugin, lambda: plugin.gather())

    async def _run_sync_input_plugin(self, plugin):
        """Run a sync input plugin in the inputs' thread pool, to avoid blocking the event loop"""
        loop = asyncio.get_running_loop()
        await self._run_input_plugin(plugin, lambda: loop.run_in_executor(self._input_executor, plugin.gather))

    async def _run_input_plugin(self, plugin, read):
        interval = getattr(plugin, 'interval', 5.0)

        while self.running and not self._input_stop(plugin).is_set():
            try:
                if self._paused(plugin):
                    await self._input_sleep(plugin, min(interval, 1.0))
                    continue
                error = None
                try:
                    metrics = await read()
                except Exception as e:
                    logging.error(f"Input {plugin.__class__.__name__} failed: {str(e) or repr(e)}")
                    metrics, error = getattr(e, "metrics", []), str(e) or repr(e)
                if metrics is not None:  # None: nothing was tried
                    self._record_plugin(plugin, len(metrics), error, partly=bool(metrics))
                await self._handle_input_metrics(metrics)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logging.error(f"Error handling metrics of {plugin.__class__.__name__}: {e}")

            await self._input_sleep(plugin, interval)
        else:
            if getattr(plugin, "collects_between_reads", False) and not self._paused(plugin):
                try:  # what arrived since the last read
                    metrics = await read()
                except Exception as e:
                    logging.error(f"Input {plugin.__class__.__name__} failed: {str(e) or repr(e)}")
                    metrics = getattr(e, "metrics", [])
                await self._handle_input_metrics(metrics)

    async def _handle_input_metrics(self, metrics: List[Metric]):
        """Hand over what an input has read, in portions that wait for room in the buffer:
        one read may bring more than fits. If nothing moves, the buffer's policy decides."""
        buffer = self.metric_buffer
        size = max(1, buffer.max_size // 10)
        patience = buffer.flush_interval + 5
        for i in range(0, len(metrics or ()), size):
            portion = metrics[i:i + size]
            deadline = time.monotonic() + patience
            while buffer.free() < len(portion) and self.running and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            if buffer.free() < len(portion):
                patience = 0  # stuck: do not wait again for every portion
            await self._buffer_metrics(portion)

    async def _buffer_metrics(self, metrics: List[Metric]):
        if not metrics:
            return

        def put_all():
            return sum(1 for metric in metrics if self.metric_buffer.put(metric))

        if getattr(self, "journal", None):
            put_all = functools.partial(self.journal.add, metrics, self.output_manager._line, put_all)

        # With the "block" policy put() waits for space, which must not happen on
        # the event loop (it would stall every other input and all outputs).
        if self.metric_buffer.backpressure_policy is BackpressurePolicy.BLOCK:
            accepted = await asyncio.to_thread(put_all)
        else:
            accepted = put_all()

        self.internal_metrics["total_metrics_received"] += accepted
        self.internal_metrics["errors"] += len(metrics) - accepted


    # def _process_metrics_batch(self, metrics: List[Metric]):
    #     """Process a batch of metrics (called by buffer)"""
    #     try:
    #         # Process through processor plugins
    #         processed_metrics = metrics
    #         for processor in self.processor_plugins:
    #             processed_metrics = processor.process(processed_metrics)

    #         self.internal_metrics["total_metrics_processed"] += len(processed_metrics)

    #         # Send to output manager asynchronously
    #         if processed_metrics:
    #             asyncio.create_task(self._send_metrics_to_outputs(processed_metrics))

    #     except Exception as e:
    #         logging.error(f"Error processing metrics batch: {e}")
    #         self.internal_metrics["errors"] += 1
    
    #  Aggregators are added in the method below in comparison to above one.
    def _process_metrics_batch(self, metrics: List[Metric]):
        with self._pipeline_lock:  # plugins are only exchanged between batches
            self._run_pipeline(metrics)
            if getattr(self, "journal", None) and self.journal.due():
                self._save_pipeline()

    def _pipeline_plugins(self):
        return {name: spec for name, spec in self._loaded.items()
                if spec.plugin and spec.section in ("processors", "aggregators")}

    def _save_pipeline(self):
        """For crash_safe, between two batches: save what is on its way through the pipeline"""
        try:
            # Everything sent so far has reached the files of its outputs once the event loop
            # gets to this: it starts tasks in order
            asyncio.run_coroutine_threadsafe(asyncio.sleep(0), self.event_loop).result(10)
            state = {name: (fingerprint(spec.config), {k: v for k, v in vars(spec.plugin).items() if k in STATE})
                     for name, spec in self._pipeline_plugins().items()}
            self.journal.checkpoint(state, lambda: [m for p in self.metric_buffer.partitions for m in list(p.queue)])
        except Exception as e:
            logging.error(f"Cannot save the metrics in the pipeline, a crash would lose them: {e!r}")
            self.journal.retry_later()

    async def _recover_pipeline(self):
        """Continue where a crashed run stopped"""
        state, metrics = await asyncio.to_thread(self.journal.load)
        plugins = self._pipeline_plugins()
        for name, (config, attributes) in state.items():
            if name in plugins and fingerprint(plugins[name].config) == config:
                vars(plugins[name].plugin).update(attributes)
            elif any(attributes.get(k) for k in WINDOWS):
                logging.warning(f"Plugin {name} is gone or has new settings: its saved windows are dropped")
        if metrics:
            logging.info(f"Processing {len(metrics)} metrics that were on their way when the agent crashed")

        def process():
            self.journal.pause()  # if this is interrupted, start over with the same files
            for i in range(0, len(metrics), 1000):
                self._process_metrics_batch(metrics[i:i + 1000])
            with self._pipeline_lock:
                self._save_pipeline()
        await asyncio.to_thread(process)

    def _run_pipeline(self, metrics: List[Metric]):
        """
        Process a batch of metrics. This is called by the MetricBuffer
        after it flushes a batch. The metrics go through processors,
        then aggregators, and finally are sent to the output manager.
        """
        try:
            # 1. Apply Processor Plugins
            # Metrics from the buffer are passed to the first processor,
            # and the output of one processor becomes the input of the next.
            current_metrics_in_pipeline = metrics
            for processor in self.processor_plugins:
                # A processor might filter, add, or modify metrics,
                # so the list length might change. One that raises is skipped for
                # this batch: its failure must not cost the other plugins their data.
                if self._paused(processor):
                    continue
                received = len(current_metrics_in_pipeline)
                try:
                    current_metrics_in_pipeline = processor.process(current_metrics_in_pipeline) or []
                    self._record_plugin(processor, received)
                except Exception as e:
                    logging.error(f"Processor {processor.__class__.__name__} failed, skipped for this batch: {e}")
                    self._record_plugin(processor, error=e)

            # Remember current values for the agentic tools. Here, so that processors have
            # already filtered them and aggregators have not yet dropped the originals.
            if self.agentic and self.agentic.observer:
                try:
                    self.agentic.observer.record_metrics(current_metrics_in_pipeline)
                except Exception as e:
                    logging.error(f"Could not record latest metrics: {e}")

            # 2. Apply Aggregator Plugins
            # Aggregators often buffer metrics internally and only produce aggregated
            # metrics when their specific time window (period) is met.
            # They also have a 'drop_original' flag.
            metrics_for_output_manager = []
            if self.aggregator_plugins:
                original_ids = {id(m) for m in current_metrics_in_pipeline}
                dropped = set()
                for aggregator in self.aggregator_plugins:
                    if self._paused(aggregator):
                        continue
                    # The aggregator's process_metrics method handles its internal buffering,
                    # checks if an aggregation window is complete, performs aggregation,
                    # and returns a list containing newly aggregated metrics and/or
                    # original metrics (if drop_original is False for that aggregator).
                    try:
                        aggregated_and_original_metrics = aggregator.process_metrics(current_metrics_in_pipeline)
                        self._record_plugin(aggregator, len(current_metrics_in_pipeline))
                    except Exception as e:
                        logging.error(f"Aggregator {aggregator.__class__.__name__} failed on this batch: {e}")
                        self._record_plugin(aggregator, error=e)
                        # It aggregated nothing, so it has no claim to drop the raw metrics
                        aggregated_and_original_metrics = current_metrics_in_pipeline
                    returned = {id(m) for m in aggregated_and_original_metrics or []}
                    dropped |= original_ids - returned
                    metrics_for_output_manager.extend(
                        m for m in aggregated_and_original_metrics or [] if id(m) not in original_ids)
                # An aggregator returns the originals it does not drop. As in Telegraf, one
                # drop_original aggregator matching a metric is enough to drop it; every
                # other original is emitted once, however many aggregators are configured.
                metrics_for_output_manager.extend(
                    m for m in current_metrics_in_pipeline if id(m) not in dropped)
            else:
                # If no aggregators are configured, the metrics that passed through
                # processors are directly sent to the output manager.
                metrics_for_output_manager.extend(current_metrics_in_pipeline)


            # Update internal metric for total processed metrics. This count
            # reflects metrics that have successfully passed through all
            # processing stages (processors and aggregators) and are ready for output.
            self.internal_metrics["total_metrics_processed"] += len(metrics_for_output_manager)

            # 3. Send to Async Output Manager
            if metrics_for_output_manager:
                if self.event_loop and not self.event_loop.is_closed():
                    future = asyncio.run_coroutine_threadsafe(
                        self._send_metrics_to_outputs(metrics_for_output_manager),
                        self.event_loop
                    )
                    self._pending_sends.add(future)
                    future.add_done_callback(self._pending_sends.discard)
                else:
                    logging.error("No running event loop available for async output processing")

        except Exception as e:
            logging.error(f"Error processing metrics batch: {e}")
            self.internal_metrics["errors"] += 1

    async def _send_metrics_to_outputs(self, metrics: List[Metric]):
        """Send metrics to outputs via output manager"""
        try:
            results = await self.output_manager.write_metrics(metrics)

            outputs = {getattr(o, "name", None): o for o in self.output_manager.outputs}
            for name, success in results.items():
                if success:
                    self._record_plugin(outputs.get(name), len(metrics))
                else:
                    self._record_plugin(outputs.get(name), error=self.output_manager.output_stats[name].last_error_message
                                        or "write failed")

            # Count successful sends
            successful_outputs = sum(1 for success in results.values() if success)
            if successful_outputs > 0:
                self.internal_metrics["total_metrics_sent"] += len(metrics)

        except Exception as e:
            logging.error(f"Error sending metrics to outputs: {e}")
            self.internal_metrics["errors"] += 1

    async def _monitoring_worker(self):
        """Background monitoring and metrics reporting"""
        while self.running:
            try:
                await asyncio.sleep(30.0)  # Report every 30 seconds

                # Log performance metrics
                await self._log_performance_metrics()

            except asyncio.CancelledError:
                break
            except Exception as e:
                logging.error(f"Error in monitoring worker: {e}")

    async def _log_performance_metrics(self):
        """Log current performance metrics"""
        uptime = time.time() - self.internal_metrics["start_time"]

        # Get component metrics
        buffer_metrics = self.metric_buffer.get_performance_metrics()
        output_metrics = self.output_manager.get_performance_metrics()
        plugin_metrics = self.plugin_manager.get_performance_metrics()

        # Calculate rates
        input_rate = self.internal_metrics["total_metrics_received"] / max(1, uptime)
        output_rate = self.internal_metrics["total_metrics_sent"] / max(1, uptime)

        performance_summary = {
            "uptime_seconds": uptime,
            "input_rate_per_sec": round(input_rate, 2),
            "output_rate_per_sec": round(output_rate, 2),
            "total_received": self.internal_metrics["total_metrics_received"],
            "total_processed": self.internal_metrics["total_metrics_processed"],
            "total_sent": self.internal_metrics["total_metrics_sent"],
            "total_errors": self.internal_metrics["errors"],
            "buffer_health": buffer_metrics["is_healthy"],
            "buffer_utilization": f"{buffer_metrics['buffer_utilization']:.2%}",
            "healthy_outputs": output_metrics["healthy_outputs"],
            "running_plugins": plugin_metrics["running_plugins"]
        }

        logging.info(f"Performance: {json.dumps(performance_summary, indent=2)}")

    async def _handle_config_change(self, change_event: ConfigChangeEvent):
        """Apply an edited configuration file to the running agent"""
        old, new = self.config, change_event.new_config
        old_extensions = self.extension_manager.extensions_config if self.extension_manager else None
        try:
            self.config = new
            if self.extension_manager:
                self.extension_manager.extensions_config = new.get("extensions", {})
            # Always compared with what is running, whatever sections changed: an earlier
            # edit may have been rejected, and secrets or [global] interval reach plugins too
            await self._apply_plugin_config()
        except ValueError as e:
            self.config = old
            if self.extension_manager:
                self.extension_manager.extensions_config = old_extensions
            self.config_manager.reject(change_event)
            logging.error(f"New configuration rejected, still running the previous one: {e}")
            return
        except Exception as e:
            logging.error(f"Failed to apply the plugin configuration: {e}")

        if 'global' in change_event.changed_sections:
            await self._handle_global_config_change(change_event)
        self._apply_runtime_settings(new)

        restart = self._needs_restart(old, new)
        if restart:
            logging.warning(f"Changes that take effect after a restart of the agent: {', '.join(restart)}")
        logging.info("Finished handling the configuration change")

    def _apply_runtime_settings(self, config: Dict[str, Any]):
        """Buffer and output manager settings that can change while running"""
        buffer = config.get('buffer', {})
        try:
            self.metric_buffer.backpressure_policy = BackpressurePolicy(
                buffer.get('backpressure_policy', 'drop_oldest'))
        except ValueError as e:
            logging.error(f"[buffer] {e}, keeping the previous policy")
        self.metric_buffer.batch_size = buffer.get('batch_size', 100)
        self.metric_buffer.flush_interval = buffer.get('flush_interval', 1.0)

        output = config.get('output_manager', {})
        self.output_manager.output_timeout = output.get('timeout', 30.0)
        self.output_manager.retry_attempts = output.get('retry_attempts', 3)
        self.output_manager.retry_delay = output.get('retry_delay', 1.0)
        self.output_manager.metric_buffer_limit = output.get('metric_buffer_limit', 10000)
        self.output_manager.enable_circuit_breaker = output.get('circuit_breaker', True)

        if self.plugin_manager.health_checker:
            self.plugin_manager.health_checker.check_interval = config.get(
                'plugin_manager', {}).get('health_check_interval', 30.0)

    @staticmethod
    def _needs_restart(old: Dict[str, Any], new: Dict[str, Any]) -> List[str]:
        """Changed settings that _handle_config_change cannot apply"""
        found = [f"[buffer] {key}" for key in ("max_size", "num_partitions")
                 if old.get("buffer", {}).get(key) != new.get("buffer", {}).get(key)]
        found += [f"[output_manager] {key}" for key in ("undelivered_path", "crash_safe")
                  if old.get("output_manager", {}).get(key) != new.get("output_manager", {}).get(key)]
        found += [f"[{section}]" for section in ("agentic", "logging") if old.get(section) != new.get(section)]
        before, after = old.get("extensions", {}), new.get("extensions", {})
        found += [f"[extensions] {key}" for key in sorted({*before, *after})
                  if (key.endswith("_enabled") or key == "web") and before.get(key) != after.get(key)]
        return found

    async def _handle_global_config_change(self, change_event: ConfigChangeEvent):
        """Handle global configuration changes"""
        global_config = change_event.new_config.get('global', {})

        # Update log level if changed
        if 'log_level' in global_config or 'debug' in global_config:
            new_level = self._log_level()
            logging.getLogger().setLevel(new_level)
            logging.info(f"Log level updated to {logging.getLevelName(new_level)}")

    def _stop_time_left(self) -> float:
        """Seconds left of [global] shutdown_timeout; the first call starts the clock.
        The default fits into the 10 seconds after which Docker kills a container."""
        if self._stop_by is None:
            self._stop_by = time.monotonic() + self.config.get("global", {}).get("shutdown_timeout", 8.0)
        return max(0.5, self._stop_by - time.monotonic())

    async def stop(self):
        """Stop the TelegrafPy agent gracefully"""
        if self._stopped:
            return
        self._stopped = True
        logging.info("Stopping TelegrafPy V2...")

        await self._stop_inputs()
        self.running = False
        self.shutdown_event.set()

        # Let a plugin change that is under way finish; later ones see _stopped
        try:
            await asyncio.wait_for(self._reload_lock.acquire(), self._stop_time_left())
            self._reload_lock.release()
        except asyncio.TimeoutError:
            logging.error("A plugin change did not finish in time, stopping anyway")

        if self.output_manager:
            self.output_manager.save_undelivered()

        # Stop components in reverse order
        stuck = False
        if self.metric_buffer:
            # Off the event loop: stop() joins the flush thread, and the loop has to
            # stay free to run the output writes that the final flush schedules.
            left = self._stop_time_left()
            try:
                await self._call_limited(left, self.metric_buffer.stop, left)
            except asyncio.TimeoutError:
                stuck = True
                logging.error("A processor or aggregator is stuck, "
                              + ("the metrics waiting for it are kept for the next start"
                                 if getattr(self, "journal", None) else "the metrics waiting for it are lost"))

        if getattr(self, "_input_executor", None):
            self._input_executor.shutdown(wait=False, cancel_futures=True)

        if self.output_manager:
            # Emit the last partial window of aggregators (and of windowed processors),
            # then wait for in-flight writes
            # ponytail: a processor's flushed metrics go straight to the outputs, not
            # through later processors/aggregators; route them if that ever matters.
            final = []
            for plugin in self.processor_plugins + self.aggregator_plugins:
                flush = getattr(plugin, "flush", None)
                if not flush or stuck:
                    continue
                try:
                    final.extend(await self._call_limited(self._stop_time_left(), flush) or [])
                except Exception as e:
                    logging.error(f"Error flushing {plugin.__class__.__name__}: {e!r}")
            sends = [asyncio.wrap_future(f) for f in list(self._pending_sends)]
            if final:
                sends.append(asyncio.ensure_future(self._send_metrics_to_outputs(final)))
            # The event loop starts tasks in order: after this one, all of the above have
            # reached their outputs, and close() waits for each output on its own
            await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(
                asyncio.sleep(0), asyncio.get_running_loop()))
            await self.output_manager.close(self._stop_time_left())
            if sends:
                await asyncio.wait(sends, timeout=1.0)
            if getattr(self, "journal", None) and not stuck:
                self.journal.clear()

        if self.plugin_manager:
            await asyncio.wrap_future(call_in_thread(self.plugin_manager.stop, self._stop_time_left()))

        if self.config_manager:
            self.config_manager.shutdown()

        if self.extension_manager:
            self.extension_manager.shutdown_extensions()

        if self.agentic:
            self.agentic.stop()

        logging.info("TelegrafPy V2 stopped")

    def get_status(self) -> Dict[str, Any]:
        """Get current agent status"""
        uptime = time.time() - self.internal_metrics["start_time"]

        status = {
            "running": self.running,
            "uptime_seconds": uptime,
            "internal_metrics": self.internal_metrics.copy()
        }

        if self.metric_buffer:
            status["buffer"] = self.metric_buffer.get_performance_metrics()

        if self.output_manager:
            status["outputs"] = self.output_manager.get_performance_metrics()

        if self.plugin_manager:
            status["plugins"] = self.plugin_manager.get_performance_metrics()

        if self.config_manager:
            status["config"] = self.config_manager.get_status()

        if self.extension_manager:
            status["extensions"] = self.extension_manager.get_extension_status()

        if self.agentic:
            status["agentic"] = self.agentic.get_status()

        return status


def setup_signal_handlers(agent: TelegrafPyV2):
    """Setup signal handlers for graceful shutdown"""

    # Only request shutdown here; main() runs agent.stop() exactly once in its finally block
    loop = asyncio.get_running_loop()

    def request_shutdown(signum):
        logging.info(f"Received signal {signum}, initiating graceful shutdown...")
        agent.shutdown_event.set()

    signals = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGBREAK"):  # Windows: Ctrl+Break
        signals.append(signal.SIGBREAK)
    for sig in signals:
        try:
            loop.add_signal_handler(sig, request_shutdown, sig)
        except NotImplementedError:  # Windows
            signal.signal(sig, lambda signum, frame: loop.call_soon_threadsafe(request_shutdown, signum))


async def main():
    """Main entry point"""
    parser = argparse.ArgumentParser(description="TelegrafPy V2 - High-Performance Metric Collection")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--config", "-c", help="Configuration file path")
    what.add_argument("--encrypt-secrets", nargs=2, metavar=("JSON", "ENCRYPTED"),
                      help="Encrypt a JSON file with secrets for [secrets.file] and exit")
    parser.add_argument("--debug", "-d", action="store_true", help="Enable debug logging")
    parser.add_argument("--version", action="version", version=f"TelegrafPy {__version__}")
    parser.add_argument("--validate-config", action="store_true",
                        help="Validate configuration and exit (don't start the pipeline)")

    args = parser.parse_args()

    if args.encrypt_secrets:
        from core.secret_manager import encrypt_file
        try:
            encrypt_file(*args.encrypt_secrets)
        except (OSError, ValueError) as e:
            sys.exit(f"Not encrypted: {e}")
        return

    # Create agent
    agent = TelegrafPyV2(args.config, debug=args.debug)

    try:
        if args.validate_config:
            # Validate-only mode: load config, instantiate plugins, report errors, exit
            errors = agent.validate_config_only()
            if errors:
                print(f"\n❌ Configuration validation FAILED ({len(errors)} error{'s' if len(errors) > 1 else ''}):\n")
                for i, err in enumerate(errors, 1):
                    print(f"  {i}. {err}")
                sys.exit(1)
            else:
                print("\n✅ Configuration validation passed!")
                print(f"   Inputs:      {len(agent.input_plugins)}")
                print(f"   Processors:  {len(agent.processor_plugins)}")
                print(f"   Aggregators: {len(agent.aggregator_plugins)}")
                print(f"   Outputs:     {len(agent.output_plugins)}")
                sys.exit(0)

        # Normal mode: start the pipeline
        setup_signal_handlers(agent)
        success = await agent.start()
        if not success:
            sys.exit(1)

    except KeyboardInterrupt:
        logging.info("Interrupted by user")
    except Exception as e:
        logging.error(f"Fatal error: {e}")
        sys.exit(1)
    finally:
        if not args.validate_config:
            await agent.stop()


def cli():
    """Sync entry point (console script: telegrafpy)"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # Windows code pages cannot print every symbol
    code = 0
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.info("Shutdown complete")
    except SystemExit as e:
        code = e.code
    # Python would wait for ever for a thread that hangs in a plugin
    deadline = time.monotonic() + 0.5
    threads = [t for t in threading.enumerate() if not t.daemon and t is not threading.current_thread()]
    for thread in threads:
        thread.join(max(0, deadline - time.monotonic()))
    if any(t.is_alive() for t in threads) and isinstance(code, (int, type(None))):
        logging.info("Not waiting for plugin calls that are still running")
        logging.shutdown()
        sys.stdout.flush()
        os._exit(code or 0)
    sys.exit(code)


if __name__ == "__main__":
    cli()