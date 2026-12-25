"""
Core Interfaces and Protocols for TelegrafPy

This module defines the fundamental interfaces following SOLID principles,
specifically the Interface Segregation Principle (ISP).

Each interface has a single, well-defined responsibility.
"""

from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional, Protocol, runtime_checkable
from base import Metric


# === Core Plugin Interfaces ===

@runtime_checkable
class Gatherable(Protocol):
    """Interface for plugins that can gather metrics"""

    def gather(self) -> List[Metric]:
        """Gather metrics from the source"""
        ...


@runtime_checkable
class Writable(Protocol):
    """Interface for plugins that can write metrics"""

    def write(self, metrics: List[Metric]) -> None:
        """Write metrics to the destination"""
        ...


@runtime_checkable
class Processable(Protocol):
    """Interface for plugins that can process metrics"""

    def process(self, metrics: List[Metric]) -> List[Metric]:
        """Process and transform metrics"""
        ...


@runtime_checkable
class Aggregatable(Protocol):
    """Interface for plugins that can aggregate metrics"""

    def aggregate(self, metrics: List[Metric]) -> List[Metric]:
        """Aggregate metrics based on some criteria"""
        ...


# === Optional Feature Interfaces (ISP) ===

@runtime_checkable
class Filterable(Protocol):
    """Interface for plugins that support filtering"""

    def should_filter(self, metric: Metric) -> bool:
        """Check if metric should be filtered out"""
        ...


@runtime_checkable
class Taggable(Protocol):
    """Interface for plugins that support tag manipulation"""

    def add_tags(self, tags: Dict[str, str]) -> None:
        """Add tags to metrics"""
        ...

    def remove_tags(self, tag_names: List[str]) -> None:
        """Remove tags from metrics"""
        ...


@runtime_checkable
class Configurable(Protocol):
    """Interface for plugins that can be configured"""

    def configure(self, config: Dict[str, Any]) -> bool:
        """Configure the plugin with given settings"""
        ...

    def get_config(self) -> Dict[str, Any]:
        """Get current configuration"""
        ...


@runtime_checkable
class HealthCheckable(Protocol):
    """Interface for plugins that support health checks"""

    def is_healthy(self) -> bool:
        """Check if plugin is healthy"""
        ...

    def get_health_status(self) -> Dict[str, Any]:
        """Get detailed health status"""
        ...


@runtime_checkable
class Lifecycle(Protocol):
    """Interface for plugins with lifecycle management"""

    def start(self) -> None:
        """Start the plugin"""
        ...

    def stop(self) -> None:
        """Stop the plugin"""
        ...

    def close(self) -> None:
        """Close and cleanup resources"""
        ...


@runtime_checkable
class Pausable(Protocol):
    """Interface for plugins that can be paused/resumed"""

    def pause(self) -> None:
        """Pause plugin operation"""
        ...

    def resume(self) -> None:
        """Resume plugin operation"""
        ...


@runtime_checkable
class Stateful(Protocol):
    """Interface for plugins that maintain state"""

    def get_state(self) -> Dict[str, Any]:
        """Get current plugin state"""
        ...

    def set_state(self, state: Dict[str, Any]) -> None:
        """Set plugin state"""
        ...


@runtime_checkable
class Observable(Protocol):
    """Interface for plugins that emit events"""

    def subscribe(self, callback: Any) -> None:
        """Subscribe to plugin events"""
        ...

    def unsubscribe(self, callback: Any) -> None:
        """Unsubscribe from plugin events"""
        ...


# === Dependency Injection Interfaces ===

class DependencyProvider(ABC):
    """Abstract interface for dependency providers"""

    @abstractmethod
    def get(self, service_type: type) -> Any:
        """Get an instance of the requested service type"""
        pass

    @abstractmethod
    def register(self, service_type: type, instance: Any) -> None:
        """Register a service instance"""
        pass


class ServiceLocator(ABC):
    """Abstract interface for service location (Dependency Inversion)"""

    @abstractmethod
    def resolve(self, service_type: type) -> Any:
        """Resolve a service by type"""
        pass

    @abstractmethod
    def resolve_by_name(self, service_name: str) -> Any:
        """Resolve a service by name"""
        pass


# === Plugin Factory Interfaces (Open/Closed Principle) ===

class PluginFactory(ABC):
    """Abstract factory for creating plugins"""

    @abstractmethod
    def create_input(self, plugin_type: str, config: Dict[str, Any]) -> Gatherable:
        """Create an input plugin"""
        pass

    @abstractmethod
    def create_output(self, plugin_type: str, config: Dict[str, Any]) -> Writable:
        """Create an output plugin"""
        pass

    @abstractmethod
    def create_processor(self, plugin_type: str, config: Dict[str, Any]) -> Processable:
        """Create a processor plugin"""
        pass

    @abstractmethod
    def create_aggregator(self, plugin_type: str, config: Dict[str, Any]) -> Aggregatable:
        """Create an aggregator plugin"""
        pass


class PluginLoader(ABC):
    """Abstract interface for plugin loading"""

    @abstractmethod
    def load_plugin(self, plugin_path: str) -> type:
        """Load a plugin from path"""
        pass

    @abstractmethod
    def discover_plugins(self, search_paths: List[str]) -> List[type]:
        """Discover plugins in given paths"""
        pass


class PluginValidator(ABC):
    """Abstract interface for plugin validation"""

    @abstractmethod
    def validate(self, plugin_class: type) -> tuple[bool, List[str]]:
        """Validate a plugin class"""
        pass

    @abstractmethod
    def validate_instance(self, plugin_instance: Any) -> tuple[bool, List[str]]:
        """Validate a plugin instance"""
        pass


# === Configuration Interfaces ===

class ConfigurationSource(ABC):
    """Abstract interface for configuration sources"""

    @abstractmethod
    def load(self) -> Dict[str, Any]:
        """Load configuration"""
        pass

    @abstractmethod
    def save(self, config: Dict[str, Any]) -> bool:
        """Save configuration"""
        pass


class ConfigurationValidator(ABC):
    """Abstract interface for configuration validation"""

    @abstractmethod
    def validate(self, config: Dict[str, Any]) -> tuple[bool, List[str]]:
        """Validate configuration"""
        pass


# === Event Bus Interfaces ===

class EventPublisher(ABC):
    """Abstract interface for event publishing"""

    @abstractmethod
    def publish(self, event_type: str, event_data: Any) -> None:
        """Publish an event"""
        pass


class EventSubscriber(ABC):
    """Abstract interface for event subscription"""

    @abstractmethod
    def subscribe(self, event_type: str, handler: Any) -> None:
        """Subscribe to an event type"""
        pass

    @abstractmethod
    def unsubscribe(self, event_type: str, handler: Any) -> None:
        """Unsubscribe from an event type"""
        pass


class EventBus(EventPublisher, EventSubscriber):
    """Combined event bus interface"""
    pass


# === Buffer Interfaces ===

class MetricBuffer(ABC):
    """Abstract interface for metric buffering"""

    @abstractmethod
    def put(self, metric: Metric) -> bool:
        """Put a metric into the buffer"""
        pass

    @abstractmethod
    def get_batch(self, batch_size: int) -> List[Metric]:
        """Get a batch of metrics"""
        pass

    @abstractmethod
    def size(self) -> int:
        """Get current buffer size"""
        pass


# === Secret Management Interfaces ===

class SecretProvider(ABC):
    """Abstract interface for secret providers"""

    @abstractmethod
    def get_secret(self, secret_name: str) -> Optional[str]:
        """Get a secret value"""
        pass

    @abstractmethod
    def set_secret(self, secret_name: str, secret_value: str) -> bool:
        """Set a secret value"""
        pass


# === Exception Hierarchy ===

class TelegrafPyException(Exception):
    """Base exception for all TelegrafPy errors"""
    pass


class PluginException(TelegrafPyException):
    """Base exception for plugin-related errors"""
    pass


class PluginLoadException(PluginException):
    """Exception raised when plugin loading fails"""
    pass


class PluginValidationException(PluginException):
    """Exception raised when plugin validation fails"""
    pass


class PluginExecutionException(PluginException):
    """Exception raised during plugin execution"""
    pass


class ConfigurationException(TelegrafPyException):
    """Base exception for configuration errors"""
    pass


class ConfigurationValidationException(ConfigurationException):
    """Exception raised when configuration validation fails"""
    pass


class ConfigurationLoadException(ConfigurationException):
    """Exception raised when configuration loading fails"""
    pass


class BufferException(TelegrafPyException):
    """Exception raised for buffer-related errors"""
    pass


class SecretException(TelegrafPyException):
    """Exception raised for secret management errors"""
    pass
