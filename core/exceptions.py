"""
TelegrafPy Exception Hierarchy

Provides a comprehensive exception hierarchy for better error handling and debugging.
Follows the principle of specific exceptions for specific error types.
"""

from typing import Optional, Any, Dict


# === Base Exceptions ===

class TelegrafPyException(Exception):
    """
    Base exception for all TelegrafPy errors

    All custom exceptions in TelegrafPy should inherit from this class.
    """

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def __str__(self):
        if self.details:
            details_str = ", ".join(f"{k}={v}" for k, v in self.details.items())
            return f"{self.message} ({details_str})"
        return self.message


# === Plugin Exceptions ===

class PluginException(TelegrafPyException):
    """Base exception for plugin-related errors"""

    def __init__(self, plugin_name: str, message: str, details: Optional[Dict[str, Any]] = None):
        details = details or {}
        details['plugin_name'] = plugin_name
        super().__init__(message, details)
        self.plugin_name = plugin_name


class PluginLoadException(PluginException):
    """Exception raised when plugin loading fails"""

    def __init__(self, plugin_name: str, plugin_type: str, reason: str,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Failed to load {plugin_type} plugin '{plugin_name}': {reason}"
        details = details or {}
        details['plugin_type'] = plugin_type
        details['reason'] = reason
        super().__init__(plugin_name, message, details)


class PluginValidationException(PluginException):
    """Exception raised when plugin validation fails"""

    def __init__(self, plugin_name: str, validation_errors: list,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Plugin '{plugin_name}' validation failed: {', '.join(validation_errors)}"
        details = details or {}
        details['validation_errors'] = validation_errors
        super().__init__(plugin_name, message, details)


class PluginExecutionException(PluginException):
    """Exception raised during plugin execution"""

    def __init__(self, plugin_name: str, operation: str, reason: str,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Plugin '{plugin_name}' failed during {operation}: {reason}"
        details = details or {}
        details['operation'] = operation
        details['reason'] = reason
        super().__init__(plugin_name, message, details)


class PluginNotFoundException(PluginException):
    """Exception raised when a requested plugin is not found"""

    def __init__(self, plugin_name: str, plugin_type: str,
                 details: Optional[Dict[str, Any]] = None):
        message = f"{plugin_type.capitalize()} plugin '{plugin_name}' not found"
        details = details or {}
        details['plugin_type'] = plugin_type
        super().__init__(plugin_name, message, details)


class PluginConfigurationException(PluginException):
    """Exception raised when plugin configuration is invalid"""

    def __init__(self, plugin_name: str, config_errors: list,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Plugin '{plugin_name}' configuration error: {', '.join(config_errors)}"
        details = details or {}
        details['config_errors'] = config_errors
        super().__init__(plugin_name, message, details)


class PluginLifecycleException(PluginException):
    """Exception raised during plugin lifecycle operations"""

    def __init__(self, plugin_name: str, lifecycle_stage: str, reason: str,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Plugin '{plugin_name}' lifecycle error during {lifecycle_stage}: {reason}"
        details = details or {}
        details['lifecycle_stage'] = lifecycle_stage
        details['reason'] = reason
        super().__init__(plugin_name, message, details)


# === Configuration Exceptions ===

class ConfigurationException(TelegrafPyException):
    """Base exception for configuration errors"""
    pass


class ConfigurationValidationException(ConfigurationException):
    """Exception raised when configuration validation fails"""

    def __init__(self, validation_errors: list, config_path: Optional[str] = None,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Configuration validation failed: {', '.join(validation_errors)}"
        details = details or {}
        details['validation_errors'] = validation_errors
        if config_path:
            details['config_path'] = config_path
            message = f"Configuration at '{config_path}' validation failed: {', '.join(validation_errors)}"
        super().__init__(message, details)


class ConfigurationLoadException(ConfigurationException):
    """Exception raised when configuration loading fails"""

    def __init__(self, config_path: str, reason: str,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Failed to load configuration from '{config_path}': {reason}"
        details = details or {}
        details['config_path'] = config_path
        details['reason'] = reason
        super().__init__(message, details)


class ConfigurationSaveException(ConfigurationException):
    """Exception raised when configuration saving fails"""

    def __init__(self, config_path: str, reason: str,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Failed to save configuration to '{config_path}': {reason}"
        details = details or {}
        details['config_path'] = config_path
        details['reason'] = reason
        super().__init__(message, details)


class ConfigurationSectionMissingException(ConfigurationException):
    """Exception raised when a required configuration section is missing"""

    def __init__(self, section_name: str, details: Optional[Dict[str, Any]] = None):
        message = f"Required configuration section '{section_name}' is missing"
        details = details or {}
        details['section_name'] = section_name
        super().__init__(message, details)


# === Buffer Exceptions ===

class BufferException(TelegrafPyException):
    """Base exception for buffer-related errors"""
    pass


class BufferFullException(BufferException):
    """Exception raised when buffer is full"""

    def __init__(self, buffer_name: str, max_size: int, current_size: int,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Buffer '{buffer_name}' is full (size: {current_size}/{max_size})"
        details = details or {}
        details.update({
            'buffer_name': buffer_name,
            'max_size': max_size,
            'current_size': current_size
        })
        super().__init__(message, details)


class BufferPartitionException(BufferException):
    """Exception raised for buffer partition errors"""

    def __init__(self, partition_id: int, reason: str,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Buffer partition {partition_id} error: {reason}"
        details = details or {}
        details['partition_id'] = partition_id
        details['reason'] = reason
        super().__init__(message, details)


# === Secret Management Exceptions ===

class SecretException(TelegrafPyException):
    """Base exception for secret management errors"""
    pass


class SecretNotFoundException(SecretException):
    """Exception raised when a secret is not found"""

    def __init__(self, secret_name: str, provider: str,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Secret '{secret_name}' not found in provider '{provider}'"
        details = details or {}
        details['secret_name'] = secret_name
        details['provider'] = provider
        super().__init__(message, details)


class SecretProviderException(SecretException):
    """Exception raised when secret provider fails"""

    def __init__(self, provider: str, operation: str, reason: str,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Secret provider '{provider}' failed during {operation}: {reason}"
        details = details or {}
        details['provider'] = provider
        details['operation'] = operation
        details['reason'] = reason
        super().__init__(message, details)


# === Output Exceptions ===

class OutputException(TelegrafPyException):
    """Base exception for output-related errors"""
    pass


class OutputWriteException(OutputException):
    """Exception raised when writing to output fails"""

    def __init__(self, output_name: str, reason: str, metrics_count: int,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Failed to write {metrics_count} metrics to output '{output_name}': {reason}"
        details = details or {}
        details['output_name'] = output_name
        details['metrics_count'] = metrics_count
        details['reason'] = reason
        super().__init__(message, details)


class OutputCircuitBreakerException(OutputException):
    """Exception raised when output circuit breaker is open"""

    def __init__(self, output_name: str, details: Optional[Dict[str, Any]] = None):
        message = f"Output '{output_name}' circuit breaker is OPEN - rejecting writes"
        details = details or {}
        details['output_name'] = output_name
        super().__init__(message, details)


# === Dependency Injection Exceptions ===

class DependencyException(TelegrafPyException):
    """Base exception for dependency injection errors"""
    pass


class ServiceNotFoundException(DependencyException):
    """Exception raised when a requested service is not found"""

    def __init__(self, service_type: str, details: Optional[Dict[str, Any]] = None):
        message = f"Service of type '{service_type}' not found in container"
        details = details or {}
        details['service_type'] = service_type
        super().__init__(message, details)


class CircularDependencyException(DependencyException):
    """Exception raised when circular dependency is detected"""

    def __init__(self, dependency_chain: list, details: Optional[Dict[str, Any]] = None):
        chain_str = " -> ".join(dependency_chain)
        message = f"Circular dependency detected: {chain_str}"
        details = details or {}
        details['dependency_chain'] = dependency_chain
        super().__init__(message, details)


# === Event Bus Exceptions ===

class EventException(TelegrafPyException):
    """Base exception for event bus errors"""
    pass


class EventPublishException(EventException):
    """Exception raised when event publishing fails"""

    def __init__(self, event_type: str, reason: str,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Failed to publish event '{event_type}': {reason}"
        details = details or {}
        details['event_type'] = event_type
        details['reason'] = reason
        super().__init__(message, details)


class EventSubscriptionException(EventException):
    """Exception raised when event subscription fails"""

    def __init__(self, event_type: str, reason: str,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Failed to subscribe to event '{event_type}': {reason}"
        details = details or {}
        details['event_type'] = event_type
        details['reason'] = reason
        super().__init__(message, details)


# === Validation Exceptions ===

class ValidationException(TelegrafPyException):
    """Base exception for validation errors"""

    def __init__(self, errors: list, details: Optional[Dict[str, Any]] = None):
        message = f"Validation failed: {', '.join(errors)}"
        details = details or {}
        details['errors'] = errors
        super().__init__(message, details)


# === Aggregator Exceptions ===

class AggregatorException(TelegrafPyException):
    """Base exception for aggregator errors"""
    pass


class AggregationWindowException(AggregatorException):
    """Exception raised when aggregation window configuration is invalid"""

    def __init__(self, window_config: str, reason: str,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Invalid aggregation window '{window_config}': {reason}"
        details = details or {}
        details['window_config'] = window_config
        details['reason'] = reason
        super().__init__(message, details)


# === Processor Exceptions ===

class ProcessorException(TelegrafPyException):
    """Base exception for processor errors"""
    pass


class MetricTransformException(ProcessorException):
    """Exception raised when metric transformation fails"""

    def __init__(self, processor_name: str, metric_name: str, reason: str,
                 details: Optional[Dict[str, Any]] = None):
        message = f"Processor '{processor_name}' failed to transform metric '{metric_name}': {reason}"
        details = details or {}
        details['processor_name'] = processor_name
        details['metric_name'] = metric_name
        details['reason'] = reason
        super().__init__(message, details)
