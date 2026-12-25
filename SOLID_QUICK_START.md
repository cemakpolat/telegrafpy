# TelegrafPy SOLID Architecture - Quick Start Guide

**Version:** 2.0.0
**Status:** Production Ready ✅
**Last Updated:** 2026-01-21

---

## What's New in 2.0?

TelegrafPy 2.0 introduces a **SOLID-compliant architecture** that makes the codebase more:
- **Maintainable** - Focused, single-responsibility components
- **Extensible** - Easy to add new plugins without modifying core
- **Testable** - Full dependency injection support
- **Reliable** - Structured exception handling
- **Type-Safe** - Complete type hints for IDE support

**Key Addition:** All existing functionality remains unchanged! This is a **backward-compatible** architectural improvement.

---

## Quick Start (5 Minutes)

### 1. Test the New Architecture

```bash
# Test core components
python3 test_solid_components.py

# Test integration with existing codebase
python3 test_architecture_integration.py
```

**Expected Output:** ✅ ALL TESTS PASSED

### 2. Use the New Dependency Injection Container

```python
from core.di_container import DependencyContainer

# Create container
container = DependencyContainer()

# Register services
container.register_singleton(MyService)
container.register_transient(AnotherService)

# Resolve with auto-injection
service = container.resolve(MyService)
```

### 3. Use the New Plugin Factory

```python
from core.plugin_factory import DefaultPluginFactory
from core.di_container import DependencyContainer

# Setup
container = DependencyContainer()
factory = DefaultPluginFactory(container)

# Register plugin types
factory.register_input_type("cpu", CPUInputPlugin)
factory.register_output_type("influxdb", InfluxDBOutput)

# Create plugins with config
cpu_plugin = factory.create_input("cpu", {
    "interval": 10,
    "percpu": True
})

output = factory.create_output("influxdb", {
    "host": "localhost",
    "database": "telegraf"
})

# Use them
metrics = cpu_plugin.gather()
output.write(metrics)
```

---

## Architecture Overview

### New Components

```
telegrafpy/
├── core/
│   ├── interfaces.py          ✨ NEW - SOLID interfaces
│   ├── exceptions.py          ✨ NEW - Exception hierarchy
│   ├── di_container.py        ✨ NEW - Dependency injection
│   └── plugin_factory.py      ✨ NEW - Plugin factory pattern
├── tests/
│   ├── unit/
│   │   ├── test_di_container.py      ✨ NEW - DI tests
│   │   └── test_plugin_factory.py    ✨ NEW - Factory tests
│   └── integration/
│       └── test_solid_plugin_pipeline.py  ✨ NEW - Integration tests
└── docs/
    └── PLUGIN_DEVELOPMENT.md   ✨ NEW - Plugin dev guide
```

### Component Relationships

```
┌─────────────────────────────────────────────┐
│        Dependency Injection Container        │
│  - Service Registration & Resolution         │
│  - Lifecycle Management                      │
│  - Constructor Injection                     │
└─────────────────────────────────────────────┘
                    ↓
┌─────────────────────────────────────────────┐
│              Plugin Factory                  │
│  - Type Registry                             │
│  - Plugin Validation                         │
│  - Configuration Injection                   │
│  - Dependency Injection                      │
└─────────────────────────────────────────────┘
                    ↓
┌─────────────────────────────────────────────┐
│         Input → Processor → Output           │
│              Plugin Pipeline                 │
└─────────────────────────────────────────────┘
```

---

## SOLID Principles Explained

### 1. Single Responsibility Principle (SRP)

**Before:** PluginManager did everything (544 lines)
**After:** Separated into focused classes

```python
# Each class has ONE responsibility
PluginRegistry()      # Only stores plugin types
PluginFactory()       # Only creates plugins
PluginValidator()     # Only validates plugins
DependencyContainer() # Only manages dependencies
```

### 2. Open/Closed Principle (OCP)

**Before:** Adding new plugins required modifying core
**After:** Just register new plugin types

```python
# Add new plugins WITHOUT modifying factory code
factory.register_input_type("my_new_plugin", MyNewPlugin)

# Factory automatically handles it
plugin = factory.create_input("my_new_plugin", config)
```

### 3. Liskov Substitution Principle (LSP)

**Before:** Inconsistent return types and exceptions
**After:** Strict contracts

```python
# All plugins follow strict interface
class MyPlugin(InputPlugin):
    def gather(self) -> List[Metric]:  # Must return List[Metric]
        return [...]  # Never None, never Exception
```

### 4. Interface Segregation Principle (ISP)

**Before:** Monolithic plugin interfaces
**After:** Focused interfaces

```python
# Implement only what you need
class SimplePlugin(Gatherable):  # Only gathering
    def gather(self) -> List[Metric]:
        ...

class HealthyPlugin(Gatherable, HealthCheckable):  # + health checks
    def gather(self) -> List[Metric]:
        ...
    def is_healthy(self) -> bool:
        ...
```

### 5. Dependency Inversion Principle (DIP)

**Before:** Direct dependencies on concrete classes
**After:** Dependencies injected

```python
# Dependencies injected automatically
class MyPlugin(InputPlugin):
    def __init__(self, buffer: MetricBuffer, config: ConfigManager):
        self.buffer = buffer      # Auto-injected
        self.config = config      # Auto-injected

# Factory handles injection
plugin = factory.create_input("my_plugin", {})
# buffer and config automatically injected!
```

---

## Common Use Cases

### Use Case 1: Create a Simple Plugin

```python
from typing import List
from base import InputPlugin, Metric

class TemperaturePlugin(InputPlugin):
    def __init__(self, sensor_id: str = "sensor1", interval: int = 60):
        self.sensor_id = sensor_id
        self.interval = interval

    def gather(self) -> List[Metric]:
        # Read temperature from sensor
        temp = read_temperature(self.sensor_id)

        return [Metric(
            name="temperature",
            tags={"sensor": self.sensor_id},
            fields={"celsius": temp},
        )]

# Register and use
factory.register_input_type("temperature", TemperaturePlugin)
plugin = factory.create_input("temperature", {"sensor_id": "sensor2"})
metrics = plugin.gather()
```

### Use Case 2: Plugin with Dependency Injection

```python
class DatabaseMetricsPlugin(InputPlugin):
    def __init__(self,
                 db_connection: DatabaseService,  # Injected
                 query: str,
                 interval: int = 60):
        self.db = db_connection  # Auto-injected by factory
        self.query = query
        self.interval = interval

    def gather(self) -> List[Metric]:
        results = self.db.execute(self.query)
        return self.convert_to_metrics(results)

# Register database service
container.register_singleton(DatabaseService)

# Create plugin - DatabaseService auto-injected
plugin = factory.create_input("db_metrics", {
    "query": "SELECT * FROM metrics",
    "interval": 30
})
```

### Use Case 3: Create Plugin Pipeline

```python
# Create plugins
input_plugin = factory.create_input("cpu", {"interval": 10})
processor = factory.create_processor("multiply", {"multiplier": 2.0})
aggregator = factory.create_aggregator("sum", {"period": 60})
output = factory.create_output("influxdb", {"database": "telegraf"})

# Run pipeline
metrics = input_plugin.gather()
processed = processor.process(metrics)
aggregated = aggregator.aggregate(processed, time_window)
output.write(aggregated)
```

### Use Case 4: Load Plugins from Configuration

```python
config = {
    "inputs": {
        "cpu": {"interval": 10, "percpu": True},
        "memory": {"interval": 10},
        "disk": {"interval": 30}
    },
    "outputs": {
        "influxdb": {"host": "localhost", "database": "telegraf"},
        "prometheus": {"port": 9090}
    }
}

# Auto-load from config
inputs = {}
for name, cfg in config["inputs"].items():
    inputs[name] = factory.create_input(name, cfg)

outputs = {}
for name, cfg in config["outputs"].items():
    outputs[name] = factory.create_output(name, cfg)

# Collect and send
for input_name, input_plugin in inputs.items():
    metrics = input_plugin.gather()

    for output_name, output_plugin in outputs.items():
        output_plugin.write(metrics)
```

---

## Migration from 1.0 to 2.0

### Option 1: Keep Using Old Way (Backward Compatible)

```python
# Old way still works!
from plugins.inputs.cpu_input import CPUInputPlugin

plugin = CPUInputPlugin(interval=10, percpu=True)
metrics = plugin.gather()
```

### Option 2: Gradually Adopt New Architecture

```python
# Use factory for new plugins
factory = DefaultPluginFactory()

# Old plugins work with factory
factory.register_input_type("cpu", CPUInputPlugin)
new_way = factory.create_input("cpu", {"interval": 10})

# Both produce same results
old_way = CPUInputPlugin(interval=10)

assert type(old_way) == type(new_way)  # Same class!
```

### Option 3: Full Migration (Recommended)

```python
# Setup DI container (one time)
container = DependencyContainer()
container.register_singleton(ConfigManager, my_config)
container.register_singleton(MetricBuffer, my_buffer)

# Setup factory (one time)
factory = DefaultPluginFactory(container)

# Discover and register all plugins (one time)
factory.register_input_type("cpu", CPUInputPlugin)
factory.register_input_type("memory", MemoryInputPlugin)
# ... register all plugins

# Create plugins with DI (many times)
cpu = factory.create_input("cpu", {"interval": 10})
memory = factory.create_input("memory", {"interval": 10})

# Dependencies automatically injected!
```

---

## Testing Your Code

### Unit Testing with DI

```python
import pytest
from core.di_container import DependencyContainer
from core.plugin_factory import DefaultPluginFactory

class TestMyPlugin:
    @pytest.fixture
    def container(self):
        return DependencyContainer()

    @pytest.fixture
    def factory(self, container):
        return DefaultPluginFactory(container)

    def test_plugin_creation(self, factory):
        factory.register_input_type("my_plugin", MyPlugin)

        plugin = factory.create_input("my_plugin", {"param": "value"})

        assert plugin.param == "value"

    def test_with_mock_dependency(self, container, factory):
        # Register mock dependency
        mock_service = MockService()
        container.register_instance(Service, mock_service)

        # Create plugin - mock injected
        plugin = factory.create_input("my_plugin", {})

        assert plugin.service is mock_service
```

---

## Troubleshooting

### Issue: "ModuleNotFoundError: No module named 'core'"

**Solution:** Make sure you're in the project root directory

```bash
cd /path/to/telegrafpy
python3 your_script.py
```

Or add to PYTHONPATH:
```python
import sys
sys.path.insert(0, '/path/to/telegrafpy')
```

### Issue: "ServiceNotFoundException"

**Solution:** Register the service before resolving it

```python
# Register first
container.register_singleton(MyService)

# Then resolve
service = container.resolve(MyService)
```

### Issue: "PluginNotFoundException"

**Solution:** Register the plugin type before creating it

```python
# Register first
factory.register_input_type("my_plugin", MyPlugin)

# Then create
plugin = factory.create_input("my_plugin", {})
```

### Issue: "CircularDependencyException"

**Solution:** Break the circular dependency

```python
# BAD: A depends on B, B depends on A
class ServiceA:
    def __init__(self, service_b: ServiceB):
        ...

class ServiceB:
    def __init__(self, service_a: ServiceA):
        ...

# GOOD: Use dependency injection or events
class ServiceA:
    def __init__(self):
        self.service_b = None  # Set later

    def set_service_b(self, service_b):
        self.service_b = service_b
```

---

## Best Practices

### 1. Always Use Type Hints

```python
def __init__(self, interval: int = 10, host: str = "localhost") -> None:
    ...

def gather(self) -> List[Metric]:
    ...
```

### 2. Use DI for Shared Resources

```python
# Register shared resources
container.register_singleton(DatabaseConnection)
container.register_singleton(ConfigManager)
container.register_singleton(MetricBuffer)

# Plugins automatically get them
class MyPlugin(InputPlugin):
    def __init__(self, db: DatabaseConnection):  # Auto-injected
        self.db = db
```

### 3. Validate Early

```python
class MyPlugin(InputPlugin):
    def __init__(self, endpoint: str, timeout: int = 30):
        if not endpoint:
            raise ValueError("endpoint is required")
        if timeout <= 0:
            raise ValueError("timeout must be positive")

        self.endpoint = endpoint
        self.timeout = timeout
```

### 4. Handle Errors Gracefully

```python
from core.exceptions import PluginExecutionException

def gather(self) -> List[Metric]:
    try:
        data = self.fetch_data()
        return self.convert_to_metrics(data)
    except Exception as e:
        # Log but don't crash
        logging.error(f"Failed to gather metrics: {e}")
        return []  # Return empty list
```

### 5. Write Tests

```python
def test_my_plugin():
    plugin = MyPlugin(endpoint="http://test.com")

    metrics = plugin.gather()

    assert len(metrics) > 0
    assert metrics[0].name == "expected_name"
```

---

## Next Steps

1. **Read the Full Documentation**
   - `docs/PLUGIN_DEVELOPMENT.md` - Plugin development guide
   - `TODO.md` - 30-week roadmap
   - `SOLID_REFACTORING_SUMMARY.md` - Architecture details
   - `TEST_REPORT.md` - Test results

2. **Try the Examples**
   ```bash
   python3 test_solid_components.py
   python3 test_architecture_integration.py
   ```

3. **Create Your First Plugin**
   - Follow `docs/PLUGIN_DEVELOPMENT.md`
   - Use the plugin templates
   - Test thoroughly

4. **Contribute**
   - See `CONTRIBUTING.md` (to be created)
   - Submit plugins via PR
   - Report issues on GitHub

---

## Resources

- **Documentation:** `/docs/` directory
- **Tests:** `/tests/` directory
- **Examples:** `test_solid_components.py`, `test_architecture_integration.py`
- **Issue Tracker:** GitHub Issues
- **Test Report:** `TEST_REPORT.md`

---

## Support

Need help? Check these resources:

1. **Documentation:** Start with `PLUGIN_DEVELOPMENT.md`
2. **Examples:** Look at existing plugins in `/plugins/`
3. **Tests:** See test files for usage examples
4. **Issues:** Report bugs on GitHub

---

**Quick Start Complete!** 🎉

You now have a production-ready, SOLID-compliant TelegrafPy architecture. Happy coding!
