#!/usr/bin/env python3
"""
TelegrafPy V2 Performance and Scalability Tests
Tests the high-performance architecture under load
"""

import asyncio
import time
import threading
import random
import logging
import sys
import os
from unittest.mock import Mock, patch
from concurrent.futures import ThreadPoolExecutor, as_completed

# Add project root to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from base import Metric
from core.buffer import MetricBuffer, BackpressurePolicy
from core.output_manager import AsyncOutputManager
from core.plugin_manager import PluginManager

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


class MockInputPlugin:
    """Mock input plugin for performance testing"""

    def __init__(self, metric_rate: int = 100, name: str = "mock"):
        self.metric_rate = metric_rate  # metrics per second
        self.name = name
        self.interval = 1.0 / metric_rate
        self.counter = 0

    def gather(self) -> list:
        """Generate test metrics"""
        self.counter += 1
        return [
            Metric(
                name=f"test_{self.name}",
                tags={
                    "host": f"server_{random.randint(1, 10)}",
                    "datacenter": random.choice(["dc1", "dc2", "dc3"]),
                    "instance": str(self.counter)
                },
                fields={
                    "value": random.uniform(0, 100),
                    "count": random.randint(1, 1000),
                    "rate": random.uniform(0, 10),
                    "latency": random.uniform(0.1, 50.0)
                }
            )
        ]


class MockOutputPlugin:
    """Mock output plugin for performance testing"""

    def __init__(self, name: str = "mock", delay: float = 0.001, fail_rate: float = 0.0):
        self.name = name
        self.delay = delay
        self.fail_rate = fail_rate
        self.metrics_written = 0
        self.write_times = []

    def write(self, metrics: list):
        """Mock write with configurable delay and failure rate"""
        start_time = time.time()

        # Simulate processing delay
        time.sleep(self.delay)

        # Simulate random failures
        if random.random() < self.fail_rate:
            raise Exception(f"Simulated failure in {self.name}")

        self.metrics_written += len(metrics)
        write_time = time.time() - start_time
        self.write_times.append(write_time)

    def is_healthy(self) -> bool:
        """Health check for circuit breaker testing"""
        return random.random() > self.fail_rate


class PerformanceTestSuite:
    """Comprehensive performance testing suite"""

    def __init__(self):
        self.results = {}

    async def test_buffer_throughput(self):
        """Test metric buffer throughput under high load"""
        logger.info("Testing buffer throughput...")

        # High-throughput buffer configuration
        buffer = MetricBuffer(
            max_size=50000,
            batch_size=1000,
            flush_interval=0.1,
            num_partitions=8,
            backpressure_policy=BackpressurePolicy.DROP_OLDEST
        )

        processed_batches = []

        def batch_processor(metrics):
            processed_batches.append(len(metrics))

        buffer.start(batch_processor)

        # Generate high volume of metrics
        start_time = time.time()
        total_metrics = 100000

        # Use multiple threads to simulate concurrent input plugins
        def metric_producer(start_idx, count):
            for i in range(count):
                metric = Metric(
                    name="throughput_test",
                    tags={"thread": str(threading.current_thread().ident), "index": str(start_idx + i)},
                    fields={"value": random.random(), "timestamp": time.time()}
                )
                buffer.put(metric)

        # Start producer threads
        num_threads = 4
        metrics_per_thread = total_metrics // num_threads

        with ThreadPoolExecutor(max_workers=num_threads) as executor:
            futures = []
            for i in range(num_threads):
                start_idx = i * metrics_per_thread
                future = executor.submit(metric_producer, start_idx, metrics_per_thread)
                futures.append(future)

            # Wait for all producers to complete
            for future in as_completed(futures):
                future.result()

        # Wait for buffer to process
        await asyncio.sleep(2.0)

        # Stop buffer and get final stats
        buffer.stop(timeout=10.0)

        duration = time.time() - start_time
        stats = buffer.get_performance_metrics()

        throughput = stats['total_received'] / duration

        self.results['buffer_throughput'] = {
            'duration_seconds': duration,
            'total_metrics': stats['total_received'],
            'processed_metrics': stats['total_processed'],
            'dropped_metrics': stats['total_dropped'],
            'throughput_per_second': throughput,
            'buffer_utilization': stats['buffer_utilization'],
            'drop_rate': stats['drop_rate'],
            'batches_processed': len(processed_batches),
            'avg_batch_size': sum(processed_batches) / len(processed_batches) if processed_batches else 0
        }

        logger.info(f"Buffer throughput: {throughput:.2f} metrics/sec")
        logger.info(f"Drop rate: {stats['drop_rate']:.2%}")

        return throughput > 10000  # Should handle >10k metrics/sec

    async def test_output_manager_scalability(self):
        """Test output manager with multiple outputs under load"""
        logger.info("Testing output manager scalability...")

        # Create multiple mock outputs with different characteristics
        outputs = [
            MockOutputPlugin("fast_output", delay=0.001, fail_rate=0.0),
            MockOutputPlugin("slow_output", delay=0.01, fail_rate=0.0),
            MockOutputPlugin("unreliable_output", delay=0.005, fail_rate=0.1),
            MockOutputPlugin("very_slow_output", delay=0.02, fail_rate=0.0),
        ]

        output_manager = AsyncOutputManager(
            outputs=outputs,
            max_concurrent_outputs=10,
            output_timeout=5.0,
            enable_circuit_breaker=True,
            retry_attempts=2
        )

        # Generate test metrics
        test_metrics = []
        for i in range(1000):
            metric = Metric(
                name="output_test",
                tags={"batch": str(i // 100)},
                fields={"value": i, "timestamp": time.time()}
            )
            test_metrics.append(metric)

        # Send metrics in batches
        start_time = time.time()
        batch_size = 100

        tasks = []
        for i in range(0, len(test_metrics), batch_size):
            batch = test_metrics[i:i + batch_size]
            task = asyncio.create_task(output_manager.write_metrics(batch))
            tasks.append(task)

        # Wait for all batches to complete
        results = await asyncio.gather(*tasks, return_exceptions=True)

        duration = time.time() - start_time

        # Analyze results
        successful_batches = sum(1 for r in results if not isinstance(r, Exception))
        total_metrics_sent = successful_batches * batch_size

        # Get output manager stats
        output_stats = output_manager.get_performance_metrics()

        self.results['output_manager_scalability'] = {
            'duration_seconds': duration,
            'total_batches': len(tasks),
            'successful_batches': successful_batches,
            'total_metrics_sent': total_metrics_sent,
            'throughput_per_second': total_metrics_sent / duration,
            'healthy_outputs': output_stats['healthy_outputs'],
            'error_rate': output_stats['error_rate'],
            'avg_write_time_ms': output_stats['avg_write_time_ms']
        }

        await output_manager.close()

        logger.info(f"Output throughput: {total_metrics_sent / duration:.2f} metrics/sec")

        return successful_batches > len(tasks) * 0.8  # Should have >80% success rate

    async def test_circuit_breaker_functionality(self):
        """Test circuit breaker behavior under failures"""
        logger.info("Testing circuit breaker functionality...")

        # Create output that fails frequently
        failing_output = MockOutputPlugin("failing_output", delay=0.01, fail_rate=0.8)
        healthy_output = MockOutputPlugin("healthy_output", delay=0.01, fail_rate=0.0)

        output_manager = AsyncOutputManager(
            outputs=[failing_output, healthy_output],
            max_concurrent_outputs=5,
            output_timeout=2.0,
            enable_circuit_breaker=True,
            retry_attempts=1
        )

        # Send metrics to trigger circuit breaker
        test_metrics = [
            Metric("circuit_test", {"test": "true"}, {"value": i})
            for i in range(100)
        ]

        results = []
        for i in range(10):  # Send 10 batches
            result = await output_manager.write_metrics(test_metrics[:10])
            results.append(result)
            await asyncio.sleep(0.1)

        # Check circuit breaker state
        output_stats = output_manager.get_output_stats()

        failing_stats = output_stats.get("failing_output")
        healthy_stats = output_stats.get("healthy_output")

        self.results['circuit_breaker'] = {
            'failing_output_state': failing_stats.state.value if failing_stats else "unknown",
            'healthy_output_state': healthy_stats.state.value if healthy_stats else "unknown",
            'failing_output_errors': failing_stats.total_errors if failing_stats else 0,
            'healthy_output_errors': healthy_stats.total_errors if healthy_stats else 0,
        }

        await output_manager.close()

        logger.info(f"Circuit breaker test completed")

        # Circuit breaker should have opened for failing output
        return (failing_stats and failing_stats.state.value in ["failed", "degraded"])

    async def test_memory_usage_under_load(self):
        """Test memory usage under sustained load"""
        logger.info("Testing memory usage under load...")

        import psutil
        import gc

        process = psutil.Process()
        initial_memory = process.memory_info().rss / 1024 / 1024  # MB

        # Create buffer with limited size
        buffer = MetricBuffer(
            max_size=10000,
            batch_size=500,
            flush_interval=0.1,
            num_partitions=4,
            backpressure_policy=BackpressurePolicy.DROP_OLDEST
        )

        processed_count = 0

        def counting_processor(metrics):
            nonlocal processed_count
            processed_count += len(metrics)

        buffer.start(counting_processor)

        # Generate sustained load for 10 seconds
        start_time = time.time()
        metric_count = 0

        while time.time() - start_time < 10.0:
            # Generate batch of metrics
            for i in range(100):
                metric = Metric(
                    name="memory_test",
                    tags={"iteration": str(metric_count)},
                    fields={"value": random.random(), "data": "x" * 100}  # Add some data
                )
                buffer.put(metric)
                metric_count += 1

            await asyncio.sleep(0.01)  # Small delay

        # Wait for processing to complete
        await asyncio.sleep(2.0)
        buffer.stop(timeout=5.0)

        # Force garbage collection
        gc.collect()

        final_memory = process.memory_info().rss / 1024 / 1024  # MB
        memory_increase = final_memory - initial_memory

        self.results['memory_usage'] = {
            'initial_memory_mb': initial_memory,
            'final_memory_mb': final_memory,
            'memory_increase_mb': memory_increase,
            'metrics_generated': metric_count,
            'metrics_processed': processed_count,
            'memory_per_metric_bytes': (memory_increase * 1024 * 1024) / max(1, metric_count)
        }

        logger.info(f"Memory increase: {memory_increase:.2f} MB for {metric_count} metrics")

        # Memory increase should be reasonable (less than 100MB for this test)
        return memory_increase < 100

    async def run_all_tests(self):
        """Run all performance tests"""
        logger.info("Starting comprehensive performance test suite...")

        test_results = {}

        # Run tests
        tests = [
            ("buffer_throughput", self.test_buffer_throughput),
            ("output_manager_scalability", self.test_output_manager_scalability),
            ("circuit_breaker", self.test_circuit_breaker_functionality),
            ("memory_usage", self.test_memory_usage_under_load),
        ]

        for test_name, test_func in tests:
            try:
                logger.info(f"Running {test_name} test...")
                start_time = time.time()

                success = await test_func()

                duration = time.time() - start_time
                test_results[test_name] = {
                    'success': success,
                    'duration': duration,
                    'details': self.results.get(test_name, {})
                }

                status = "PASSED" if success else "FAILED"
                logger.info(f"{test_name}: {status} ({duration:.2f}s)")

            except Exception as e:
                logger.error(f"{test_name} failed with exception: {e}")
                test_results[test_name] = {
                    'success': False,
                    'duration': 0,
                    'error': str(e)
                }

        # Summary
        passed_tests = sum(1 for result in test_results.values() if result['success'])
        total_tests = len(test_results)

        logger.info(f"\nPerformance Test Summary: {passed_tests}/{total_tests} tests passed")

        for test_name, result in test_results.items():
            status = "✅ PASSED" if result['success'] else "❌ FAILED"
            logger.info(f"  {test_name}: {status}")

            if 'details' in result:
                for key, value in result['details'].items():
                    logger.info(f"    {key}: {value}")

        return test_results


async def main():
    """Run performance tests"""
    suite = PerformanceTestSuite()
    results = await suite.run_all_tests()

    # Return appropriate exit code
    all_passed = all(result['success'] for result in results.values())
    return 0 if all_passed else 1


if __name__ == "__main__":
    import sys

    try:
        exit_code = asyncio.run(main())
        sys.exit(exit_code)
    except KeyboardInterrupt:
        logger.info("Performance tests interrupted")
        sys.exit(1)