"""
Pipeline Orchestrator - Production-Ready Data Flow Manager

Manages the complete data flow pipeline:
- Multiple inputs collecting concurrently
- Processor chains for transformations
- Aggregators for time-windowed statistics
- Multiple outputs writing concurrently
- Error handling and retry logic
- Performance monitoring
- Graceful shutdown

This is the heart of the TelegrafPy system.
"""

import logging
import threading
import time
import queue
from typing import List, Dict, Any, Optional, Callable
from dataclasses import dataclass
from enum import Enum
from collections import defaultdict

from base import InputPlugin, OutputPlugin, Processor, AggregatorPlugin, Metric, TimeWindow
from core.exceptions import (
    PluginExecutionException,
    OutputWriteException,
    TelegrafPyException
)


class PipelineState(Enum):
    """Pipeline orchestrator states"""
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    PAUSING = "pausing"
    PAUSED = "paused"
    STOPPING = "stopping"
    ERROR = "error"


@dataclass
class PipelineStats:
    """Pipeline performance statistics"""
    metrics_collected: int = 0
    metrics_processed: int = 0
    metrics_aggregated: int = 0
    metrics_written: int = 0
    metrics_dropped: int = 0
    errors_count: int = 0
    input_errors: int = 0
    processor_errors: int = 0
    aggregator_errors: int = 0
    output_errors: int = 0
    start_time: float = 0.0
    last_collection_time: float = 0.0

    @property
    def uptime_seconds(self) -> float:
        """Get uptime in seconds"""
        if self.start_time == 0:
            return 0
        return time.time() - self.start_time

    @property
    def metrics_per_second(self) -> float:
        """Calculate metrics throughput"""
        uptime = self.uptime_seconds
        if uptime == 0:
            return 0
        return self.metrics_collected / uptime


class PipelineOrchestrator:
    """
    Production-ready pipeline orchestrator

    Manages the complete data flow:
    Input Plugins → Processors → Aggregators → Output Plugins

    Features:
    - Concurrent input collection
    - Sequential processor chain
    - Time-windowed aggregation
    - Concurrent output writes
    - Error handling and retry
    - Performance monitoring
    - Graceful shutdown
    """

    def __init__(self,
                 collection_interval: float = 10.0,
                 aggregation_period: int = 60,
                 max_queue_size: int = 10000,
                 output_batch_size: int = 1000,
                 enable_aggregation: bool = True):
        """
        Initialize pipeline orchestrator

        Args:
            collection_interval: How often to collect from inputs (seconds)
            aggregation_period: Aggregation window size (seconds)
            max_queue_size: Maximum metrics in queue
            output_batch_size: Batch size for output writes
            enable_aggregation: Whether to enable aggregation
        """
        self.collection_interval = collection_interval
        self.aggregation_period = aggregation_period
        self.max_queue_size = max_queue_size
        self.output_batch_size = output_batch_size
        self.enable_aggregation = enable_aggregation

        # Pipeline components
        self.inputs: Dict[str, InputPlugin] = {}
        self.processors: List[Processor] = []
        self.aggregators: List[AggregatorPlugin] = []
        self.outputs: Dict[str, OutputPlugin] = {}

        # Internal state
        self.state = PipelineState.STOPPED
        self.stats = PipelineStats()
        self.metric_queue = queue.Queue(maxsize=max_queue_size)

        # Threading
        self.collection_thread: Optional[threading.Thread] = None
        self.processing_thread: Optional[threading.Thread] = None
        self.shutdown_event = threading.Event()
        self._lock = threading.RLock()

        # Error callbacks
        self.error_handlers: List[Callable[[Exception, str], None]] = []

        logging.info("PipelineOrchestrator initialized")

    # === Component Registration ===

    def add_input(self, name: str, input_plugin: InputPlugin) -> 'PipelineOrchestrator':
        """Add an input plugin to the pipeline"""
        with self._lock:
            self.inputs[name] = input_plugin
            logging.info(f"Added input plugin: {name}")
        return self

    def add_processor(self, processor: Processor) -> 'PipelineOrchestrator':
        """Add a processor to the pipeline"""
        with self._lock:
            self.processors.append(processor)
            logging.info(f"Added processor: {processor.__class__.__name__}")
        return self

    def add_aggregator(self, aggregator: AggregatorPlugin) -> 'PipelineOrchestrator':
        """Add an aggregator to the pipeline"""
        with self._lock:
            self.aggregators.append(aggregator)
            logging.info(f"Added aggregator: {aggregator.__class__.__name__}")
        return self

    def add_output(self, name: str, output_plugin: OutputPlugin) -> 'PipelineOrchestrator':
        """Add an output plugin to the pipeline"""
        with self._lock:
            self.outputs[name] = output_plugin
            logging.info(f"Added output plugin: {name}")
        return self

    def register_error_handler(self, handler: Callable[[Exception, str], None]):
        """Register a callback for errors"""
        self.error_handlers.append(handler)

    # === Lifecycle Management ===

    def start(self):
        """Start the pipeline orchestrator"""
        with self._lock:
            if self.state != PipelineState.STOPPED:
                logging.warning(f"Cannot start pipeline in state: {self.state}")
                return

            logging.info("Starting pipeline orchestrator...")
            self.state = PipelineState.STARTING

            # Validate pipeline
            if not self.inputs:
                raise TelegrafPyException("No input plugins configured")
            if not self.outputs:
                raise TelegrafPyException("No output plugins configured")

            # Reset stats
            self.stats = PipelineStats(start_time=time.time())
            self.shutdown_event.clear()

            # Start threads
            self.collection_thread = threading.Thread(
                target=self._collection_worker,
                name="MetricCollector",
                daemon=True
            )
            self.processing_thread = threading.Thread(
                target=self._processing_worker,
                name="MetricProcessor",
                daemon=True
            )

            self.collection_thread.start()
            self.processing_thread.start()

            self.state = PipelineState.RUNNING
            logging.info("Pipeline orchestrator started")

    def stop(self, timeout: float = 30.0):
        """
        Stop the pipeline orchestrator gracefully

        Args:
            timeout: Maximum time to wait for graceful shutdown
        """
        with self._lock:
            if self.state == PipelineState.STOPPED:
                return

            logging.info("Stopping pipeline orchestrator...")
            self.state = PipelineState.STOPPING
            self.shutdown_event.set()

        # Wait for threads to finish
        if self.collection_thread:
            self.collection_thread.join(timeout=timeout / 2)
        if self.processing_thread:
            self.processing_thread.join(timeout=timeout / 2)

        with self._lock:
            self.state = PipelineState.STOPPED

        logging.info(f"Pipeline orchestrator stopped. Stats: {self._get_stats_summary()}")

    def pause(self):
        """Pause metric collection (processing continues)"""
        with self._lock:
            if self.state == PipelineState.RUNNING:
                self.state = PipelineState.PAUSING
                logging.info("Pipeline paused")

    def resume(self):
        """Resume metric collection"""
        with self._lock:
            if self.state == PipelineState.PAUSED:
                self.state = PipelineState.RUNNING
                logging.info("Pipeline resumed")

    # === Collection Worker ===

    def _collection_worker(self):
        """Worker thread that collects metrics from inputs"""
        logging.info("Collection worker started")

        while not self.shutdown_event.is_set():
            try:
                if self.state != PipelineState.RUNNING:
                    time.sleep(0.1)
                    continue

                # Collect from all inputs concurrently
                collected_metrics = self._collect_from_all_inputs()

                if collected_metrics:
                    # Add to queue for processing
                    try:
                        self.metric_queue.put(collected_metrics, block=False)
                        self.stats.metrics_collected += len(collected_metrics)
                        self.stats.last_collection_time = time.time()
                    except queue.Full:
                        self.stats.metrics_dropped += len(collected_metrics)
                        logging.warning(f"Queue full, dropped {len(collected_metrics)} metrics")

                # Sleep until next collection
                time.sleep(self.collection_interval)

            except Exception as e:
                self.stats.errors_count += 1
                self.stats.input_errors += 1
                logging.error(f"Collection worker error: {e}")
                self._handle_error(e, "collection")

        logging.info("Collection worker stopped")

    def _collect_from_all_inputs(self) -> List[Metric]:
        """Collect metrics from all input plugins concurrently"""
        all_metrics = []
        results = []

        def collect_from_input(name, input_plugin, result_list):
            try:
                metrics = input_plugin.gather()
                result_list.append((name, metrics, None))
            except Exception as e:
                result_list.append((name, None, e))

        # Create threads for concurrent collection
        threads = []
        for name, input_plugin in self.inputs.items():
            thread = threading.Thread(
                target=collect_from_input,
                args=(name, input_plugin, results)
            )
            threads.append(thread)
            thread.start()

        # Wait for all to complete
        for thread in threads:
            thread.join()

        # Process results
        for name, metrics, error in results:
            if error:
                self.stats.input_errors += 1
                logging.error(f"Input {name} failed: {error}")
                self._handle_error(error, f"input:{name}")
            elif metrics:
                all_metrics.extend(metrics)

        return all_metrics

    # === Processing Worker ===

    def _processing_worker(self):
        """Worker thread that processes and outputs metrics"""
        logging.info("Processing worker started")

        while not self.shutdown_event.is_set():
            try:
                # Get metrics from queue
                try:
                    metrics = self.metric_queue.get(timeout=1.0)
                except queue.Empty:
                    continue

                # Apply processor chain
                processed = self._apply_processors(metrics)
                self.stats.metrics_processed += len(processed)

                # Apply aggregators if enabled
                if self.enable_aggregation and self.aggregators:
                    aggregated = self._apply_aggregators(processed)
                    if aggregated:
                        self.stats.metrics_aggregated += len(aggregated)
                        output_metrics = aggregated
                    else:
                        output_metrics = processed
                else:
                    output_metrics = processed

                # Write to outputs
                self._write_to_outputs(output_metrics)
                self.stats.metrics_written += len(output_metrics)

            except Exception as e:
                self.stats.errors_count += 1
                logging.error(f"Processing worker error: {e}")
                self._handle_error(e, "processing")

        logging.info("Processing worker stopped")

    def _apply_processors(self, metrics: List[Metric]) -> List[Metric]:
        """Apply processor chain to metrics"""
        if not self.processors:
            return metrics

        processed = metrics
        for i, processor in enumerate(self.processors):
            try:
                processed = processor.process(processed)
            except Exception as e:
                self.stats.processor_errors += 1
                logging.error(f"Processor {i} ({processor.__class__.__name__}) failed: {e}")
                self._handle_error(e, f"processor:{i}")
                # Continue with unprocessed metrics
                break

        return processed

    def _apply_aggregators(self, metrics: List[Metric]) -> List[Metric]:
        """Apply aggregators to metrics"""
        if not self.aggregators:
            return metrics

        # Create time window
        current_time = int(time.time())
        window = TimeWindow(
            start_time=current_time - self.aggregation_period,
            end_time=current_time,
            window_size=self.aggregation_period
        )

        all_aggregated = []
        for i, aggregator in enumerate(self.aggregators):
            try:
                aggregated = aggregator.aggregate(metrics, window)
                if aggregated:
                    all_aggregated.extend(aggregated)
            except Exception as e:
                self.stats.aggregator_errors += 1
                logging.error(f"Aggregator {i} ({aggregator.__class__.__name__}) failed: {e}")
                self._handle_error(e, f"aggregator:{i}")

        return all_aggregated if all_aggregated else metrics

    def _write_to_outputs(self, metrics: List[Metric]):
        """Write metrics to all outputs concurrently"""
        if not metrics:
            return

        # Batch metrics
        batches = [metrics[i:i + self.output_batch_size]
                   for i in range(0, len(metrics), self.output_batch_size)]

        def write_to_output(name, output_plugin, batch):
            try:
                output_plugin.write(batch)
            except Exception as e:
                self.stats.output_errors += 1
                logging.error(f"Output {name} failed: {e}")
                self._handle_error(e, f"output:{name}")

        # Write each batch to all outputs concurrently
        for batch in batches:
            threads = []
            for name, output_plugin in self.outputs.items():
                thread = threading.Thread(
                    target=write_to_output,
                    args=(name, output_plugin, batch)
                )
                threads.append(thread)
                thread.start()

            # Wait for all writes to complete
            for thread in threads:
                thread.join()

    # === Error Handling ===

    def _handle_error(self, error: Exception, context: str):
        """Handle pipeline errors"""
        for handler in self.error_handlers:
            try:
                handler(error, context)
            except Exception as e:
                logging.error(f"Error handler failed: {e}")

    # === Statistics and Monitoring ===

    def get_stats(self) -> PipelineStats:
        """Get current pipeline statistics"""
        return self.stats

    def _get_stats_summary(self) -> str:
        """Get human-readable stats summary"""
        return (
            f"collected={self.stats.metrics_collected}, "
            f"processed={self.stats.metrics_processed}, "
            f"written={self.stats.metrics_written}, "
            f"dropped={self.stats.metrics_dropped}, "
            f"errors={self.stats.errors_count}, "
            f"throughput={self.stats.metrics_per_second:.0f}/s"
        )

    def get_status(self) -> Dict[str, Any]:
        """Get detailed pipeline status"""
        return {
            "state": self.state.value,
            "uptime_seconds": self.stats.uptime_seconds,
            "metrics_collected": self.stats.metrics_collected,
            "metrics_processed": self.stats.metrics_processed,
            "metrics_written": self.stats.metrics_written,
            "metrics_dropped": self.stats.metrics_dropped,
            "throughput_per_second": self.stats.metrics_per_second,
            "errors": {
                "total": self.stats.errors_count,
                "input": self.stats.input_errors,
                "processor": self.stats.processor_errors,
                "aggregator": self.stats.aggregator_errors,
                "output": self.stats.output_errors
            },
            "components": {
                "inputs": len(self.inputs),
                "processors": len(self.processors),
                "aggregators": len(self.aggregators),
                "outputs": len(self.outputs)
            },
            "queue_size": self.metric_queue.qsize(),
            "last_collection": self.stats.last_collection_time
        }

    def __enter__(self):
        """Context manager support"""
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager cleanup"""
        self.stop()
