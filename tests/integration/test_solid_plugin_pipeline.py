"""
Integration Tests for SOLID-based Plugin Pipeline

Tests the complete pipeline flow using the new SOLID architecture:
- Dependency injection container
- Plugin factory
- Plugin chains (Input → Processor → Aggregator → Output)
- End-to-end metric flow
"""

import pytest
import time
from typing import List, Dict, Any

from base import InputPlugin, OutputPlugin, Processor, AggregatorPlugin, Metric, TimeWindow
from core.di_container import DependencyContainer
from core.plugin_factory import DefaultPluginFactory
from core.buffer import MetricBuffer, BackpressurePolicy


# === Test Plugin Implementations ===

class MockInputPlugin(InputPlugin):
    """Mock input plugin for testing"""

    def __init__(self, metric_count: int = 10, interval: int = 1):
        self.metric_count = metric_count
        self.interval = interval
        self.collection_count = 0

    def gather(self) -> List[Metric]:
        self.collection_count += 1

        metrics = []
        timestamp = int(time.time())

        for i in range(self.metric_count):
            metric = Metric(
                name="test_metric",
                tags={"source": "mock", "index": str(i)},
                fields={"value": i * 10, "count": 1},
                timestamp=timestamp
            )
            metrics.append(metric)

        return metrics


class MockOutputPlugin(OutputPlugin):
    """Mock output plugin that stores metrics"""

    def __init__(self):
        self.metrics_written: List[Metric] = []
        self.write_count = 0

    def write(self, metrics: List[Metric]) -> None:
        self.write_count += 1
        self.metrics_written.extend(metrics)


class MultiplyProcessor(Processor):
    """Multiplies metric field values"""

    def __init__(self, multiplier: float = 2.0, field_name: str = "value"):
        self.multiplier = multiplier
        self.field_name = field_name

    def process(self, metrics: List[Metric]) -> List[Metric]:
        processed = []

        for metric in metrics:
            new_fields = metric.fields.copy()

            if self.field_name in new_fields:
                new_fields[self.field_name] = new_fields[self.field_name] * self.multiplier

            processed_metric = Metric(
                name=metric.name,
                tags=metric.tags,
                fields=new_fields,
                timestamp=metric.timestamp
            )
            processed.append(processed_metric)

        return processed


class FilterProcessor(Processor):
    """Filters metrics based on field value"""

    def __init__(self, field_name: str, min_value: float):
        self.field_name = field_name
        self.min_value = min_value

    def process(self, metrics: List[Metric]) -> List[Metric]:
        filtered = []

        for metric in metrics:
            if self.field_name in metric.fields:
                if metric.fields[self.field_name] >= self.min_value:
                    filtered.append(metric)

        return filtered


class SumAggregator(AggregatorPlugin):
    """Sums field values over time window"""

    def __init__(self, period: int = 60, field_name: str = "value"):
        super().__init__(period=period)
        self.field_name = field_name

    def aggregate(self, metrics: List[Metric], window: TimeWindow) -> List[Metric]:
        if not metrics:
            return []

        # Sum all values
        total = sum(m.fields.get(self.field_name, 0) for m in metrics)

        # Create aggregated metric
        agg_metric = Metric(
            name="test_metric_sum",
            tags={"aggregation": "sum"},
            fields={self.field_name: total, "count": len(metrics)},
            timestamp=window.end_time
        )

        return [agg_metric]


# === Fixtures ===

@pytest.fixture
def container():
    """Provide DI container"""
    return DependencyContainer()


@pytest.fixture
def factory(container):
    """Provide plugin factory"""
    return DefaultPluginFactory(container)


@pytest.fixture
def setup_factory(factory):
    """Setup factory with test plugins registered"""
    factory.register_input_type("mock_input", MockInputPlugin)
    factory.register_output_type("mock_output", MockOutputPlugin)
    factory.register_processor_type("multiply", MultiplyProcessor)
    factory.register_processor_type("filter", FilterProcessor)
    factory.register_aggregator_type("sum", SumAggregator)
    return factory


# === Basic Plugin Creation Tests ===

class TestPluginCreation:
    """Test plugin creation through factory"""

    def test_create_input_plugin(self, setup_factory):
        """Test creating input plugin"""
        plugin = setup_factory.create_input("mock_input", {
            "metric_count": 5,
            "interval": 1
        })

        assert isinstance(plugin, MockInputPlugin)
        assert plugin.metric_count == 5

        metrics = plugin.gather()
        assert len(metrics) == 5

    def test_create_output_plugin(self, setup_factory):
        """Test creating output plugin"""
        plugin = setup_factory.create_output("mock_output", {})

        assert isinstance(plugin, MockOutputPlugin)
        assert len(plugin.metrics_written) == 0

    def test_create_processor_plugin(self, setup_factory):
        """Test creating processor plugin"""
        plugin = setup_factory.create_processor("multiply", {
            "multiplier": 3.0,
            "field_name": "value"
        })

        assert isinstance(plugin, MultiplyProcessor)
        assert plugin.multiplier == 3.0

    def test_create_aggregator_plugin(self, setup_factory):
        """Test creating aggregator plugin"""
        plugin = setup_factory.create_aggregator("sum", {
            "period": 30,
            "field_name": "value"
        })

        assert isinstance(plugin, SumAggregator)
        assert plugin.period == 30


# === Simple Pipeline Tests ===

class TestSimplePipeline:
    """Test simple input → output pipeline"""

    def test_input_to_output(self, setup_factory):
        """Test direct input to output flow"""
        # Create plugins
        input_plugin = setup_factory.create_input("mock_input", {"metric_count": 10})
        output_plugin = setup_factory.create_output("mock_output", {})

        # Gather metrics
        metrics = input_plugin.gather()
        assert len(metrics) == 10

        # Write metrics
        output_plugin.write(metrics)
        assert len(output_plugin.metrics_written) == 10
        assert output_plugin.write_count == 1


# === Processor Pipeline Tests ===

class TestProcessorPipeline:
    """Test input → processor → output pipeline"""

    def test_input_processor_output(self, setup_factory):
        """Test pipeline with single processor"""
        # Create plugins
        input_plugin = setup_factory.create_input("mock_input", {"metric_count": 10})
        processor = setup_factory.create_processor("multiply", {"multiplier": 2.0})
        output_plugin = setup_factory.create_output("mock_output", {})

        # Gather metrics
        metrics = input_plugin.gather()
        assert len(metrics) == 10

        # Original value
        original_value = metrics[0].fields["value"]

        # Process metrics
        processed = processor.process(metrics)
        assert len(processed) == 10

        # Check multiplication
        assert processed[0].fields["value"] == original_value * 2.0

        # Write processed metrics
        output_plugin.write(processed)
        assert len(output_plugin.metrics_written) == 10

    def test_multiple_processors(self, setup_factory):
        """Test pipeline with multiple processors"""
        # Create plugins
        input_plugin = setup_factory.create_input("mock_input", {"metric_count": 10})
        multiply_processor = setup_factory.create_processor("multiply", {"multiplier": 3.0})
        filter_processor = setup_factory.create_processor("filter", {
            "field_name": "value",
            "min_value": 100
        })
        output_plugin = setup_factory.create_output("mock_output", {})

        # Flow: Input → Multiply → Filter → Output
        metrics = input_plugin.gather()
        assert len(metrics) == 10  # Initial: 0, 10, 20, ..., 90

        # Apply multiply (0, 30, 60, 90, 120, 150, 180, 210, 240, 270)
        multiplied = multiply_processor.process(metrics)
        assert len(multiplied) == 10

        # Apply filter (>= 100)
        filtered = filter_processor.process(multiplied)
        # Should keep: 120, 150, 180, 210, 240, 270 (6 metrics)
        assert len(filtered) < len(multiplied)

        # Write filtered metrics
        output_plugin.write(filtered)
        assert len(output_plugin.metrics_written) > 0


# === Aggregator Pipeline Tests ===

class TestAggregatorPipeline:
    """Test input → aggregator → output pipeline"""

    def test_aggregation(self, setup_factory):
        """Test aggregation of metrics"""
        # Create plugins
        input_plugin = setup_factory.create_input("mock_input", {"metric_count": 10})
        aggregator = setup_factory.create_aggregator("sum", {"period": 60})
        output_plugin = setup_factory.create_output("mock_output", {})

        # Gather metrics
        metrics = input_plugin.gather()
        assert len(metrics) == 10

        # Create time window
        current_time = int(time.time())
        window = TimeWindow(
            start_time=current_time - 60,
            end_time=current_time,
            window_size=60
        )

        # Aggregate metrics
        aggregated = aggregator.aggregate(metrics, window)
        assert len(aggregated) == 1  # Single aggregated metric

        # Check sum
        expected_sum = sum(m.fields["value"] for m in metrics)
        assert aggregated[0].fields["value"] == expected_sum
        assert aggregated[0].fields["count"] == 10

        # Write aggregated metric
        output_plugin.write(aggregated)
        assert len(output_plugin.metrics_written) == 1


# === Complex Pipeline Tests ===

class TestComplexPipeline:
    """Test complex pipeline with all plugin types"""

    def test_full_pipeline(self, setup_factory):
        """Test complete pipeline: Input → Processor → Aggregator → Output"""
        # Create plugins
        input_plugin = setup_factory.create_input("mock_input", {"metric_count": 20})
        processor = setup_factory.create_processor("multiply", {"multiplier": 2.0})
        aggregator = setup_factory.create_aggregator("sum", {"period": 60})
        output_plugin = setup_factory.create_output("mock_output", {})

        # Step 1: Gather
        raw_metrics = input_plugin.gather()
        assert len(raw_metrics) == 20

        # Step 2: Process
        processed_metrics = processor.process(raw_metrics)
        assert len(processed_metrics) == 20

        # Verify processing
        for i, metric in enumerate(processed_metrics):
            expected_value = i * 10 * 2.0  # Original * multiplier
            assert metric.fields["value"] == expected_value

        # Step 3: Aggregate
        current_time = int(time.time())
        window = TimeWindow(
            start_time=current_time - 60,
            end_time=current_time,
            window_size=60
        )
        aggregated_metrics = aggregator.aggregate(processed_metrics, window)
        assert len(aggregated_metrics) == 1

        # Step 4: Output
        output_plugin.write(aggregated_metrics)
        assert len(output_plugin.metrics_written) == 1

        # Verify final aggregated value
        expected_sum = sum(i * 10 * 2.0 for i in range(20))
        assert output_plugin.metrics_written[0].fields["value"] == expected_sum

    def test_multiple_outputs(self, setup_factory):
        """Test pipeline with multiple output destinations"""
        # Create plugins
        input_plugin = setup_factory.create_input("mock_input", {"metric_count": 10})
        output1 = setup_factory.create_output("mock_output", {})
        output2 = setup_factory.create_output("mock_output", {})
        output3 = setup_factory.create_output("mock_output", {})

        # Gather metrics
        metrics = input_plugin.gather()

        # Write to multiple outputs
        output1.write(metrics)
        output2.write(metrics)
        output3.write(metrics)

        # Verify all received metrics
        assert len(output1.metrics_written) == 10
        assert len(output2.metrics_written) == 10
        assert len(output3.metrics_written) == 10


# === Dependency Injection Tests ===

class TestDependencyInjection:
    """Test dependency injection in plugins"""

    def test_injected_service_in_plugin(self, container, factory):
        """Test plugin with injected dependencies"""

        # Define a service
        class ConfigService:
            def __init__(self):
                self.api_key = "test_key_123"

        # Define plugin with dependency
        class PluginWithDependency(InputPlugin):
            def __init__(self, config_service: ConfigService, interval: int = 10):
                self.config_service = config_service
                self.interval = interval

            def gather(self) -> List[Metric]:
                return [Metric("test", {"key": self.config_service.api_key}, {"value": 1})]

        # Register service in container
        container.register_singleton(ConfigService)

        # Register plugin in factory
        factory.register_input_type("plugin_with_dep", PluginWithDependency)

        # Create plugin - service should be injected
        plugin = factory.create_input("plugin_with_dep", {"interval": 5})

        assert isinstance(plugin, PluginWithDependency)
        assert plugin.interval == 5
        assert isinstance(plugin.config_service, ConfigService)
        assert plugin.config_service.api_key == "test_key_123"

        # Verify metrics include injected data
        metrics = plugin.gather()
        assert metrics[0].tags["key"] == "test_key_123"


# === Performance Tests ===

class TestPipelinePerformance:
    """Test pipeline performance characteristics"""

    def test_large_metric_throughput(self, setup_factory):
        """Test pipeline with large number of metrics"""
        # Create plugins
        input_plugin = setup_factory.create_input("mock_input", {"metric_count": 10000})
        processor = setup_factory.create_processor("multiply", {"multiplier": 1.5})
        output_plugin = setup_factory.create_output("mock_output", {})

        start_time = time.time()

        # Process large batch
        metrics = input_plugin.gather()
        assert len(metrics) == 10000

        processed = processor.process(metrics)
        assert len(processed) == 10000

        output_plugin.write(processed)

        elapsed = time.time() - start_time

        # Should process 10k metrics quickly (< 1 second)
        assert elapsed < 1.0
        assert len(output_plugin.metrics_written) == 10000

    def test_multiple_collections(self, setup_factory):
        """Test multiple collection cycles"""
        input_plugin = setup_factory.create_input("mock_input", {"metric_count": 100})
        output_plugin = setup_factory.create_output("mock_output", {})

        # Simulate multiple collection cycles
        for _ in range(10):
            metrics = input_plugin.gather()
            output_plugin.write(metrics)

        assert input_plugin.collection_count == 10
        assert output_plugin.write_count == 10
        assert len(output_plugin.metrics_written) == 1000  # 100 * 10


# === Error Handling Tests ===

class TestErrorHandling:
    """Test error handling in pipeline"""

    def test_processor_error_isolation(self, setup_factory):
        """Test that processor errors don't crash pipeline"""

        class FailingProcessor(Processor):
            def process(self, metrics: List[Metric]) -> List[Metric]:
                raise RuntimeError("Processor failed")

        # Register failing processor
        setup_factory.register_processor_type("failing", FailingProcessor)

        # Create plugins
        input_plugin = setup_factory.create_input("mock_input", {"metric_count": 10})
        failing_processor = setup_factory.create_processor("failing", {})
        output_plugin = setup_factory.create_output("mock_output", {})

        # Gather metrics
        metrics = input_plugin.gather()

        # Processor should fail
        with pytest.raises(RuntimeError):
            failing_processor.process(metrics)

        # But we can still write original metrics
        output_plugin.write(metrics)
        assert len(output_plugin.metrics_written) == 10


@pytest.mark.integration
class TestEndToEndIntegration:
    """End-to-end integration tests"""

    def test_complete_system_flow(self, setup_factory):
        """Test complete system with realistic scenario"""
        # Scenario: Collect 100 metrics, multiply by 2, filter > 50, sum, output

        # Create pipeline
        input_plugin = setup_factory.create_input("mock_input", {"metric_count": 100})
        multiply_proc = setup_factory.create_processor("multiply", {"multiplier": 2.0})
        filter_proc = setup_factory.create_processor("filter", {
            "field_name": "value",
            "min_value": 50
        })
        aggregator = setup_factory.create_aggregator("sum", {"period": 60})
        output_plugin = setup_factory.create_output("mock_output", {})

        # Execute pipeline
        metrics = input_plugin.gather()
        assert len(metrics) == 100

        processed1 = multiply_proc.process(metrics)
        processed2 = filter_proc.process(processed1)

        window = TimeWindow(
            start_time=int(time.time()) - 60,
            end_time=int(time.time()),
            window_size=60
        )
        aggregated = aggregator.aggregate(processed2, window)

        output_plugin.write(aggregated)

        # Verify results
        assert len(aggregated) == 1
        assert len(output_plugin.metrics_written) == 1
        assert output_plugin.metrics_written[0].name == "test_metric_sum"


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-m", "integration"])
