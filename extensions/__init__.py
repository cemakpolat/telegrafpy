# TelegrafPy Extensions - Phase 2 Modular Components
# All extensions are optional and self-contained

__version__ = "2.0.0"

# Extension availability check
def check_extension_available(extension_name: str) -> bool:
    """Check if an extension is available (dependencies installed)"""
    try:
        if extension_name == "ml":
            import sklearn
            import numpy
            return True
        elif extension_name == "streaming":
            import asyncio
            return True
        elif extension_name == "web":
            import fastapi
            return True
        elif extension_name == "cloud":
            return True  # Basic cloud support always available
        else:
            return False
    except ImportError:
        return False

# Available extensions
AVAILABLE_EXTENSIONS = {
    name: check_extension_available(name)
    for name in ["ml", "streaming", "web", "cloud"]
}