"""
TelegrafPy Agentic Extension

Adds LLM-driven autonomous operation on top of the existing pipeline:
- Continuous monitoring with anomaly detection
- Multi-step root cause diagnosis
- Safe automated remediation with human approval gates
- Natural language interface for querying system state

Requires: anthropic>=0.25.0
"""

try:
    import anthropic  # noqa: F401
    AGENTIC_AVAILABLE = True
except ImportError:
    AGENTIC_AVAILABLE = False

__version__ = "0.1.0"
