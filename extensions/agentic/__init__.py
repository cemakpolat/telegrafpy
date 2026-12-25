"""
TelegrafPy Agentic Extension

Adds LLM-driven autonomous operation on top of the existing pipeline:
- Continuous monitoring with anomaly detection
- Multi-step root cause diagnosis
- Safe automated remediation with human approval gates
- Natural language interface for querying system state

Requires: anthropic>=0.25.0
"""

from importlib.util import find_spec

# Looked up, not imported: the agent imports this package even when it is disabled
AGENTIC_AVAILABLE = find_spec("anthropic") is not None

__version__ = "0.1.0"
