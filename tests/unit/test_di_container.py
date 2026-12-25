"""
Unit tests for Dependency Injection Container

Tests all aspects of the DI container including:
- Service registration (singleton, transient, instance, named)
- Service resolution
- Circular dependency detection
- Constructor injection
- Factory injection
- Lifecycle management
"""

import pytest
import threading
import time
from typing import Optional

from core.di_container import (
    DependencyContainer,
    ServiceLifestyle,
    ServiceDescriptor,
    get_global_container,
    reset_global_container
)
from core.exceptions import (
    ServiceNotFoundException,
    CircularDependencyException,
    DependencyException
)


# === Test Fixtures and Helper Classes ===

class SimpleService:
    """Simple service with no dependencies"""

    def __init__(self):
        self.value = "simple"
        self.disposed = False

    def dispose(self):
        self.disposed = True


class ServiceWithDependency:
    """Service that depends on SimpleService"""

    def __init__(self, simple: SimpleService):
        self.simple = simple
        self.value = "with_dependency"


class ServiceWithOptionalDependency:
    """Service with optional dependencies"""

    def __init__(self, required: SimpleService, optional: str = "default"):
        self.required = required
        self.optional = optional


class DisposableService:
    """Service that tracks disposal"""

    def __init__(self):
        self.disposed = False

    def close(self):
        self.disposed = True


class ServiceA:
    """Part of circular dependency"""

    def __init__(self, service_b: 'ServiceB'):
        self.service_b = service_b


class ServiceB:
    """Part of circular dependency"""

    def __init__(self, service_a: ServiceA):
        self.service_a = service_a


@pytest.fixture
def container():
    """Provide a fresh container for each test"""
    return DependencyContainer()


@pytest.fixture(autouse=True)
def cleanup_global_container():
    """Reset global container after each test"""
    yield
    reset_global_container()


# === Registration Tests ===

class TestServiceRegistration:
    """Test service registration methods"""

    def test_register_singleton(self, container):
        """Test singleton registration"""
        container.register_singleton(SimpleService)

        assert container.is_registered(SimpleService)

        # Resolve twice, should get same instance
        instance1 = container.resolve(SimpleService)
        instance2 = container.resolve(SimpleService)

        assert instance1 is instance2
        assert isinstance(instance1, SimpleService)

    def test_register_transient(self, container):
        """Test transient registration"""
        container.register_transient(SimpleService)

        assert container.is_registered(SimpleService)

        # Resolve twice, should get different instances
        instance1 = container.resolve(SimpleService)
        instance2 = container.resolve(SimpleService)

        assert instance1 is not instance2
        assert isinstance(instance1, SimpleService)
        assert isinstance(instance2, SimpleService)

    def test_register_instance(self, container):
        """Test instance registration"""
        existing_instance = SimpleService()
        existing_instance.value = "custom"

        container.register_instance(SimpleService, existing_instance)

        resolved = container.resolve(SimpleService)
        assert resolved is existing_instance
        assert resolved.value == "custom"

    def test_register_named_service(self, container):
        """Test named service registration"""
        container.register_named("service1", SimpleService)
        container.register_named("service2", SimpleService)

        service1 = container.resolve_named("service1")
        service2 = container.resolve_named("service2")

        assert isinstance(service1, SimpleService)
        assert isinstance(service2, SimpleService)
        assert service1 is not service2  # Different instances

    def test_register_with_factory(self, container):
        """Test factory-based registration"""

        def factory() -> SimpleService:
            service = SimpleService()
            service.value = "from_factory"
            return service

        container.register_singleton(SimpleService, factory=factory)

        instance = container.resolve(SimpleService)
        assert instance.value == "from_factory"

    def test_register_interface_with_implementation(self, container):
        """Test registering interface with concrete implementation"""

        class IService:
            pass

        class ServiceImpl(IService):
            def __init__(self):
                self.value = "implementation"

        container.register_singleton(IService, ServiceImpl)

        instance = container.resolve(IService)
        assert isinstance(instance, ServiceImpl)
        assert instance.value == "implementation"


# === Resolution Tests ===

class TestServiceResolution:
    """Test service resolution"""

    def test_resolve_simple_service(self, container):
        """Test resolving a service with no dependencies"""
        container.register_singleton(SimpleService)

        instance = container.resolve(SimpleService)
        assert isinstance(instance, SimpleService)
        assert instance.value == "simple"

    def test_resolve_service_with_dependency(self, container):
        """Test resolving a service with constructor dependencies"""
        container.register_singleton(SimpleService)
        container.register_singleton(ServiceWithDependency)

        instance = container.resolve(ServiceWithDependency)
        assert isinstance(instance, ServiceWithDependency)
        assert isinstance(instance.simple, SimpleService)
        assert instance.value == "with_dependency"

    def test_resolve_service_with_optional_dependency(self, container):
        """Test resolving service with optional dependencies"""
        container.register_singleton(SimpleService)
        container.register_singleton(ServiceWithOptionalDependency)

        instance = container.resolve(ServiceWithOptionalDependency)
        assert isinstance(instance.required, SimpleService)
        assert instance.optional == "default"

    def test_resolve_named_service(self, container):
        """Test resolving named services"""
        container.register_named("first", SimpleService)
        container.register_named("second", SimpleService)

        first = container.resolve_named("first")
        second = container.resolve_named("second")

        assert isinstance(first, SimpleService)
        assert isinstance(second, SimpleService)

    def test_try_resolve_success(self, container):
        """Test try_resolve with registered service"""
        container.register_singleton(SimpleService)

        instance = container.try_resolve(SimpleService)
        assert instance is not None
        assert isinstance(instance, SimpleService)

    def test_try_resolve_failure(self, container):
        """Test try_resolve with unregistered service"""
        instance = container.try_resolve(SimpleService)
        assert instance is None

    def test_resolve_unregistered_service_raises(self, container):
        """Test that resolving unregistered service raises exception"""
        with pytest.raises(ServiceNotFoundException) as exc_info:
            container.resolve(SimpleService)

        assert "SimpleService" in str(exc_info.value)


# === Circular Dependency Tests ===

class TestCircularDependencies:
    """Test circular dependency detection"""

    def test_detect_circular_dependency(self, container):
        """Test detection of circular dependencies"""
        container.register_singleton(ServiceA)
        container.register_singleton(ServiceB)

        with pytest.raises(CircularDependencyException) as exc_info:
            container.resolve(ServiceA)

        assert "ServiceA" in str(exc_info.value)
        assert "ServiceB" in str(exc_info.value)


# === Lifestyle Tests ===

class TestServiceLifestyle:
    """Test different service lifestyles"""

    def test_singleton_returns_same_instance(self, container):
        """Test singleton lifestyle returns same instance"""
        container.register_singleton(SimpleService)

        instance1 = container.resolve(SimpleService)
        instance2 = container.resolve(SimpleService)

        assert instance1 is instance2

    def test_transient_returns_different_instances(self, container):
        """Test transient lifestyle returns different instances"""
        container.register_transient(SimpleService)

        instance1 = container.resolve(SimpleService)
        instance2 = container.resolve(SimpleService)

        assert instance1 is not instance2

    def test_singleton_with_transient_dependency(self, container):
        """Test singleton with transient dependency"""
        container.register_transient(SimpleService)
        container.register_singleton(ServiceWithDependency)

        # Resolve singleton twice
        singleton1 = container.resolve(ServiceWithDependency)
        singleton2 = container.resolve(ServiceWithDependency)

        # Singleton should be same
        assert singleton1 is singleton2

        # But each has its own transient dependency instance
        assert isinstance(singleton1.simple, SimpleService)


# === Factory Tests ===

class TestFactoryInjection:
    """Test factory-based service creation"""

    def test_factory_with_no_parameters(self, container):
        """Test factory with no parameters"""

        def factory() -> SimpleService:
            return SimpleService()

        container.register_singleton(SimpleService, factory=factory)

        instance = container.resolve(SimpleService)
        assert isinstance(instance, SimpleService)

    def test_factory_with_dependency_injection(self, container):
        """Test factory with injected dependencies"""
        container.register_singleton(SimpleService)

        def factory(simple: SimpleService) -> ServiceWithDependency:
            return ServiceWithDependency(simple)

        container.register_singleton(ServiceWithDependency, factory=factory)

        instance = container.resolve(ServiceWithDependency)
        assert isinstance(instance, ServiceWithDependency)
        assert isinstance(instance.simple, SimpleService)


# === Thread Safety Tests ===

class TestThreadSafety:
    """Test thread safety of container"""

    def test_concurrent_resolution(self, container):
        """Test concurrent service resolution"""
        container.register_singleton(SimpleService)

        results = []
        def resolve_service():
            instance = container.resolve(SimpleService)
            results.append(instance)

        threads = [threading.Thread(target=resolve_service) for _ in range(10)]

        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # All should resolve to same singleton
        assert len(results) == 10
        assert all(r is results[0] for r in results)

    def test_concurrent_registration(self, container):
        """Test concurrent service registration"""

        def register_services():
            for i in range(10):
                container.register_named(f"service_{i}_{threading.current_thread().name}",
                                        SimpleService)

        threads = [threading.Thread(target=register_services) for _ in range(5)]

        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # Should have registered 50 named services (5 threads * 10 services)
        registrations = container.get_registrations()
        named_services = [k for k in registrations.keys() if k.startswith("named:")]
        assert len(named_services) == 50


# === Lifecycle Tests ===

class TestLifecycleManagement:
    """Test service lifecycle management"""

    def test_dispose_calls_dispose_method(self, container):
        """Test that dispose() calls service's dispose method"""
        service = SimpleService()
        container.register_instance(SimpleService, service)

        assert not service.disposed

        container.dispose()

        assert service.disposed

    def test_dispose_calls_close_method(self, container):
        """Test that dispose() calls service's close method"""
        service = DisposableService()
        container.register_instance(DisposableService, service)

        assert not service.disposed

        container.dispose()

        assert service.disposed

    def test_context_manager(self):
        """Test container as context manager"""
        service = SimpleService()

        with DependencyContainer() as container:
            container.register_instance(SimpleService, service)
            instance = container.resolve(SimpleService)
            assert instance is service

        # After exiting context, service should be disposed
        assert service.disposed


# === Inspection Tests ===

class TestContainerInspection:
    """Test container inspection methods"""

    def test_is_registered(self, container):
        """Test is_registered method"""
        assert not container.is_registered(SimpleService)

        container.register_singleton(SimpleService)

        assert container.is_registered(SimpleService)

    def test_is_named_registered(self, container):
        """Test is_named_registered method"""
        assert not container.is_named_registered("test")

        container.register_named("test", SimpleService)

        assert container.is_named_registered("test")

    def test_get_registrations(self, container):
        """Test get_registrations method"""
        container.register_singleton(SimpleService)
        container.register_transient(ServiceWithDependency)
        container.register_named("named_service", DisposableService)

        registrations = container.get_registrations()

        assert "SimpleService" in registrations
        assert "ServiceWithDependency" in registrations
        assert "named:named_service" in registrations
        assert "(singleton)" in registrations["SimpleService"]
        assert "(transient)" in registrations["ServiceWithDependency"]


# === Global Container Tests ===

class TestGlobalContainer:
    """Test global container functionality"""

    def test_get_global_container(self):
        """Test getting global container"""
        container1 = get_global_container()
        container2 = get_global_container()

        assert container1 is container2

    def test_reset_global_container(self):
        """Test resetting global container"""
        container1 = get_global_container()
        container1.register_singleton(SimpleService)

        reset_global_container()

        container2 = get_global_container()
        assert container2 is not container1
        assert not container2.is_registered(SimpleService)


# === Error Handling Tests ===

class TestErrorHandling:
    """Test error handling scenarios"""

    def test_invalid_service_descriptor(self):
        """Test that invalid service descriptor raises exception"""
        with pytest.raises(DependencyException):
            ServiceDescriptor(SimpleService)  # No implementation, factory, or instance

    def test_resolve_with_invalid_factory(self, container):
        """Test resolution with failing factory"""

        def failing_factory() -> SimpleService:
            raise RuntimeError("Factory failed")

        container.register_singleton(SimpleService, factory=failing_factory)

        with pytest.raises(DependencyException) as exc_info:
            container.resolve(SimpleService)

        assert "Factory failed" in str(exc_info.value)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
