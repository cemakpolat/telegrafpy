"""Input plugins package.

Imports are resilient: a plugin whose optional dependency is missing (e.g.
psutil, boto3, psycopg2) is skipped — logged at debug — instead of raising and
breaking the whole package. This keeps filesystem-based plugin discovery
working even when some drivers aren't installed, so unrelated plugins still load.
"""

import importlib
import logging

logger = logging.getLogger(__name__)

# (module_name, class_name) exported at package level for convenience imports.
_EXPORTS = [
    ("cpu_input", "CPUInputPlugin"),
    ("mqtt_input", "MQTTInputPlugin"),
    ("ram_input", "RAMInputPlugin"),
    ("network_input", "NetworkInputPlugin"),
    ("http_api_input", "Http_apiInputPlugin"),
    ("websocket_input", "WebSocketInputPlugin"),
    ("disk_input", "DiskInputPlugin"),
    ("gpu_input", "GPUInput"),
    ("logs_input", "LogsInput"),
    ("process_input", "ProcessInput"),
    ("network_input_advanced", "NetworkInput"),
    ("cloudwatch_input", "CloudWatchInput"),
    ("database_input", "DatabaseInput"),
    ("apm_input", "APMInput"),
]

__all__ = []
for _mod, _cls in _EXPORTS:
    try:
        _m = importlib.import_module(f".{_mod}", __name__)
        globals()[_cls] = getattr(_m, _cls)
        __all__.append(_cls)
    except Exception as e:  # missing optional dep, syntax error, etc.
        logger.debug("Skipping input plugin %s.%s: %s", _mod, _cls, e)
