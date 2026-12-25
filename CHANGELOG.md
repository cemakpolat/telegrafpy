# Changelog

`python agent.py --version` shows the version that is running.

## 1.0.0 (not released yet)

### Changed
- Metric times have microseconds. Before, databases such as InfluxDB kept only the last of
  several values of a series within one second. In JSON (files, Kafka, MQTT, HTTP and others)
  `timestamp` is now a number with decimals. Graphite and Datadog still get whole seconds.
- `--validate-config` fails for unknown sections and settings, and for intervals that are not
  a number above 0. When running, unknown ones are logged as a warning.
- `[logging]`, `[global] log_level`, `[global] debug` and `--debug` work from the start. The
  environment variables `TELEGRAFPY_LOG_FILE` and `TELEGRAFPY_LOG_LEVEL` win over the file.
- AI agents: an incident ends when its problem is gone; model calls are limited per hour.

### Added
- 20 plugins, OAuth2 for HTTP, a systemd service, undelivered metrics kept on disk, changes to
  the configuration while running, automatic restart of failing plugins, `process_timeout`.

### Removed
- `fast_model` and `semantic_memory_enabled` in `[agentic]`, which had no effect.
- `setup.py`; `pyproject.toml` replaces it.
