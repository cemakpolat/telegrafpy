"""
Unit tests for Plugin Factory

Tests plugin creation, validation, and registration following
the Abstract Factory pattern.
"""

import pytest
from typing import List, Dict, Any

from base import InputPlugin, OutputPlugin, Processor, AggregatorPlugin, Metric
from core.plugin_factory import DefaultPluginFactory, PluginValidatorImpl
from core.di_container import DependencyContainer
from core.exceptions import (
    PluginNotFoundException,
    PluginValidationException,
    PluginConfigurationException,
    PluginLoadException
)


# === Test Plugin Implementations ===

class TestInputPlugin(InputPlugin):
    """Test input plugin with parameters"""

    def __init__(self, interval: int = 10, host: str = "localhost"):
        self.interval = interval
        self.host = host

    def gather(self) -> List[Metric]:
        return [Metric("test", {}, {"value": 1})]


class TestOutputPlugin(OutputPlugin):
    """Test output plugin"""

    def __init__(self, endpoint: str):
        self.endpoint = endpoint
        self.metrics_written = []

    def write(self, metrics: List[Metric]):
        self.metrics_written.extend(metrics)


class TestProcessor(Processor):
    """Test processor plugin"""

    def __init__(self, multiplier: float = 1.0):
        self.multiplier = multiplier

    def process(self, metrics: List[Metric]) -> List[Metric]:
        return metrics


class TestAggregator(AggregatorPlugin):
    """Test aggregator plugin"""

    def __init__(self, period: int = 60):
        super().__init__(period=period)

    def aggregate(self, metrics, window):
        return metrics


class InvalidInputPlugin:
    """Invalid plugin - doesn't inherit from InputPlugin"""

    def gather(self):
        return []


class InputPluginWithoutGather(InputPlugin):
    """Invalid - missing gather method"""
    pass


class InputPluginWithDependency(InputPlugin):
    """Plugin with injected dependency"""

    def __init__(self, test_service: 'TestService', interval: int = 10):
        self.test_service = test_service
        self.interval = interval

    def gather(self) -> List[Metric]:
        return []


class TestService:
    """Test service for dependency injection"""

    def __init__(self):
        self.value = "test_service"


# === Fixtures ===

@pytest.fixture
def container():
    """Provide dependency container"""
    return DependencyContainer()


@pytest.fixture
def factory(container):
    """Provide plugin factory with container"""
    return DefaultPluginFactory(container)


@pytest.fixture
def validator():
    """Provide plugin validator"""
    return PluginValidatorImpl()


# === Validator Tests ===

class TestPluginValidator:
    """Test plugin validation"""

    def test_validate_valid_input_plugin(self, validator):
        """Test validation of valid input plugin"""
        is_valid, errors = validator.validate(TestInputPlugin)

        assert is_valid
        assert len(errors) == 0

    def test_validate_invalid_plugin_not_class(self, validator):
        """Test validation fails for non-class"""
        is_valid, errors = validator.validate("not a class")

        assert not is_valid
        assert any("must be a class" in err for err in errors)

    def test_validate_plugin_without_base_class(self, validator):
        """Test validation fails for plugin without base class"""
        is_valid, errors = validator.validate(InvalidInputPlugin)

        assert not is_valid
        assert any("must inherit from" in err for err in errors)

    def test_validate_input_without_gather(self, validator):
        """Test validation fails for input without gather method"""
        is_valid, errors = validator.validate(InputPluginWithoutGather)

        assert not is_valid
        assert any("implement 'gather'" in err for err in errors)

    def test_validate_instance_success(self, validator):
        """Test instance validation success"""
        instance = TestInputPlugin()
        is_valid, errors = validator.validate_instance(instance)

        assert is_valid
        assert len(errors) == 0

    def test_validate_instance_invalid_type(self, validator):
        """Test instance validation fails for wrong type"""
        instance = InvalidInputPlugin()
        is_valid, errors = validator.validate_instance(instance)

        assert not is_valid


# === Registration Tests ===

class TestPluginRegistration:
    """Test plugin registration"""

    def test_register_input_type(self, factory):
        """Test registering input plugin type"""
        factory.register_input_type("test_input", TestInputPlugin)

        assert factory.is_input_registered("test_input")
        assert "test_input" in factory.get_registered_inputs()

    def test_register_output_type(self, factory):
        """Test registering output plugin type"""
        factory.register_output_type("test_output", TestOutputPlugin)

        assert factory.is_output_registered("test_output")
        assert "test_output" in factory.get_registered_outputs()

    def test_register_processor_type(self, factory):
        """Test registering processor plugin type"""
        factory.register_processor_type("test_processor", TestProcessor)

        assert factory.is_processor_registered("test_processor")
        assert "test_processor" in factory.get_registered_processors()

    def test_register_aggregator_type(self, factory):
        """Test registering aggregator plugin type"""
        factory.register_aggregator_type("test_aggregator", TestAggregator)

        assert factory.is_aggregator_registered("test_aggregator")
        assert "test_aggregator" in factory.get_registered_aggregators()

    def test_register_invalid_plugin_raises(self, factory):
        """Test registering invalid plugin raises exception"""
        with pytest.raises(PluginValidationException):
            factory.register_input_type("invalid", InvalidInputPlugin)

    def test_register_input_factory(self, factory):
        """Test registering input plugin factory"""

        def input_factory(config: Dict[str, Any]) -> TestInputPlugin:
            return TestInputPlugin(**config)

        factory.register_input_factory("test_input", input_factory)

        assert factory.is_input_registered("test_input")


# === Plugin Creation Tests ===

class TestPluginCreation:
    """Test plugin creation"""

    def test_create_input_with_config(self, factory):
        """Test creating input plugin with configuration"""
        factory.register_input_type("test_input", TestInputPlugin)

        plugin = factory.create_input("test_input", {"interval": 30, "host": "example.com"})

        assert isinstance(plugin, TestInputPlugin)
        assert plugin.interval == 30
        assert plugin.host == "example.com"

    def test_create_input_with_defaults(self, factory):
        """Test creating input with default values"""
        factory.register_input_type("test_input", TestInputPlugin)

        plugin = factory.create_input("test_input", {})

        assert isinstance(plugin, TestInputPlugin)
        assert plugin.interval == 10  # Default
        assert plugin.host == "localhost"  # Default

    def test_create_output_plugin(self, factory):
        """Test creating output plugin"""
        factory.register_output_type("test_output", TestOutputPlugin)

        plugin = factory.create_output("test_output", {"endpoint": "http://example.com"})

        assert isinstance(plugin, TestOutputPlugin)
        assert plugin.endpoint == "http://example.com"

    def test_create_processor_plugin(self, factory):
        """Test creating processor plugin"""
        factory.register_processor_type("test_processor", TestProcessor)

        plugin = factory.create_processor("test_processor", {"multiplier": 2.5})

        assert isinstance(plugin, TestProcessor)
        assert plugin.multiplier == 2.5

    def test_create_aggregator_plugin(self, factory):
        """Test creating aggregator plugin"""
        factory.register_aggregator_type("test_aggregator", TestAggregator)

        plugin = factory.create_aggregator("test_aggregator", {"period": 120})

        assert isinstance(plugin, TestAggregator)
        assert plugin.period == 120

    def test_create_unregistered_plugin_raises(self, factory):
        """Test creating unregistered plugin raises exception"""
        with pytest.raises(PluginNotFoundException) as exc_info:
            factory.create_input("non_existent", {})

        assert "non_existent" in str(exc_info.value)

    def test_create_plugin_missing_required_param(self, factory):
        """Test creating plugin with missing required parameter"""
        factory.register_output_type("test_output", TestOutputPlugin)

        with pytest.raises(PluginConfigurationException) as exc_info:
            factory.create_output("test_output", {})  # Missing 'endpoint'

        assert "endpoint" in str(exc_info.value)


# === Factory Function Tests ===

class TestFactoryFunctions:
    """Test factory function creation"""

    def test_create_with_factory_function(self, factory):
        """Test creating plugin with factory function"""

        def input_factory(config: Dict[str, Any]) -> TestInputPlugin:
            # Factory can do custom logic
            interval = config.get("interval", 10) * 2  # Double the interval
            return TestInputPlugin(interval=interval)

        factory.register_input_factory("test_input", input_factory)

        plugin = factory.create_input("test_input", {"interval": 15})

        assert isinstance(plugin, TestInputPlugin)
        assert plugin.interval == 30  # Doubled by factory

    def test_factory_takes_precedence_over_type(self, factory):
        """Test that factory takes precedence over registered type"""
        factory.register_input_type("test_input", TestInputPlugin)

        created_via_factory = False

        def input_factory(config: Dict[str, Any]) -> TestInputPlugin:
            nonlocal created_via_factory
            created_via_factory = True
            return TestInputPlugin()

        factory.register_input_factory("test_input", input_factory)

        plugin = factory.create_input("test_input", {})

        assert created_via_factory


# === Dependency Injection Tests ===

class TestDependencyInjection:
    """Test dependency injection in plugin creation"""

    def test_create_plugin_with_injected_dependency(self, container, factory):
        """Test creating plugin with injected dependency"""
        # Register dependency in container
        container.register_singleton(TestService)

        # Register plugin
        factory.register_input_type("test_input", InputPluginWithDependency)

        # Create plugin - service should be injected
        plugin = factory.create_input("test_input", {"interval": 20})

        assert isinstance(plugin, InputPluginWithDependency)
        assert isinstance(plugin.test_service, TestService)
        assert plugin.test_service.value == "test_service"
        assert plugin.interval == 20

    def test_create_plugin_config_overrides_injection(self, container, factory):
        """Test that config values override dependency injection"""
        # Register service in container
        container.register_singleton(TestService)

        # Create custom service
        custom_service = TestService()
        custom_service.value = "custom"

        # Register plugin
        factory.register_input_type("test_input", InputPluginWithDependency)

        # Create with service in config (should override injection)
        plugin = factory.create_input("test_input", {
            "test_service": custom_service,
            "interval": 20
        })

        assert plugin.test_service is custom_service
        assert plugin.test_service.value == "custom"


# === Query Tests ===

class TestPluginQueries:
    """Test plugin query methods"""

    def test_get_registered_inputs(self, factory):
        """Test getting registered inputs"""
        factory.register_input_type("input1", TestInputPlugin)
        factory.register_input_factory("input2", lambda c: TestInputPlugin())

        registered = factory.get_registered_inputs()

        assert "input1" in registered
        assert "input2" in registered

    def test_get_plugin_info(self, factory):
        """Test getting plugin information"""
        factory.register_input_type("test_input", TestInputPlugin)

        info = factory.get_plugin_info("test_input")

        assert info is not None
        assert info["type"] == "input"
        assert info["plugin_type"] == "test_input"
        assert info["class_name"] == "TestInputPlugin"

    def test_get_plugin_info_not_found(self, factory):
        """Test getting info for non-existent plugin"""
        info = factory.get_plugin_info("non_existent")

        assert info is None


# === Multiple Plugin Types Tests ===

class TestMultiplePluginTypes:
    """Test handling multiple plugin types"""

    def test_register_multiple_input_types(self, factory):
        """Test registering multiple input types"""
        factory.register_input_type("input1", TestInputPlugin)
        factory.register_input_type("input2", TestInputPlugin)

        assert len(factory.get_registered_inputs()) == 2

        plugin1 = factory.create_input("input1", {})
        plugin2 = factory.create_input("input2", {})

        assert isinstance(plugin1, TestInputPlugin)
        assert isinstance(plugin2, TestInputPlugin)
        assert plugin1 is not plugin2  # Different instances


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
