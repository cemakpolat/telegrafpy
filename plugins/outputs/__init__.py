"""Output plugins package.

Imports are resilient: a plugin whose optional dependency is missing (e.g.
paho-mqtt, psycopg2, boto3, requests) is skipped — logged at debug — instead of
raising and breaking the whole package. This keeps filesystem-based plugin
discovery working even when some drivers aren't installed.
"""

import importlib
import logging

logger = logging.getLogger(__name__)

# (module_name, class_name) exported at package level for convenience imports.
_EXPORTS = [
    ("file_output", "FileOutputPlugin"),
    ("http_output", "HTTPOutputPlugin"),
    ("mqtt_output", "MQTTOutputPlugin"),
    ("console_output", "ConsoleOutputPlugin"),
    ("timescaledb_output", "TimescaleDBOutput"),
    ("victoriametrics_output", "VictoriaMetricsOutput"),
    ("cloud_storage_output", "CloudStorageOutput"),
    ("observability_output", "ObservabilityOutput"),
]

__all__ = []
for _mod, _cls in _EXPORTS:
    try:
        _m = importlib.import_module(f".{_mod}", __name__)
        globals()[_cls] = getattr(_m, _cls)
        __all__.append(_cls)
    except Exception as e:  # missing optional dep, syntax error, etc.
        logger.debug("Skipping output plugin %s.%s: %s", _mod, _cls, e)
