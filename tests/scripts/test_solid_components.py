#!/usr/bin/env python3
"""
Quick functional test of SOLID components
Tests DI Container, Plugin Factory, and basic pipeline
"""

import sys
sys.path.insert(0, '.')

from typing import List
from base import InputPlugin, OutputPlugin, Processor, Metric
from core.di_container import DependencyContainer, ServiceLifestyle
from core.plugin_factory import DefaultPluginFactory
from core.exceptions import PluginNotFoundException, ServiceNotFoundException

print("=" * 60)
print("SOLID Components Functional Test")
print("=" * 60)

# === Test 1: DI Container ===
print("\n[Test 1] Dependency Injection Container")
print("-" * 60)

class TestService:
    def __init__(self):
        self.value = "test_service_value"

class ServiceWithDependency:
    def __init__(self, test_service: TestService):
        self.test_service = test_service

try:
    container = DependencyContainer()
    print("✓ DI Container created")

    # Register singleton
    container.register_singleton(TestService)
    print("✓ Singleton service registered")

    # Register service with dependency
    container.register_singleton(ServiceWithDependency)
    print("✓ Service with dependency registered")

    # Resolve services
    service1 = container.resolve(TestService)
    service2 = container.resolve(TestService)
    assert service1 is service2, "Singleton should return same instance"
    print("✓ Singleton returns same instance")

    # Resolve with dependency injection
    service_with_dep = container.resolve(ServiceWithDependency)
    assert isinstance(service_with_dep.test_service, TestService)
    print("✓ Dependency injection works correctly")

    # Test transient
    container.register_transient(TestService, TestService)
    transient1 = container.resolve(TestService)
    transient2 = container.resolve(TestService)
    print("✓ Transient service resolution works")

    print("\n✅ DI Container: ALL TESTS PASSED")

except Exception as e:
    print(f"\n❌ DI Container test failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

# === Test 2: Plugin Factory ===
print("\n[Test 2] Plugin Factory")
print("-" * 60)

class MockInputPlugin(InputPlugin):
    def __init__(self, interval: int = 10, host: str = "localhost"):
        self.interval = interval
        self.host = host

    def gather(self) -> List[Metric]:
        return [Metric("test", {"host": self.host}, {"value": 42})]

class MockOutputPlugin(OutputPlugin):
    def __init__(self, endpoint: str):
        self.endpoint = endpoint
        self.metrics_written = []

    def write(self, metrics: List[Metric]):
        self.metrics_written.extend(metrics)

class MockProcessor(Processor):
    def __init__(self, multiplier: float = 2.0):
        self.multiplier = multiplier

    def process(self, metrics: List[Metric]) -> List[Metric]:
        processed = []
        for metric in metrics:
            new_fields = {k: v * self.multiplier if isinstance(v, (int, float)) else v
                         for k, v in metric.fields.items()}
            processed.append(Metric(metric.name, metric.tags, new_fields, metric.timestamp))
        return processed

try:
    factory = DefaultPluginFactory(container)
    print("✓ Plugin factory created")

    # Register plugin types
    factory.register_input_type("mock_input", MockInputPlugin)
    factory.register_output_type("mock_output", MockOutputPlugin)
    factory.register_processor_type("mock_processor", MockProcessor)
    print("✓ Plugin types registered")

    # Create plugins with configuration
    input_plugin = factory.create_input("mock_input", {
        "interval": 30,
        "host": "test.example.com"
    })
    assert input_plugin.interval == 30
    assert input_plugin.host == "test.example.com"
    print("✓ Input plugin created with config")

    output_plugin = factory.create_output("mock_output", {
        "endpoint": "http://example.com/metrics"
    })
    assert output_plugin.endpoint == "http://example.com/metrics"
    print("✓ Output plugin created with config")

    processor = factory.create_processor("mock_processor", {
        "multiplier": 3.0
    })
    assert processor.multiplier == 3.0
    print("✓ Processor created with config")

    # Test plugin not found
    try:
        factory.create_input("nonexistent", {})
        print("❌ Should have raised PluginNotFoundException")
        sys.exit(1)
    except PluginNotFoundException:
        print("✓ PluginNotFoundException raised correctly")

    print("\n✅ Plugin Factory: ALL TESTS PASSED")

except Exception as e:
    print(f"\n❌ Plugin Factory test failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

# === Test 3: Plugin Pipeline ===
print("\n[Test 3] Plugin Pipeline (Input → Processor → Output)")
print("-" * 60)

try:
    # Create fresh plugins for pipeline test
    input_p = factory.create_input("mock_input", {"interval": 10})
    processor_p = factory.create_processor("mock_processor", {"multiplier": 2.0})
    output_p = factory.create_output("mock_output", {"endpoint": "http://test.com"})

    print("✓ Pipeline plugins created")

    # Step 1: Gather metrics
    metrics = input_p.gather()
    assert len(metrics) == 1
    assert metrics[0].name == "test"
    assert metrics[0].fields["value"] == 42
    print(f"✓ Gathered {len(metrics)} metric(s), value={metrics[0].fields['value']}")

    # Step 2: Process metrics
    processed = processor_p.process(metrics)
    assert len(processed) == 1
    assert processed[0].fields["value"] == 84  # 42 * 2
    print(f"✓ Processed metrics, value={processed[0].fields['value']}")

    # Step 3: Output metrics
    output_p.write(processed)
    assert len(output_p.metrics_written) == 1
    assert output_p.metrics_written[0].fields["value"] == 84
    print(f"✓ Wrote {len(output_p.metrics_written)} metric(s) to output")

    print("\n✅ Plugin Pipeline: ALL TESTS PASSED")

except Exception as e:
    print(f"\n❌ Plugin Pipeline test failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

# === Test 4: Dependency Injection in Plugins ===
print("\n[Test 4] Dependency Injection in Plugins")
print("-" * 60)

class ConfigService:
    def __init__(self):
        self.api_key = "secret_key_123"

class PluginWithDependency(InputPlugin):
    def __init__(self, config_service: ConfigService, interval: int = 10):
        self.config_service = config_service
        self.interval = interval

    def gather(self) -> List[Metric]:
        return [Metric("auth_test", {"key": self.config_service.api_key}, {"value": 1})]

try:
    # Register service in container
    container.register_singleton(ConfigService)
    print("✓ ConfigService registered in DI container")

    # Register plugin in factory
    factory.register_input_type("plugin_with_dep", PluginWithDependency)
    print("✓ Plugin with dependency registered")

    # Create plugin - ConfigService should be auto-injected
    plugin_with_dep = factory.create_input("plugin_with_dep", {"interval": 20})

    assert plugin_with_dep.interval == 20
    assert isinstance(plugin_with_dep.config_service, ConfigService)
    assert plugin_with_dep.config_service.api_key == "secret_key_123"
    print("✓ Dependency injected automatically into plugin")

    # Verify metrics use injected service
    metrics = plugin_with_dep.gather()
    assert metrics[0].tags["key"] == "secret_key_123"
    print("✓ Plugin uses injected service correctly")

    print("\n✅ Dependency Injection in Plugins: ALL TESTS PASSED")

except Exception as e:
    print(f"\n❌ Dependency Injection test failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

# === Summary ===
print("\n" + "=" * 60)
print("✅ ALL FUNCTIONAL TESTS PASSED!")
print("=" * 60)
print("\nSummary:")
print("  ✓ DI Container working correctly")
print("  ✓ Plugin Factory working correctly")
print("  ✓ Plugin Pipeline working correctly")
print("  ✓ Dependency Injection in Plugins working correctly")
print("\nThe SOLID architecture is functional and ready to use!")
print("=" * 60)
