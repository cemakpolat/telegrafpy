# Web API Extension for TelegrafPy
# Optional REST API for management and monitoring

import logging

# Check if web dependencies are available
WEB_AVAILABLE = True
WEB_DEPENDENCIES = []

try:
    import fastapi
    import uvicorn
except ImportError as e:
    WEB_AVAILABLE = False
    WEB_DEPENDENCIES.append(str(e))

if WEB_AVAILABLE:
    try:
        from .server import WebAPIServer
        from .routes import health, metrics, config

        __all__ = [
            'WebAPIServer',
            'WEB_AVAILABLE',
            'health',
            'metrics',
            'config'
        ]
    except ImportError as e:
        logging.warning(f"Some web components failed to import: {e}")
        WEB_AVAILABLE = False
        __all__ = ['WEB_AVAILABLE']
else:
    __all__ = ['WEB_AVAILABLE']

def check_web_dependencies():
    """Check if web dependencies are available"""
    return WEB_AVAILABLE, WEB_DEPENDENCIES