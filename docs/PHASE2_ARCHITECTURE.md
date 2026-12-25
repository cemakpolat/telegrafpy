# TelegrafPy Phase 2 - Modular Architecture Design

## 🏗️ Design Principles

1. **Complete Modularity**: Each Phase 2 component is entirely optional and self-contained
2. **Zero Core Impact**: Phase 1 functionality remains unchanged and independent
3. **Plugin-First**: All new features implemented as plugins, not core modifications
4. **Backward Compatibility**: Existing configurations and plugins continue working unchanged
5. **Optional Dependencies**: New features only require dependencies when explicitly enabled

## 📦 Modular Components

### Component 1: Machine Learning Framework (Optional)
**Location**: `extensions/ml/` (separate from core)
**Dependencies**: `scikit-learn`, `numpy` (only when ML enabled)
**Integration**: Via dedicated ML plugin interface

```python
# Optional ML interface - only loaded when ML plugins present
from extensions.ml.base import MLProcessor  # Optional import
```

### Component 2: Streaming Architecture (Optional)
**Location**: `extensions/streaming/` (separate from core)
**Dependencies**: `kafka-python`, `asyncio-mqtt` (only when streaming enabled)
**Integration**: Via streaming processor plugins

### Component 3: Web API (Optional)
**Location**: `extensions/web/` (separate from core)
**Dependencies**: `fastapi`, `uvicorn` (only when web API enabled)
**Integration**: Via optional web server process

### Component 4: Cloud Integrations (Optional)
**Location**: `extensions/cloud/` (separate from core)
**Dependencies**: Cloud SDKs (only when specific cloud plugins enabled)
**Integration**: Via cloud-specific input/output plugins

## 🔌 Plugin-Based Architecture

```
telegrafpy/
├── core/                    # Phase 1 - Unchanged
│   ├── plugin_manager.py
│   ├── config_manager.py
│   └── secret_manager.py
├── plugins/                 # Phase 1 - Unchanged
│   ├── inputs/
│   ├── outputs/
│   ├── processors/
│   └── aggregators/
├── extensions/              # Phase 2 - New, Optional
│   ├── ml/                  # ML Framework
│   │   ├── __init__.py
│   │   ├── base.py          # ML interfaces
│   │   ├── models/          # Pre-trained models
│   │   └── processors/      # ML processor plugins
│   ├── streaming/           # Streaming Framework
│   │   ├── __init__.py
│   │   ├── base.py          # Streaming interfaces
│   │   └── processors/      # Stream processors
│   ├── web/                 # Web API Framework
│   │   ├── __init__.py
│   │   ├── api.py           # FastAPI application
│   │   └── routes/          # API endpoints
│   └── cloud/               # Cloud Integrations
│       ├── __init__.py
│       ├── aws/             # AWS-specific plugins
│       ├── azure/           # Azure-specific plugins
│       └── gcp/             # GCP-specific plugins
```

## 🔧 Component Discovery System

Each extension will be auto-discovered only if:
1. The extension directory exists
2. Required dependencies are installed
3. Configuration enables the extension

```python
# Modular loading system
class ExtensionManager:
    def discover_extensions(self):
        """Only load extensions that are available and configured"""
        available_extensions = []

        if self._check_ml_available():
            available_extensions.append('ml')
        if self._check_streaming_available():
            available_extensions.append('streaming')
        # etc.

        return available_extensions
```

## 📋 Implementation Strategy

### Phase 2.1: ML Framework (Weeks 1-2)
- Standalone ML framework in `extensions/ml/`
- Single anomaly detection plugin as proof of concept
- Zero impact on existing system

### Phase 2.2: Streaming Foundation (Weeks 3-4)
- Independent streaming architecture in `extensions/streaming/`
- Basic stream processing capabilities
- Optional streaming plugins

### Phase 2.3: Web API (Weeks 5-6)
- Self-contained web API in `extensions/web/`
- Basic monitoring endpoints
- Optional web interface

### Phase 2.4: Cloud Integrations (Weeks 7-8)
- Cloud provider modules in `extensions/cloud/`
- AWS CloudWatch plugin as example
- Separate cloud provider support

## ⚡ Non-Breaking Integration

### Configuration Approach
```toml
# Phase 1 config works unchanged
[global]
log_level = "INFO"

# Phase 2 extensions are optional
[extensions]
ml_enabled = true
streaming_enabled = false
web_enabled = true

[extensions.ml]
# ML-specific config only when enabled
models_path = "/opt/telegrafpy/models"

[extensions.web]
# Web API config only when enabled
host = "0.0.0.0"
port = 8080
```

### Plugin Loading Strategy
```python
# In main_v2.py - minimal changes
def initialize_extensions(self):
    """Initialize Phase 2 extensions only if available and enabled"""
    if not self.config.get('extensions', {}).get('ml_enabled', False):
        return  # Skip ML entirely

    try:
        from extensions.ml import MLExtension  # Optional import
        self.ml_extension = MLExtension(self.config)
    except ImportError:
        logging.info("ML extension not available (missing dependencies)")
    except Exception as e:
        logging.warning(f"ML extension failed to load: {e}")
```

## 🎯 Benefits of This Architecture

1. **Zero Risk**: Phase 1 users unaffected by Phase 2 additions
2. **Selective Adoption**: Users choose only needed extensions
3. **Dependency Isolation**: ML libraries only required if using ML features
4. **Easy Testing**: Each extension can be tested in isolation
5. **Incremental Deployment**: Extensions can be added/removed independently
6. **Clean Separation**: Clear boundaries between core and advanced features

## 🚀 Phase 2 Roadmap

### Immediate (Phase 2.1)
- ML framework foundation
- Single anomaly detection plugin
- Documentation and examples

### Short-term (Phase 2.2-2.3)
- Streaming architecture
- Basic web API
- Cloud provider framework

### Medium-term (Phase 2.4+)
- Additional ML models
- Advanced streaming features
- Enhanced web interface
- More cloud integrations

This architecture ensures Phase 2 builds upon Phase 1's solid foundation while maintaining complete modularity and avoiding complexity bloat.