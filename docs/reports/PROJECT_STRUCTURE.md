# TelegrafPy Project Structure

## Root Files
- `main.py` - Original main entry point
- `agent.py` - Enhanced main entry point with advanced features
- `quickstart.py` - Quick start script for easy setup
- `base.py` - Base classes for plugins (Metric, InputPlugin, OutputPlugin, etc.)
- `filter.py` - Filter implementation for metrics
- `pyproject.toml` - Python package setup
- `requirements.txt` - Python dependencies
- `run_tests.py` - Test runner
- `validate_config.py` - Configuration validation utility

## Directories

### `/config/` - Configuration Files
- Various TOML configuration files for different deployment scenarios
- `secrets_example.toml` - Example secrets configuration

### `/core/` - Core Framework
- `plugin_manager.py` - Plugin management system
- `output_manager.py` - Output plugin coordination
- `config_manager.py` - Configuration management
- `secret_manager.py` - Secrets management
- `buffer.py` - Metric buffering

### `/plugins/` - All Plugins (Production-Ready)
- `/inputs/` - 16 input plugins (CPU, RAM, Docker, MQTT, Redis, Prometheus, etc.)
- `/outputs/` - 12 output plugins (InfluxDB, Kafka, S3, Slack, Prometheus, etc.)
- `/processors/` - 3 processor plugins (add_tag, python_code, external_executable)
- `/aggregators/` - 3 aggregator plugins (basicstats, histogram, counter)

### `/extensions/` - Advanced Features
- `/cloud/` - Cloud integrations
- `/ml/` - Machine learning processors
- `/streaming/` - Stream processing
- `/web/` - Web interface

### `/tests/` - Test Suite
- `/inputs/` - Input plugin tests
- `/outputs/` - Output plugin tests
- `/processors/` - Processor plugin tests
- Test utilities and performance tests

### `/scripts/` - Utility Scripts
- `/utilities/` - Dependency checking, deployment readiness, etc.
- `external_processor.py` - External processor example

### `/docs/` - Documentation
- Architecture documentation
- Getting started guide
- Feature enhancements
- Project summaries

### `/examples/` - Example Configurations
- `secrets.json` - Example secrets file

## Docker Support
- `Dockerfile` - Container image definition
- `docker-compose.yml` - Multi-container orchestration

## Git
- `.gitignore` - Git ignore rules (includes __pycache__, logs, secrets)
