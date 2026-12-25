#!/usr/bin/env python3
"""
TelegrafPy V2 - High-Performance, Scalable Metric Collection
Production-ready implementation with async processing and fault tolerance
"""

import asyncio
import argparse
import logging
import logging.handlers
import os
import signal
import sys
import threading
import time
import json
from concurrent.futures import Future, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Dict, List, Any, Optional

import toml

import functools

from base import Metric
from filter import Filter
from core.buffer import MetricBuffer, BackpressurePolicy
from core.output_manager import AsyncOutputManager
from core.plugin_manager import PluginManager
from core.config_manager import ConfigManager, ConfigChangeEvent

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


class TelegrafPyV2:
    """High-performance, scalable metric collection agent"""

    def __init__(self, config_path: str):
        self.config_path = config_path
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

    def _setup_logging(self):
        """Set up logging with optional log rotation.

        Config keys (under [logging] in TOML):
          log_file           path to log file           (default: telegrafpy.log)
          max_bytes          max size before rotation    (default: 10MB)
          backup_count       rotated files to keep       (default: 5)
          level              log level string            (default: INFO)
        """
        log_cfg = self.config.get("logging", {}) if self.config else {}
        log_file    = log_cfg.get("log_file",     os.environ.get("TELEGRAFPY_LOG_FILE", "telegrafpy.log"))
        max_bytes   = int(log_cfg.get("max_bytes",    10 * 1024 * 1024))   # 10 MB
        backup_count = int(log_cfg.get("backup_count", 5))
        level_str   = log_cfg.get("level",        os.environ.get("TELEGRAFPY_LOG_LEVEL", "INFO")).upper()
        level       = getattr(logging, level_str, logging.INFO)

        fmt = logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")

        # Rotating file handler — prevents unbounded log growth
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            log_file, maxBytes=max_bytes, backupCount=backup_count
        )
        file_handler.setFormatter(fmt)

        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setFormatter(fmt)

        root = logging.getLogger()
        root.setLevel(level)
        # Avoid duplicate handlers if called more than once
        root.handlers.clear()
        root.addHandler(file_handler)
        root.addHandler(console_handler)

    def validate_config_only(self) -> List[str]:
        """Validate configuration without starting the pipeline.

        Returns a list of validation errors (empty = all OK).
        """
        errors = []

        if not self.load_config():
            return ["Config load failed (see log output above)"]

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
                    self.plugin_manager.bind_config(plugin_class, plugin_config)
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
            self.plugin_manager = PluginManager(enable_health_checks=True)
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
            self._initialize_input_plugins()
            self._initialize_processor_plugins()
            self._initialize_aggregator_plugins()
            self._initialize_output_plugins()

            # Initialize output manager
            output_config = self.config.get('output_manager', {})
            self.output_manager = AsyncOutputManager(
                outputs=self.output_plugins,
                max_concurrent_outputs=output_config.get('max_concurrent', 10),
                output_timeout=output_config.get('timeout', 30.0),
                enable_circuit_breaker=output_config.get('circuit_breaker', True),
                retry_attempts=output_config.get('retry_attempts', 3)
            )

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
                future = running = Future()

                def work():
                    try:
                        future.set_result(func(*args))
                    except BaseException as e:
                        future.set_exception(e)

                # A daemon thread, unlike a pool thread, does not block interpreter exit
                threading.Thread(target=work, name="processor", daemon=True).start()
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
        """Apply interval and namepass/namedrop/tagpass/tagdrop for any plugin,
        whether or not its constructor knows about them."""
        if method == "gather":
            if "interval" in plugin_config:
                plugin.interval = plugin_config["interval"]
            elif not hasattr(plugin, "interval"):
                plugin.interval = self.config.get("global", {}).get("interval", 5.0)

        if method == "process" and plugin_config.get("process_timeout"):
            self._limit_process_time(plugin, plugin_config["process_timeout"])

        keys = ("namepass", "namedrop", "tagpass", "tagdrop")
        if not any(plugin_config.get(k) for k in keys):
            return
        keep = Filter(*(plugin_config.get(k) for k in keys)).filter_metric
        original = getattr(plugin, method)

        if method == "gather":
            # Inputs: drop non-matching metrics after gathering
            if asyncio.iscoroutinefunction(original):
                @functools.wraps(original)
                async def wrapped():
                    return [m for m in (await original() or []) if keep(m)]
            else:
                @functools.wraps(original)
                def wrapped():
                    return [m for m in (original() or []) if keep(m)]
        elif method == "write":
            # Outputs: only write matching metrics
            @functools.wraps(original)
            def wrapped(metrics):
                selected = [m for m in metrics if keep(m)]
                return original(selected) if selected else None
        else:
            # Processors/aggregators: non-matching metrics pass through untouched
            @functools.wraps(original)
            def wrapped(metrics):
                selected = [m for m in metrics if keep(m)]
                rest = [m for m in metrics if not keep(m)]
                return (original(selected) or []) + rest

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

    def _initialize_input_plugins(self):
        """Initialize input plugins from configuration (core and extensions)"""
        for _, plugin_name, plugin_type, plugin_config in self._plugin_specs('inputs'):
            try:
                # Create plugin using plugin manager
                plugin = self.plugin_manager.create_input_plugin(
                    plugin_type, plugin_name, plugin_config
                )

                if plugin:
                    self._apply_common_config(plugin, plugin_config, "gather")
                    self.input_plugins.append(plugin)
                    logging.info(f"Initialized input plugin: {plugin_name}")
                else:
                    logging.error(f"Failed to create input plugin: {plugin_name}")

            except Exception as e:
                logging.error(f"Error initializing input plugin {plugin_name}: {e}")

    def _initialize_processor_plugins(self):
        """Initialize processor plugins from configuration (core and extensions)"""
        for _, plugin_name, plugin_type, plugin_config in self._plugin_specs('processors'):
            try:
                # Create plugin using plugin manager
                plugin = self.plugin_manager.create_processor_plugin(
                    plugin_type, plugin_name, plugin_config
                )

                if plugin:
                    self._apply_common_config(plugin, plugin_config, "process")
                    self.processor_plugins.append(plugin)
                    logging.info(f"Initialized processor plugin: {plugin_name}")
                else:
                    logging.error(f"Failed to create processor plugin: {plugin_name}")

            except Exception as e:
                logging.error(f"Error initializing processor plugin {plugin_name}: {e}")

    def _initialize_aggregator_plugins(self):
        """Initialize aggregator plugins from configuration"""
        for _, plugin_name, plugin_type, plugin_config in self._plugin_specs('aggregators'):
            try:
                # Create plugin using plugin manager
                plugin = self.plugin_manager.create_aggregator_plugin(
                    plugin_type, plugin_name, plugin_config
                )

                if plugin:
                    self._apply_common_config(plugin, plugin_config, "process_metrics")
                    self.aggregator_plugins.append(plugin)
                    logging.info(f"Initialized aggregator plugin: {plugin_name}")
                else:
                    logging.error(f"Failed to create aggregator plugin: {plugin_name}")

            except Exception as e:
                logging.error(f"Error initializing aggregator plugin {plugin_name}: {e}")

    def _initialize_output_plugins(self):
        """Initialize output plugins from configuration"""
        for _, plugin_name, plugin_type, plugin_config in self._plugin_specs('outputs'):
            try:
                # Create plugin using plugin manager
                plugin = self.plugin_manager.create_output_plugin(
                    plugin_type, plugin_name, plugin_config
                )

                if plugin:
                    self._apply_common_config(plugin, plugin_config, "write")
                    plugin.name = plugin_name  # keys its stats and circuit breaker
                    self.output_plugins.append(plugin)
                    logging.info(f"Initialized output plugin: {plugin_name}")
                else:
                    logging.error(f"Failed to create output plugin: {plugin_name}")

            except Exception as e:
                logging.error(f"Error initializing output plugin {plugin_name}: {e}")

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

        # Start metric buffer with processing callback
        self.metric_buffer.start(self._process_metrics_batch)

        # One thread per input: a slow or blocked gather() can only hold up itself,
        # never another input or the shared default executor.
        self._input_executor = ThreadPoolExecutor(
            max_workers=max(1, len(self.input_plugins)), thread_name_prefix="input")

        # Start input plugins
        input_tasks = []
        for plugin in self.input_plugins:
            if asyncio.iscoroutinefunction(plugin.gather):
                task = asyncio.create_task(self._run_async_input_plugin(plugin))
            else:
                task = asyncio.create_task(self._run_sync_input_plugin(plugin))
            input_tasks.append(task)

        # Start monitoring task
        monitor_task = asyncio.create_task(self._monitoring_worker())

        logging.info("TelegrafPy V2 started successfully")

        try:
            # Wait for shutdown signal
            await self.shutdown_event.wait()

        finally:
            # Cancel all tasks
            for task in input_tasks:
                task.cancel()

            monitor_task.cancel()

            # Wait for tasks to finish
            await asyncio.gather(*input_tasks, monitor_task, return_exceptions=True)

        return True

    def _record_plugin(self, plugin, metrics: int = 0, error: Any = None):
        """Add to a plugin's own counters: metrics gathered (inputs), received
        (processors, aggregators) or written (outputs), and failures."""
        manager = getattr(self, "plugin_manager", None)
        # By instance: only outputs carry their configured name
        for info in manager.get_all_plugins().values() if manager else ():
            if info.instance is plugin:
                info.metrics_processed += metrics
                if error is not None:
                    info.error_count += 1
                    info.last_error = str(error)

    async def _run_async_input_plugin(self, plugin):
        """Run an async input plugin"""
        interval = getattr(plugin, 'interval', 5.0)

        while self.running:
            try:
                metrics = await plugin.gather()
                self._record_plugin(plugin, len(metrics or []))
                await self._handle_input_metrics(metrics)

                await asyncio.sleep(interval)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logging.error(f"Error in async input plugin {plugin.__class__.__name__}: {e}")
                self._record_plugin(plugin, error=e)
                await asyncio.sleep(1.0)  # Brief pause on error

    async def _run_sync_input_plugin(self, plugin):
        """Run a sync input plugin in thread pool"""
        interval = getattr(plugin, 'interval', 5.0)

        while self.running:
            try:
                # Run in the inputs' thread pool to avoid blocking the event loop
                loop = asyncio.get_event_loop()
                metrics = await loop.run_in_executor(self._input_executor, plugin.gather)
                self._record_plugin(plugin, len(metrics or []))
                await self._handle_input_metrics(metrics)

                await asyncio.sleep(interval)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logging.error(f"Error in sync input plugin {plugin.__class__.__name__}: {e}")
                self._record_plugin(plugin, error=e)
                await asyncio.sleep(1.0)  # Brief pause on error

    async def _handle_input_metrics(self, metrics: List[Metric]):
        """Handle metrics from input plugins"""
        if not metrics:
            return

        def put_all():
            return sum(1 for metric in metrics if self.metric_buffer.put(metric))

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
                received = len(current_metrics_in_pipeline)
                try:
                    current_metrics_in_pipeline = processor.process(current_metrics_in_pipeline) or []
                    self._record_plugin(processor, received)
                except Exception as e:
                    logging.error(f"Processor {processor.__class__.__name__} failed, skipped for this batch: {e}")
                    self.internal_metrics["errors"] += 1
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
                    # The aggregator's process_metrics method handles its internal buffering,
                    # checks if an aggregation window is complete, performs aggregation,
                    # and returns a list containing newly aggregated metrics and/or
                    # original metrics (if drop_original is False for that aggregator).
                    try:
                        aggregated_and_original_metrics = aggregator.process_metrics(current_metrics_in_pipeline)
                        self._record_plugin(aggregator, len(current_metrics_in_pipeline))
                    except Exception as e:
                        logging.error(f"Aggregator {aggregator.__class__.__name__} failed on this batch: {e}")
                        self.internal_metrics["errors"] += 1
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
        """Handle configuration changes for hot reload"""
        try:
            logging.info(f"Processing configuration change. Sections changed: {change_event.changed_sections}")

            # Update internal config reference
            self.config = change_event.new_config

            # Handle different types of configuration changes
            if 'global' in change_event.changed_sections:
                await self._handle_global_config_change(change_event)

            if 'buffer' in change_event.changed_sections:
                await self._handle_buffer_config_change(change_event)

            if any(section in change_event.changed_sections for section in ['inputs', 'processors', 'aggregators', 'outputs']):
                await self._handle_plugin_config_change(change_event)

            if 'output_manager' in change_event.changed_sections:
                await self._handle_output_manager_config_change(change_event)

            logging.info("Configuration changes applied successfully")

        except Exception as e:
            logging.error(f"Failed to handle configuration change: {e}")
            # In production, you might want to implement rollback logic here

    async def _handle_global_config_change(self, change_event: ConfigChangeEvent):
        """Handle global configuration changes"""
        global_config = change_event.new_config.get('global', {})

        # Update log level if changed
        if 'log_level' in global_config:
            new_level = global_config['log_level']
            logging.getLogger().setLevel(getattr(logging, new_level, logging.INFO))
            logging.info(f"Log level updated to {new_level}")

    async def _handle_buffer_config_change(self, change_event: ConfigChangeEvent):
        """Handle buffer configuration changes"""
        # Note: Buffer changes typically require restart since the buffer is actively running
        # For now, just log the change
        logging.warning("Buffer configuration changed. Full restart recommended for these changes to take effect.")

    async def _handle_plugin_config_change(self, change_event: ConfigChangeEvent):
        """Handle plugin configuration changes"""
        # This is a simplified implementation
        # In production, you'd want more granular plugin management
        logging.warning("Plugin configuration changed. Full restart recommended for these changes to take effect.")

        # TODO: Implement dynamic plugin reload
        # - Compare old vs new plugin configurations
        # - Stop removed plugins
        # - Start new plugins
        # - Restart changed plugins

    async def _handle_output_manager_config_change(self, change_event: ConfigChangeEvent):
        """Handle output manager configuration changes"""
        logging.warning("Output manager configuration changed. Full restart recommended for these changes to take effect.")

    async def stop(self):
        """Stop the TelegrafPy agent gracefully"""
        if self._stopped:
            return
        self._stopped = True
        logging.info("Stopping TelegrafPy V2...")

        self.running = False
        self.shutdown_event.set()

        # Stop components in reverse order
        if self.metric_buffer:
            # Off the event loop: stop() joins the flush thread, and the loop has to
            # stay free to run the output writes that the final flush schedules.
            await asyncio.to_thread(self.metric_buffer.stop, 30.0)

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
                if not flush:
                    continue
                try:
                    final.extend(flush() or [])
                except Exception as e:
                    logging.error(f"Error flushing {plugin.__class__.__name__}: {e}")
            if final:
                await self._send_metrics_to_outputs(final)
            if self._pending_sends:
                await asyncio.gather(*(asyncio.wrap_future(f) for f in list(self._pending_sends)),
                                     return_exceptions=True)
            await self.output_manager.close()

        if self.plugin_manager:
            self.plugin_manager.stop()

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

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, request_shutdown, sig)
        except NotImplementedError:  # Windows
            signal.signal(sig, lambda signum, frame: loop.call_soon_threadsafe(request_shutdown, signum))


async def main():
    """Main entry point"""
    parser = argparse.ArgumentParser(description="TelegrafPy V2 - High-Performance Metric Collection")
    parser.add_argument("--config", "-c", required=True, help="Configuration file path")
    parser.add_argument("--debug", "-d", action="store_true", help="Enable debug logging")
    parser.add_argument("--validate-config", action="store_true",
                        help="Validate configuration and exit (don't start the pipeline)")

    args = parser.parse_args()

    if args.debug:
        logging.getLogger().setLevel(logging.DEBUG)

    # Create agent
    agent = TelegrafPyV2(args.config)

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
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.info("Shutdown complete")
        sys.exit(0)


if __name__ == "__main__":
    cli()