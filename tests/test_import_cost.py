"""Disabled extensions must not load their heavy dependencies."""

import subprocess
import sys
from pathlib import Path

CODE = """
import sys
from extensions.extension_manager import ExtensionManager
import extensions.agentic.observation.observer
manager = ExtensionManager({"extensions": {}})
manager.load_extensions()
print([m for m in ("sklearn", "fastapi", "uvicorn", "anthropic", "boto3") if m in sys.modules])
"""


def test_disabled_extensions_import_nothing_heavy():
    result = subprocess.run([sys.executable, "-c", CODE], capture_output=True, text=True,
                            cwd=Path(__file__).resolve().parent.parent)
    assert result.stdout.strip() == "[]", result.stdout + result.stderr
