"""
Plugin Factory Implementation

Implements Abstract Factory pattern for plugin creation following
the Open/Closed Principle. New plugin types can be added without
modifying existing code.
"""

import inspect
import logging
from typing import Dict, Any, Type, Optional, List, Callable
from pathlib import Path

from base import InputPlugin, OutputPlugin, Processor, AggregatorPlugin, Metric
from .interfaces import (
    PluginFactory,
    Gatherable,
    Writable,
    Processable,
    Aggregatable,
    PluginValidator as IPluginValidator
)
from .exceptions import (
    PluginLoadException,
    PluginValidationException,
    PluginNotFoundException,
    PluginConfigurationException
)
from .di_container import DependencyContainer


_VARIADIC = (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)


def _is_unimplemented(plugin_class: type, method: str) -> bool:
    """True if the method is missing or still the base class's abstract stub."""
    impl = getattr(plugin_class, method, None)
    return impl is None or getattr(impl, '__isabstractmethod__', False)


class PluginValidatorImpl(IPluginValidator):
    """Validates plugin classes and instances"""

    def validate(self, plugin_class: type) -> tuple[bool, List[str]]:
        """
        Validate a plugin class

        Args:
            plugin_class: Plugin class to validate

        Returns:
            (is_valid, error_messages)
        """
        errors = []

        # Check if it's a class
        if not inspect.isclass(plugin_class):
            errors.append("Plugin must be a class")
            return False, errors

        # Check for required methods based on plugin type
        if issubclass(plugin_class, InputPlugin):
            if _is_unimplemented(plugin_class, 'gather'):
                errors.append("InputPlugin must implement 'gather' method")

        elif issubclass(plugin_class, OutputPlugin):
            if _is_unimplemented(plugin_class, 'write'):
                errors.append("OutputPlugin must implement 'write' method")

        elif issubclass(plugin_class, Processor):
            if _is_unimplemented(plugin_class, 'process'):
                errors.append("Processor must implement 'process' method")

        elif issubclass(plugin_class, AggregatorPlugin):
            if _is_unimplemented(plugin_class, 'aggregate'):
                errors.append("AggregatorPlugin must implement 'aggregate' method")
        else:
            errors.append("Plugin must inherit from InputPlugin, OutputPlugin, Processor, or AggregatorPlugin")

        # Check constructor signature
        try:
            sig = inspect.signature(plugin_class.__init__)
            # Ensure all required params have defaults or will be injected
            for param_name, param in sig.parameters.items():
                if param_name == 'self' or param.kind in _VARIADIC:
                    continue
                # Parameters without defaults should be injectable
                if param.default == inspect.Parameter.empty and param.annotation == inspect.Parameter.empty:
                    errors.append(f"Parameter '{param_name}' must have a type annotation or default value")
        except Exception as e:
            errors.append(f"Invalid constructor signature: {e}")

        return len(errors) == 0, errors

    def validate_instance(self, plugin_instance: Any) -> tuple[bool, List[str]]:
        """
        Validate a plugin instance

        Args:
            plugin_instance: Plugin instance to validate

        Returns:
            (is_valid, error_messages)
        """
        errors = []

        # Check type
        if not isinstance(plugin_instance, (InputPlugin, OutputPlugin, Processor, AggregatorPlugin)):
            errors.append("Instance must be of type InputPlugin, OutputPlugin, Processor, or AggregatorPlugin")

        # Check methods are callable
        if isinstance(plugin_instance, InputPlugin):
            if not callable(getattr(plugin_instance, 'gather', None)):
                errors.append("gather method must be callable")

        elif isinstance(plugin_instance, OutputPlugin):
            if not callable(getattr(plugin_instance, 'write', None)):
                errors.append("write method must be callable")

        elif isinstance(plugin_instance, Processor):
            if not callable(getattr(plugin_instance, 'process', None)):
                errors.append("process method must be callable")

        elif isinstance(plugin_instance, AggregatorPlugin):
            if not callable(getattr(plugin_instance, 'aggregate', None)):
                errors.append("aggregate method must be callable")

        return len(errors) == 0, errors


class DefaultPluginFactory(PluginFactory):
    """
    Default implementation of PluginFactory

    Features:
    - Type registry for plugin discovery
    - Dependency injection support
    - Configuration validation
    - Plugin validation
    """

    def __init__(self, container: Optional[DependencyContainer] = None):
        """
        Initialize factory

        Args:
            container: Optional dependency injection container
        """
        self.container = container or DependencyContainer()
        self.validator = PluginValidatorImpl()

        # Plugin registries by type
        self._input_registry: Dict[str, Type[InputPlugin]] = {}
        self._output_registry: Dict[str, Type[OutputPlugin]] = {}
        self._processor_registry: Dict[str, Type[Processor]] = {}
        self._aggregator_registry: Dict[str, Type[AggregatorPlugin]] = {}

        # Factory functions (for complex instantiation)
        self._input_factories: Dict[str, Callable] = {}
        self._output_factories: Dict[str, Callable] = {}
        self._processor_factories: Dict[str, Callable] = {}
        self._aggregator_factories: Dict[str, Callable] = {}

        logging.info("PluginFactory initialized")

    # === Registration Methods ===

    def register_input_type(self, plugin_type: str, plugin_class: Type[InputPlugin]):
        """Register an input plugin type"""
        is_valid, errors = self.validator.validate(plugin_class)
        if not is_valid:
            raise PluginValidationException(plugin_type, errors)

        self._input_registry[plugin_type] = plugin_class
        logging.debug(f"Registered input plugin type: {plugin_type} -> {plugin_class.__name__}")

    def register_output_type(self, plugin_type: str, plugin_class: Type[OutputPlugin]):
        """Register an output plugin type"""
        is_valid, errors = self.validator.validate(plugin_class)
        if not is_valid:
            raise PluginValidationException(plugin_type, errors)

        self._output_registry[plugin_type] = plugin_class
        logging.debug(f"Registered output plugin type: {plugin_type} -> {plugin_class.__name__}")

    def register_processor_type(self, plugin_type: str, plugin_class: Type[Processor]):
        """Register a processor plugin type"""
        is_valid, errors = self.validator.validate(plugin_class)
        if not is_valid:
            raise PluginValidationException(plugin_type, errors)

        self._processor_registry[plugin_type] = plugin_class
        logging.debug(f"Registered processor plugin type: {plugin_type} -> {plugin_class.__name__}")

    def register_aggregator_type(self, plugin_type: str, plugin_class: Type[AggregatorPlugin]):
        """Register an aggregator plugin type"""
        is_valid, errors = self.validator.validate(plugin_class)
        if not is_valid:
            raise PluginValidationException(plugin_type, errors)

        self._aggregator_registry[plugin_type] = plugin_class
        logging.debug(f"Registered aggregator plugin type: {plugin_type} -> {plugin_class.__name__}")

    def register_input_factory(self, plugin_type: str, factory: Callable[[Dict[str, Any]], InputPlugin]):
        """Register a factory function for input plugin"""
        self._input_factories[plugin_type] = factory
        logging.debug(f"Registered input plugin factory: {plugin_type}")

    def register_output_factory(self, plugin_type: str, factory: Callable[[Dict[str, Any]], OutputPlugin]):
        """Register a factory function for output plugin"""
        self._output_factories[plugin_type] = factory
        logging.debug(f"Registered output plugin factory: {plugin_type}")

    def register_processor_factory(self, plugin_type: str, factory: Callable[[Dict[str, Any]], Processor]):
        """Register a factory function for processor plugin"""
        self._processor_factories[plugin_type] = factory
        logging.debug(f"Registered processor plugin factory: {plugin_type}")

    def register_aggregator_factory(self, plugin_type: str, factory: Callable[[Dict[str, Any]], AggregatorPlugin]):
        """Register a factory function for aggregator plugin"""
        self._aggregator_factories[plugin_type] = factory
        logging.debug(f"Registered aggregator plugin factory: {plugin_type}")

    # === Creation Methods (PluginFactory Interface) ===

    def create_input(self, plugin_type: str, config: Dict[str, Any]) -> Gatherable:
        """
        Create an input plugin instance

        Args:
            plugin_type: Type identifier for the plugin
            config: Configuration dictionary

        Returns:
            Input plugin instance

        Raises:
            PluginNotFoundException: If plugin type not registered
            PluginConfigurationException: If configuration is invalid
        """
        # Check factory first
        if plugin_type in self._input_factories:
            factory = self._input_factories[plugin_type]
            try:
                instance = factory(config)
                is_valid, errors = self.validator.validate_instance(instance)
                if not is_valid:
                    raise PluginValidationException(plugin_type, errors)
                return instance
            except Exception as e:
                raise PluginLoadException(plugin_type, "input", str(e))

        # Check registry
        if plugin_type not in self._input_registry:
            raise PluginNotFoundException(plugin_type, "input")

        plugin_class = self._input_registry[plugin_type]
        return self._create_plugin_instance(plugin_class, plugin_type, config)

    def create_output(self, plugin_type: str, config: Dict[str, Any]) -> Writable:
        """Create an output plugin instance"""
        # Check factory first
        if plugin_type in self._output_factories:
            factory = self._output_factories[plugin_type]
            try:
                instance = factory(config)
                is_valid, errors = self.validator.validate_instance(instance)
                if not is_valid:
                    raise PluginValidationException(plugin_type, errors)
                return instance
            except Exception as e:
                raise PluginLoadException(plugin_type, "output", str(e))

        # Check registry
        if plugin_type not in self._output_registry:
            raise PluginNotFoundException(plugin_type, "output")

        plugin_class = self._output_registry[plugin_type]
        return self._create_plugin_instance(plugin_class, plugin_type, config)

    def create_processor(self, plugin_type: str, config: Dict[str, Any]) -> Processable:
        """Create a processor plugin instance"""
        # Check factory first
        if plugin_type in self._processor_factories:
            factory = self._processor_factories[plugin_type]
            try:
                instance = factory(config)
                is_valid, errors = self.validator.validate_instance(instance)
                if not is_valid:
                    raise PluginValidationException(plugin_type, errors)
                return instance
            except Exception as e:
                raise PluginLoadException(plugin_type, "processor", str(e))

        # Check registry
        if plugin_type not in self._processor_registry:
            raise PluginNotFoundException(plugin_type, "processor")

        plugin_class = self._processor_registry[plugin_type]
        return self._create_plugin_instance(plugin_class, plugin_type, config)

    def create_aggregator(self, plugin_type: str, config: Dict[str, Any]) -> Aggregatable:
        """Create an aggregator plugin instance"""
        # Check factory first
        if plugin_type in self._aggregator_factories:
            factory = self._aggregator_factories[plugin_type]
            try:
                instance = factory(config)
                is_valid, errors = self.validator.validate_instance(instance)
                if not is_valid:
                    raise PluginValidationException(plugin_type, errors)
                return instance
            except Exception as e:
                raise PluginLoadException(plugin_type, "aggregator", str(e))

        # Check registry
        if plugin_type not in self._aggregator_registry:
            raise PluginNotFoundException(plugin_type, "aggregator")

        plugin_class = self._aggregator_registry[plugin_type]
        return self._create_plugin_instance(plugin_class, plugin_type, config)

    def _create_plugin_instance(self, plugin_class: Type, plugin_type: str, config: Dict[str, Any]) -> Any:
        """
        Create plugin instance with dependency injection and configuration

        Args:
            plugin_class: Plugin class
            plugin_type: Plugin type identifier
            config: Configuration

        Returns:
            Plugin instance

        Raises:
            PluginConfigurationException: If configuration is invalid
            PluginLoadException: If instantiation fails
        """
        try:
            # Get constructor signature
            sig = inspect.signature(plugin_class.__init__)

            # Build constructor arguments
            kwargs = {}
            missing_required = []

            for param_name, param in sig.parameters.items():
                if param_name == 'self' or param.kind in _VARIADIC:
                    continue

                # Try config first
                if param_name in config:
                    kwargs[param_name] = config[param_name]
                    continue

                # Try dependency injection
                if param.annotation != inspect.Parameter.empty:
                    try:
                        injected = self.container.try_resolve(param.annotation)
                        if injected is not None:
                            kwargs[param_name] = injected
                            continue
                    except Exception:
                        pass

                # Check if parameter has default
                if param.default != inspect.Parameter.empty:
                    # Will use default, no need to provide
                    continue

                # Required parameter is missing
                missing_required.append(param_name)

            if missing_required:
                raise PluginConfigurationException(
                    plugin_type,
                    [f"Missing required parameter: {p}" for p in missing_required]
                )

            # Create instance
            instance = plugin_class(**kwargs)

            # Validate instance
            is_valid, errors = self.validator.validate_instance(instance)
            if not is_valid:
                raise PluginValidationException(plugin_type, errors)

            logging.debug(f"Created plugin instance: {plugin_type} ({plugin_class.__name__})")
            return instance

        except PluginConfigurationException:
            raise
        except PluginValidationException:
            raise
        except Exception as e:
            raise PluginLoadException(plugin_type, plugin_class.__name__, str(e))

    # === Query Methods ===

    def get_registered_inputs(self) -> List[str]:
        """Get list of registered input plugin types"""
        return list(self._input_registry.keys()) + list(self._input_factories.keys())

    def get_registered_outputs(self) -> List[str]:
        """Get list of registered output plugin types"""
        return list(self._output_registry.keys()) + list(self._output_factories.keys())

    def get_registered_processors(self) -> List[str]:
        """Get list of registered processor plugin types"""
        return list(self._processor_registry.keys()) + list(self._processor_factories.keys())

    def get_registered_aggregators(self) -> List[str]:
        """Get list of registered aggregator plugin types"""
        return list(self._aggregator_registry.keys()) + list(self._aggregator_factories.keys())

    def is_input_registered(self, plugin_type: str) -> bool:
        """Check if input plugin type is registered"""
        return plugin_type in self._input_registry or plugin_type in self._input_factories

    def is_output_registered(self, plugin_type: str) -> bool:
        """Check if output plugin type is registered"""
        return plugin_type in self._output_registry or plugin_type in self._output_factories

    def is_processor_registered(self, plugin_type: str) -> bool:
        """Check if processor plugin type is registered"""
        return plugin_type in self._processor_registry or plugin_type in self._processor_factories

    def is_aggregator_registered(self, plugin_type: str) -> bool:
        """Check if aggregator plugin type is registered"""
        return plugin_type in self._aggregator_registry or plugin_type in self._aggregator_factories

    def get_plugin_info(self, plugin_type: str) -> Optional[Dict[str, Any]]:
        """Get information about a plugin type"""
        # Check all registries
        for registry_name, registry in [
            ("input", self._input_registry),
            ("output", self._output_registry),
            ("processor", self._processor_registry),
            ("aggregator", self._aggregator_registry)
        ]:
            if plugin_type in registry:
                plugin_class = registry[plugin_type]
                return {
                    "type": registry_name,
                    "plugin_type": plugin_type,
                    "class_name": plugin_class.__name__,
                    "module": plugin_class.__module__,
                    "doc": plugin_class.__doc__,
                }

        return None
