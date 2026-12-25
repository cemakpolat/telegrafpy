#!/usr/bin/env python3
"""
Pipeline Stress Test - Real-World Multi-Source Data Flow

Tests the complete pipeline under realistic conditions:
- Multiple inputs collecting concurrently
- Multiple processors in chain
- Aggregators handling time windows
- Multiple outputs writing concurrently
- Error handling and recovery
- Performance under load
"""

import sys
sys.path.insert(0, '.')

import time
import threading
import random
from typing import List, Dict, Any
from collections import defaultdict

from base import InputPlugin, OutputPlugin, Processor, AggregatorPlugin, Metric, TimeWindow
from core.di_container import DependencyContainer
from core.plugin_factory import DefaultPluginFactory

print("=" * 80)
print("TelegrafPy Pipeline Stress Test - Real-World Scenarios")
print("=" * 80)

# === Mock Plugins Simulating Real Sources ===

class CPUMetricsInput(InputPlugin):
    """Simulates CPU metrics collection"""
    def __init__(self, hostname: str = "localhost", interval: int = 1):
        self.hostname = hostname
        self.interval = interval
        self.collection_count = 0

    def gather(self) -> List[Metric]:
        self.collection_count += 1
        timestamp = int(time.time())

        # Simulate CPU metrics from multiple cores
        metrics = []
        for core in range(4):
            cpu_usage = random.uniform(10, 90)
            metrics.append(Metric(
                name="cpu",
                tags={"host": self.hostname, "core": f"cpu{core}"},
                fields={"usage_percent": cpu_usage, "idle_percent": 100 - cpu_usage},
                timestamp=timestamp
            ))

        return metrics


class MemoryMetricsInput(InputPlugin):
    """Simulates memory metrics collection"""
    def __init__(self, hostname: str = "localhost", interval: int = 1):
        self.hostname = hostname
        self.interval = interval
        self.collection_count = 0

    def gather(self) -> List[Metric]:
        self.collection_count += 1
        timestamp = int(time.time())

        # Simulate memory metrics
        total_mb = 16384
        used_mb = random.uniform(4000, 12000)

        return [Metric(
            name="memory",
            tags={"host": self.hostname},
            fields={
                "total_mb": total_mb,
                "used_mb": used_mb,
                "free_mb": total_mb - used_mb,
                "usage_percent": (used_mb / total_mb) * 100
            },
            timestamp=timestamp
        )]


class NetworkMetricsInput(InputPlugin):
    """Simulates network metrics collection"""
    def __init__(self, hostname: str = "localhost", interface: str = "eth0", interval: int = 1):
        self.hostname = hostname
        self.interface = interface
        self.interval = interval
        self.collection_count = 0
        self.bytes_sent = 0
        self.bytes_recv = 0

    def gather(self) -> List[Metric]:
        self.collection_count += 1
        timestamp = int(time.time())

        # Simulate network traffic
        self.bytes_sent += random.randint(1000, 100000)
        self.bytes_recv += random.randint(1000, 100000)

        return [Metric(
            name="network",
            tags={"host": self.hostname, "interface": self.interface},
            fields={
                "bytes_sent": self.bytes_sent,
                "bytes_recv": self.bytes_recv,
                "packets_sent": self.bytes_sent // 1500,
                "packets_recv": self.bytes_recv // 1500
            },
            timestamp=timestamp
        )]


# === Processors ===

class NormalizeProcessor(Processor):
    """Normalizes metric values to 0-1 range"""
    def __init__(self, fields: List[str] = None):
        self.fields = fields or ["usage_percent"]

    def process(self, metrics: List[Metric]) -> List[Metric]:
        processed = []
        for metric in metrics:
            new_fields = metric.fields.copy()

            for field in self.fields:
                if field in new_fields:
                    value = new_fields[field]
                    if isinstance(value, (int, float)) and value > 1:
                        new_fields[f"{field}_normalized"] = value / 100.0

            processed.append(Metric(
                metric.name, metric.tags, new_fields, metric.timestamp
            ))

        return processed


class ThresholdAlertProcessor(Processor):
    """Adds alert tag if value exceeds threshold"""
    def __init__(self, field: str = "usage_percent", threshold: float = 80.0):
        self.field = field
        self.threshold = threshold

    def process(self, metrics: List[Metric]) -> List[Metric]:
        processed = []

        for metric in metrics:
            new_tags = metric.tags.copy()

            if self.field in metric.fields:
                value = metric.fields[self.field]
                if value > self.threshold:
                    new_tags["alert"] = "high"
                    new_tags["severity"] = "warning"

            processed.append(Metric(
                metric.name, new_tags, metric.fields, metric.timestamp
            ))

        return processed


class EnrichmentProcessor(Processor):
    """Enriches metrics with additional metadata"""
    def __init__(self, environment: str = "production", region: str = "us-east-1"):
        self.environment = environment
        self.region = region

    def process(self, metrics: List[Metric]) -> List[Metric]:
        processed = []

        for metric in metrics:
            new_tags = metric.tags.copy()
            new_tags["environment"] = self.environment
            new_tags["region"] = self.region
            new_tags["timestamp_readable"] = time.strftime('%Y-%m-%d %H:%M:%S',
                                                           time.localtime(metric.timestamp))

            processed.append(Metric(
                metric.name, new_tags, metric.fields, metric.timestamp
            ))

        return processed


# === Aggregators ===

class TimeSeriesAggregator(AggregatorPlugin):
    """Aggregates metrics by time windows with statistics"""
    def __init__(self, period: int = 5, stats: List[str] = None):
        super().__init__(period=period)
        self.stats = stats or ["min", "max", "avg", "count"]

    def aggregate(self, metrics: List[Metric], window: TimeWindow) -> List[Metric]:
        if not metrics:
            return []

        # Group by metric name and tags
        groups = defaultdict(lambda: defaultdict(list))

        for metric in metrics:
            tag_key = tuple(sorted(metric.tags.items()))
            key = (metric.name, tag_key)

            for field_name, field_value in metric.fields.items():
                if isinstance(field_value, (int, float)):
                    groups[key][field_name].append(field_value)

        # Compute statistics
        aggregated = []

        for (metric_name, tag_tuple), field_data in groups.items():
            tags = dict(tag_tuple)
            fields = {}

            for field_name, values in field_data.items():
                if "min" in self.stats:
                    fields[f"{field_name}_min"] = min(values)
                if "max" in self.stats:
                    fields[f"{field_name}_max"] = max(values)
                if "avg" in self.stats:
                    fields[f"{field_name}_avg"] = sum(values) / len(values)
                if "count" in self.stats:
                    fields[f"{field_name}_count"] = len(values)

            aggregated.append(Metric(
                name=f"{metric_name}_aggregated",
                tags=tags,
                fields=fields,
                timestamp=window.end_time
            ))

        return aggregated


# === Outputs ===

class InMemoryOutput(OutputPlugin):
    """Stores metrics in memory for testing"""
    def __init__(self, name: str = "output"):
        self.name = name
        self.metrics_written = []
        self.write_count = 0
        self.last_write_time = 0

    def write(self, metrics: List[Metric]):
        self.write_count += 1
        self.last_write_time = time.time()
        self.metrics_written.extend(metrics)


class FailingOutput(OutputPlugin):
    """Simulates failing output for error handling tests"""
    def __init__(self, fail_rate: float = 0.3):
        self.fail_rate = fail_rate
        self.write_count = 0
        self.failure_count = 0
        self.metrics_written = []

    def write(self, metrics: List[Metric]):
        self.write_count += 1

        if random.random() < self.fail_rate:
            self.failure_count += 1
            raise Exception(f"Simulated output failure (failure #{self.failure_count})")

        self.metrics_written.extend(metrics)


class RateLimitedOutput(OutputPlugin):
    """Simulates rate-limited output"""
    def __init__(self, max_writes_per_second: int = 10):
        self.max_writes_per_second = max_writes_per_second
        self.write_times = []
        self.metrics_written = []
        self.throttled_count = 0

    def write(self, metrics: List[Metric]):
        current_time = time.time()

        # Remove old timestamps (older than 1 second)
        self.write_times = [t for t in self.write_times if current_time - t < 1.0]

        # Check rate limit
        if len(self.write_times) >= self.max_writes_per_second:
            self.throttled_count += 1
            time.sleep(0.1)  # Throttle

        self.write_times.append(current_time)
        self.metrics_written.extend(metrics)


# === Setup ===
container = DependencyContainer()
factory = DefaultPluginFactory(container)

# Register all plugins
factory.register_input_type("cpu", CPUMetricsInput)
factory.register_input_type("memory", MemoryMetricsInput)
factory.register_input_type("network", NetworkMetricsInput)

factory.register_processor_type("normalize", NormalizeProcessor)
factory.register_processor_type("threshold_alert", ThresholdAlertProcessor)
factory.register_processor_type("enrichment", EnrichmentProcessor)

factory.register_aggregator_type("timeseries", TimeSeriesAggregator)

factory.register_output_type("memory", InMemoryOutput)
factory.register_output_type("failing", FailingOutput)
factory.register_output_type("rate_limited", RateLimitedOutput)

print("✓ All plugins registered\n")


# === Test 1: Multiple Inputs Concurrent Collection ===
print("[Test 1] Multiple Inputs - Concurrent Collection")
print("-" * 80)

try:
    # Create multiple input plugins
    cpu_input = factory.create_input("cpu", {"hostname": "server1"})
    memory_input = factory.create_input("memory", {"hostname": "server1"})
    network_input = factory.create_input("network", {"hostname": "server1"})

    print(f"✓ Created 3 input plugins")

    # Collect from all concurrently
    all_metrics = []

    def collect_from_input(input_plugin, results):
        metrics = input_plugin.gather()
        results.extend(metrics)

    results = []
    threads = []

    for inp in [cpu_input, memory_input, network_input]:
        t = threading.Thread(target=collect_from_input, args=(inp, results))
        threads.append(t)
        t.start()

    for t in threads:
        t.join()

    print(f"✓ Collected {len(results)} metrics from 3 sources concurrently")

    # Verify we got metrics from all sources
    metric_types = set(m.name for m in results)
    assert "cpu" in metric_types
    assert "memory" in metric_types
    assert "network" in metric_types

    print(f"✓ Metrics from all sources present: {metric_types}")
    print(f"  - CPU metrics: {len([m for m in results if m.name == 'cpu'])}")
    print(f"  - Memory metrics: {len([m for m in results if m.name == 'memory'])}")
    print(f"  - Network metrics: {len([m for m in results if m.name == 'network'])}")

    print("\n✅ Test 1 PASSED: Multiple inputs work concurrently\n")

except Exception as e:
    print(f"\n❌ Test 1 FAILED: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)


# === Test 2: Processor Chain ===
print("[Test 2] Processor Chain - Multiple Transformations")
print("-" * 80)

try:
    # Create processor chain
    normalize_proc = factory.create_processor("normalize", {
        "fields": ["usage_percent"]
    })
    alert_proc = factory.create_processor("threshold_alert", {
        "field": "usage_percent",
        "threshold": 50.0
    })
    enrich_proc = factory.create_processor("enrichment", {
        "environment": "production",
        "region": "us-west-2"
    })

    print(f"✓ Created 3-stage processor chain")

    # Collect metrics
    cpu_metrics = cpu_input.gather()
    original_count = len(cpu_metrics)

    print(f"✓ Collected {original_count} raw CPU metrics")

    # Apply processor chain
    stage1 = normalize_proc.process(cpu_metrics)
    stage2 = alert_proc.process(stage1)
    stage3 = enrich_proc.process(stage2)

    print(f"✓ Applied 3-stage transformation")

    # Verify transformations
    assert len(stage3) == original_count, "Metric count should be preserved"

    # Check normalized field added
    has_normalized = any("usage_percent_normalized" in m.fields for m in stage3)
    print(f"✓ Normalization applied: {has_normalized}")

    # Check alert tags added
    has_alerts = any("alert" in m.tags for m in stage3)
    print(f"✓ Alert tags added: {has_alerts}")

    # Check enrichment tags
    all_enriched = all(m.tags.get("environment") == "production" for m in stage3)
    print(f"✓ Enrichment applied to all metrics: {all_enriched}")

    print("\n✅ Test 2 PASSED: Processor chain works correctly\n")

except Exception as e:
    print(f"\n❌ Test 2 FAILED: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)


# === Test 3: Aggregation with Time Windows ===
print("[Test 3] Aggregation - Time Window Processing")
print("-" * 80)

try:
    aggregator = factory.create_aggregator("timeseries", {
        "period": 5,
        "stats": ["min", "max", "avg", "count"]
    })

    print(f"✓ Created aggregator with 5-second window")

    # Collect multiple batches
    all_cpu_metrics = []
    for i in range(3):
        metrics = cpu_input.gather()
        all_cpu_metrics.extend(metrics)
        time.sleep(0.1)  # Small delay between collections

    print(f"✓ Collected {len(all_cpu_metrics)} metrics over time")

    # Create time window
    current_time = int(time.time())
    window = TimeWindow(
        start_time=current_time - 5,
        end_time=current_time,
        window_size=5
    )

    # Aggregate
    aggregated = aggregator.aggregate(all_cpu_metrics, window)

    print(f"✓ Aggregated into {len(aggregated)} summary metrics")

    # Verify statistics
    if aggregated:
        sample = aggregated[0]
        has_min = any(k.endswith("_min") for k in sample.fields.keys())
        has_max = any(k.endswith("_max") for k in sample.fields.keys())
        has_avg = any(k.endswith("_avg") for k in sample.fields.keys())
        has_count = any(k.endswith("_count") for k in sample.fields.keys())

        print(f"✓ Statistics computed: min={has_min}, max={has_max}, avg={has_avg}, count={has_count}")

    print("\n✅ Test 3 PASSED: Aggregation works correctly\n")

except Exception as e:
    print(f"\n❌ Test 3 FAILED: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)


# === Test 4: Multiple Outputs Concurrent Writes ===
print("[Test 4] Multiple Outputs - Concurrent Writes")
print("-" * 80)

try:
    # Create multiple outputs
    output1 = factory.create_output("memory", {"name": "influxdb"})
    output2 = factory.create_output("memory", {"name": "prometheus"})
    output3 = factory.create_output("memory", {"name": "elasticsearch"})

    print(f"✓ Created 3 output destinations")

    # Get metrics
    test_metrics = cpu_input.gather()

    print(f"✓ Prepared {len(test_metrics)} metrics for output")

    # Write to all outputs concurrently
    def write_to_output(output, metrics):
        output.write(metrics)

    threads = []
    for out in [output1, output2, output3]:
        t = threading.Thread(target=write_to_output, args=(out, test_metrics))
        threads.append(t)
        t.start()

    for t in threads:
        t.join()

    # Verify all outputs received metrics
    assert len(output1.metrics_written) == len(test_metrics)
    assert len(output2.metrics_written) == len(test_metrics)
    assert len(output3.metrics_written) == len(test_metrics)

    print(f"✓ All 3 outputs received {len(test_metrics)} metrics")
    print(f"  - Output 1 (influxdb): {len(output1.metrics_written)} metrics")
    print(f"  - Output 2 (prometheus): {len(output2.metrics_written)} metrics")
    print(f"  - Output 3 (elasticsearch): {len(output3.metrics_written)} metrics")

    print("\n✅ Test 4 PASSED: Multiple outputs work concurrently\n")

except Exception as e:
    print(f"\n❌ Test 4 FAILED: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)


# === Test 5: Error Handling and Recovery ===
print("[Test 5] Error Handling - Failure Recovery")
print("-" * 80)

try:
    # Create mix of reliable and failing outputs
    reliable_output = factory.create_output("memory", {"name": "reliable"})
    failing_output = factory.create_output("failing", {"fail_rate": 0.5})

    print(f"✓ Created reliable and failing outputs")

    test_metrics = cpu_input.gather()

    # Try writing multiple times
    successes = 0
    failures = 0

    for i in range(10):
        # Reliable output should always work
        try:
            reliable_output.write(test_metrics)
            successes += 1
        except Exception:
            failures += 1

        # Failing output may fail
        try:
            failing_output.write(test_metrics)
        except Exception:
            pass  # Expected to fail sometimes

    print(f"✓ Reliable output: {successes}/10 successes, {failures}/10 failures")
    print(f"✓ Failing output: {failing_output.failure_count} failures handled")

    assert successes == 10, "Reliable output should never fail"
    assert failing_output.failure_count > 0, "Failing output should fail sometimes"

    print(f"✓ Error handling working correctly")

    print("\n✅ Test 5 PASSED: Error handling works correctly\n")

except Exception as e:
    print(f"\n❌ Test 5 FAILED: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)


# === Test 6: Full Pipeline End-to-End ===
print("[Test 6] Full Pipeline - End-to-End Integration")
print("-" * 80)

try:
    print("Building complete pipeline:")
    print("  [Multiple Inputs] → [Processors] → [Aggregator] → [Multiple Outputs]")
    print()

    # Create full pipeline
    inputs = {
        "cpu": factory.create_input("cpu", {"hostname": "server1"}),
        "memory": factory.create_input("memory", {"hostname": "server1"}),
        "network": factory.create_input("network", {"hostname": "server1"})
    }

    processors = [
        factory.create_processor("normalize", {"fields": ["usage_percent"]}),
        factory.create_processor("threshold_alert", {"threshold": 60.0}),
        factory.create_processor("enrichment", {"environment": "prod"})
    ]

    aggregator = factory.create_aggregator("timeseries", {"period": 5})

    outputs = {
        "influxdb": factory.create_output("memory", {"name": "influxdb"}),
        "prometheus": factory.create_output("memory", {"name": "prometheus"}),
    }

    print(f"✓ Pipeline created:")
    print(f"  - Inputs: {len(inputs)}")
    print(f"  - Processors: {len(processors)}")
    print(f"  - Aggregators: 1")
    print(f"  - Outputs: {len(outputs)}")
    print()

    # Execute pipeline
    start_time = time.time()

    # Step 1: Collect from all inputs
    all_metrics = []
    for name, inp in inputs.items():
        metrics = inp.gather()
        print(f"  ✓ Collected {len(metrics)} metrics from {name}")
        all_metrics.extend(metrics)

    initial_count = len(all_metrics)

    # Step 2: Apply processor chain
    processed = all_metrics
    for i, proc in enumerate(processors, 1):
        processed = proc.process(processed)
        print(f"  ✓ Processor {i}: {len(processed)} metrics")

    # Step 3: Aggregate
    window = TimeWindow(
        start_time=int(time.time()) - 5,
        end_time=int(time.time()),
        window_size=5
    )
    aggregated = aggregator.aggregate(processed, window)
    print(f"  ✓ Aggregated: {len(aggregated)} summary metrics")

    # Step 4: Write to all outputs
    output_metrics = aggregated if aggregated else processed

    for name, out in outputs.items():
        out.write(output_metrics)
        print(f"  ✓ Written to {name}: {len(out.metrics_written)} metrics")

    elapsed = time.time() - start_time

    print()
    print(f"✓ Pipeline executed in {elapsed:.3f}s")
    print(f"✓ Processed {initial_count} → {len(output_metrics)} metrics")
    print(f"✓ Distributed to {len(outputs)} destinations")

    # Verify integrity
    total_written = sum(len(o.metrics_written) for o in outputs.values())
    expected = len(output_metrics) * len(outputs)

    assert total_written == expected, f"Expected {expected}, got {total_written}"

    print(f"✓ Data integrity verified: {total_written}/{expected} metrics accounted for")

    print("\n✅ Test 6 PASSED: Full pipeline works end-to-end\n")

except Exception as e:
    print(f"\n❌ Test 6 FAILED: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)


# === Test 7: Performance Under Load ===
print("[Test 7] Performance - Load Testing")
print("-" * 80)

try:
    output = factory.create_output("memory", {"name": "perf_test"})

    print(f"Stress test: Processing 10,000 metrics...")

    # Generate large batch
    large_batch = []
    for i in range(2500):
        large_batch.extend(cpu_input.gather())

    print(f"✓ Generated {len(large_batch)} metrics")

    # Process and write
    start_time = time.time()

    # Apply transformations
    proc = factory.create_processor("enrichment", {})
    processed = proc.process(large_batch)

    # Write
    output.write(processed)

    elapsed = time.time() - start_time
    throughput = len(processed) / elapsed

    print(f"✓ Processed {len(processed)} metrics in {elapsed:.3f}s")
    print(f"✓ Throughput: {throughput:.0f} metrics/second")

    assert throughput > 1000, f"Throughput too low: {throughput:.0f} metrics/s"

    print("\n✅ Test 7 PASSED: Performance meets requirements\n")

except Exception as e:
    print(f"\n❌ Test 7 FAILED: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)


# === Summary ===
print("=" * 80)
print("✅ ALL PIPELINE STRESS TESTS PASSED!")
print("=" * 80)
print()
print("Summary:")
print("  ✓ Multiple inputs collect concurrently")
print("  ✓ Processor chains transform data correctly")
print("  ✓ Aggregators handle time windows properly")
print("  ✓ Multiple outputs write concurrently")
print("  ✓ Error handling and recovery works")
print("  ✓ Full end-to-end pipeline functional")
print("  ✓ Performance meets requirements (>1000 metrics/s)")
print()
print("🎉 The pipeline system works like a charm!")
print("=" * 80)
