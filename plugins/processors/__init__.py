"""Processor plugins package.

Imports are resilient: a processor whose optional dependency is missing is
skipped — logged at debug — instead of breaking the whole package.
"""

import importlib
import logging

logger = logging.getLogger(__name__)

_EXPORTS = [
    ("regex_processor", "RegexProcessor"),
    ("template_processor", "TemplateProcessor"),
    ("conversion_processor", "ConversionProcessor"),
    ("enrichment_processor", "EnrichmentProcessor"),
]

__all__ = []
for _mod, _cls in _EXPORTS:
    try:
        _m = importlib.import_module(f".{_mod}", __name__)
        globals()[_cls] = getattr(_m, _cls)
        __all__.append(_cls)
    except Exception as e:
        logger.debug("Skipping processor plugin %s.%s: %s", _mod, _cls, e)
