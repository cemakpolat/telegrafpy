"""
Dependency Injection Container
Simple, thread-safe service locator for plugin dependencies
"""

import logging
import threading
from typing import Dict, Callable, Optional, TypeVar, Any


T = TypeVar('T')


# Type-based container with constructor injection, used by core.plugin_factory.

import inspect
from enum import Enum

from .exceptions import (
    DependencyException,
    ServiceNotFoundException,
    CircularDependencyException,
)


class ServiceLifestyle(Enum):
    SINGLETON = "singleton"
    TRANSIENT = "transient"


class ServiceDescriptor:
    """How to build one service: a class, a factory, or a ready instance."""

    def __init__(self, service_type: Any, implementation: Optional[type] = None,
                 factory: Optional[Callable] = None, instance: Any = None,
                 lifestyle: ServiceLifestyle = ServiceLifestyle.SINGLETON):
        if implementation is None and factory is None and instance is None:
            raise DependencyException(
                f"Service '{_type_name(service_type)}' needs an implementation, factory, or instance"
            )
        self.service_type = service_type
        self.implementation = implementation
        self.factory = factory
        self.instance = instance
        self.lifestyle = lifestyle

    def __str__(self):
        target = self.factory or self.implementation or type(self.instance)
        return f"{_type_name(target)} ({self.lifestyle.value})"


def _type_name(t: Any) -> str:
    return getattr(t, "__name__", str(t))


class DependencyContainer:
    """
    Type-keyed DI container with constructor/factory parameter injection,
    singleton/transient lifestyles, named services and disposal.
    """

    def __init__(self):
        self._services: Dict[Any, ServiceDescriptor] = {}
        self._named: Dict[str, ServiceDescriptor] = {}
        self._stack: list = []  # guarded by _lock, which is held for a whole resolve
        self._lock = threading.RLock()

    # --- registration ---

    def _register(self, service_type, implementation, factory, lifestyle):
        if implementation is None and factory is None:
            implementation = service_type
        with self._lock:
            self._services[service_type] = ServiceDescriptor(
                service_type, implementation, factory, lifestyle=lifestyle)

    def register_singleton(self, service_type: type, implementation: Optional[type] = None,
                           factory: Optional[Callable] = None) -> None:
        self._register(service_type, implementation, factory, ServiceLifestyle.SINGLETON)

    def register_transient(self, service_type: type, implementation: Optional[type] = None,
                           factory: Optional[Callable] = None) -> None:
        self._register(service_type, implementation, factory, ServiceLifestyle.TRANSIENT)

    def register_instance(self, service_type: type, instance: Any) -> None:
        with self._lock:
            self._services[service_type] = ServiceDescriptor(service_type, instance=instance)

    def register_named(self, name: str, implementation: Optional[type] = None,
                       factory: Optional[Callable] = None) -> None:
        with self._lock:
            self._named[name] = ServiceDescriptor(name, implementation, factory)

    # --- resolution ---

    def _find(self, service_type: Any) -> Optional[ServiceDescriptor]:
        try:
            descriptor = self._services.get(service_type)
        except TypeError:  # unhashable annotation
            return None
        if descriptor is None and isinstance(service_type, str):
            # String annotations (forward references) match by class name
            for key, candidate in self._services.items():
                if _type_name(key) == service_type:
                    return candidate
        return descriptor

    def is_registered(self, service_type: Any) -> bool:
        with self._lock:
            return self._find(service_type) is not None

    def is_named_registered(self, name: str) -> bool:
        with self._lock:
            return name in self._named

    def resolve(self, service_type: Any) -> Any:
        with self._lock:
            descriptor = self._find(service_type)
            if descriptor is None:
                raise ServiceNotFoundException(_type_name(service_type))
            return self._build(descriptor)

    def resolve_named(self, name: str) -> Any:
        with self._lock:
            if name not in self._named:
                raise ServiceNotFoundException(name)
            return self._build(self._named[name])

    def try_resolve(self, service_type: Any) -> Any:
        """Like resolve(), but returns None when the service is not registered."""
        with self._lock:
            return self.resolve(service_type) if self.is_registered(service_type) else None

    def _build(self, descriptor: ServiceDescriptor) -> Any:
        if descriptor.instance is not None:
            return descriptor.instance

        name = _type_name(descriptor.service_type)
        if descriptor in self._stack:
            chain = [_type_name(d.service_type) for d in self._stack] + [name]
            raise CircularDependencyException(chain)

        self._stack.append(descriptor)
        try:
            target = descriptor.factory or descriptor.implementation
            kwargs = {}
            for param in inspect.signature(target).parameters.values():
                if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
                    continue
                if param.annotation is not param.empty and self._find(param.annotation):
                    kwargs[param.name] = self.resolve(param.annotation)
                elif param.default is param.empty:
                    raise DependencyException(
                        f"Cannot resolve parameter '{param.name}' of service '{name}'")
            instance = target(**kwargs)
        except DependencyException:
            raise
        except Exception as e:
            raise DependencyException(f"Failed to create service '{name}': {e}") from e
        finally:
            self._stack.pop()

        if descriptor.lifestyle is ServiceLifestyle.SINGLETON:
            descriptor.instance = instance
        return instance

    # --- inspection / lifecycle ---

    def get_registrations(self) -> Dict[str, str]:
        with self._lock:
            registrations = {_type_name(k): str(d) for k, d in self._services.items()}
            registrations.update({f"named:{k}": str(d) for k, d in self._named.items()})
            return registrations

    def dispose(self) -> None:
        """Call dispose()/close() on every created instance, then drop all registrations."""
        with self._lock:
            descriptors = list(self._services.values()) + list(self._named.values())
            self._services.clear()
            self._named.clear()
        for descriptor in descriptors:
            cleanup = (getattr(descriptor.instance, "dispose", None)
                       or getattr(descriptor.instance, "close", None))
            if callable(cleanup):
                try:
                    cleanup()
                except Exception as e:
                    logging.error(f"Error disposing {_type_name(descriptor.service_type)}: {e}")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.dispose()
        return False


_global_container: Optional[DependencyContainer] = None
_global_container_lock = threading.Lock()


def get_global_container() -> DependencyContainer:
    global _global_container
    with _global_container_lock:
        if _global_container is None:
            _global_container = DependencyContainer()
        return _global_container


def reset_global_container() -> None:
    global _global_container
    with _global_container_lock:
        if _global_container is not None:
            _global_container.dispose()
        _global_container = None
