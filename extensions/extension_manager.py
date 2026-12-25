"""
Extension Manager for TelegrafPy Phase 2
Manages optional extensions with zero impact on core functionality
"""

import logging
import importlib
from typing import Dict, List, Any, Optional, Type
from pathlib import Path

from base import Processor


# Extension-wide settings that are defaults for each of its plugins:
# {(extension, section): {setting in [extensions.<extension>]: plugin parameter}}
PLUGIN_DEFAULTS = {
    ('streaming', 'processors'): {
        'default_window_size': 'window_size',
        'default_processing_interval': 'processing_interval',
        'max_active_windows': 'max_active_windows',
    },
    ('ml', 'processors'): {
        'auto_training': 'training_enabled',
        'training_window': 'training_window',
    },
    ('cloud', 'inputs'): {
        'default_collection_interval': 'collection_interval',
        'default_period': 'period',
        'default_delay': 'delay',
        'auto_discover_resources': 'auto_discover_resources',
        'resource_discovery_ttl': 'resource_discovery_ttl',
    },
}


class ExtensionManager:
    """
    Manages TelegrafPy extensions in a modular way

    Features:
    - Optional extension loading
    - Dependency checking
    - Graceful failure handling
    - Extension isolation
    """

    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self.extensions_config = config.get('extensions', {})
        self.available_extensions = {}
        self.loaded_extensions = {}
        self.extension_processors = {}
        # {extension: {"inputs" | "processors": {type_name: class}}} — what the agent
        # may build from [extensions.<extension>.inputs.*] / [.processors.*]
        self.extension_plugins: Dict[str, Dict[str, Dict[str, type]]] = {}
        self.web_server = None

        # Check what extensions are available
        self._discover_extensions()

    def _discover_extensions(self):
        """Discover available extensions"""
        extension_checks = {
            'ml': self._check_ml_available,
            'streaming': self._check_streaming_available,
            'web': self._check_web_available,
            'cloud': self._check_cloud_available,
            'agentic': self._check_agentic_available,
        }

        for ext_name, check_func in extension_checks.items():
            try:
                available, missing_deps = check_func()
                self.available_extensions[ext_name] = {
                    'available': available,
                    'missing_dependencies': missing_deps,
                    'enabled': self.extensions_config.get(f'{ext_name}_enabled', False)
                }

                if available:
                    logging.info(f"Extension '{ext_name}' is available")
                else:
                    logging.debug(f"Extension '{ext_name}' unavailable: {missing_deps}")

            except Exception as e:
                logging.error(f"Error checking extension '{ext_name}': {e}")
                self.available_extensions[ext_name] = {
                    'available': False,
                    'missing_dependencies': [str(e)],
                    'enabled': False
                }

    def _check_ml_available(self) -> tuple[bool, List[str]]:
        """Check if ML extension is available"""
        missing_deps = []

        try:
            import numpy
        except ImportError:
            missing_deps.append("numpy")

        try:
            import sklearn
        except ImportError:
            missing_deps.append("scikit-learn")

        return len(missing_deps) == 0, missing_deps

    def _check_streaming_available(self) -> tuple[bool, List[str]]:
        """Check if streaming extension is available"""
        missing_deps = []

        # Streaming uses built-in asyncio, so always available
        # Future streaming features might need additional deps

        try:
            from .streaming.base import StreamProcessor, StreamWindow
            from .streaming.processors.windowed_aggregation import WindowedAggregationProcessor
        except ImportError as e:
            missing_deps.append(f"streaming components: {e}")

        return len(missing_deps) == 0, missing_deps

    def _check_web_available(self) -> tuple[bool, List[str]]:
        """Check if web extension is available"""
        missing_deps = []

        try:
            import fastapi
        except ImportError:
            missing_deps.append("fastapi")

        try:
            import uvicorn
        except ImportError:
            missing_deps.append("uvicorn")

        return len(missing_deps) == 0, missing_deps

    def _check_cloud_available(self) -> tuple[bool, List[str]]:
        """Check if cloud extension is available"""
        # Cloud extension has modular dependencies per provider
        return True, []  # Basic cloud support always available

    def _check_agentic_available(self) -> tuple[bool, List[str]]:
        """Check if agentic extension is available"""
        missing_deps = []
        try:
            import anthropic  # noqa: F401
        except ImportError:
            missing_deps.append("anthropic")
        return len(missing_deps) == 0, missing_deps

    def load_extensions(self):
        """Load enabled and available extensions"""
        for ext_name, ext_info in self.available_extensions.items():
            if ext_info['available'] and ext_info['enabled']:
                try:
                    self._load_extension(ext_name)
                except Exception as e:
                    logging.error(f"Failed to load extension '{ext_name}': {e}")

    def _load_extension(self, ext_name: str):
        """Load a specific extension"""
        try:
            if ext_name == 'ml':
                self._load_ml_extension()
            elif ext_name == 'streaming':
                self._load_streaming_extension()
            elif ext_name == 'web':
                self._load_web_extension()
            elif ext_name == 'cloud':
                self._load_cloud_extension()
            elif ext_name == 'agentic':
                self._load_agentic_extension()

            logging.info(f"Successfully loaded extension: {ext_name}")

        except Exception as e:
            logging.error(f"Error loading extension '{ext_name}': {e}")
            raise

    def _load_ml_extension(self):
        """Load ML extension"""
        try:
            # Import ML extension
            from extensions.ml import ML_AVAILABLE
            if not ML_AVAILABLE:
                raise ImportError("ML dependencies not available")

            from extensions.ml.processors import AnomalyDetectionProcessor

            # Register ML processors
            self.extension_processors['anomaly_detection'] = AnomalyDetectionProcessor

            self.extension_plugins['ml'] = {
                'processors': {'anomaly_detection': AnomalyDetectionProcessor}}

            self.loaded_extensions['ml'] = {
                'processors': ['anomaly_detection'],
                'status': 'loaded'
            }

        except ImportError as e:
            logging.error(f"ML extension import failed: {e}")
            raise
        except Exception as e:
            logging.error(f"ML extension loading failed: {e}")
            raise

    def _load_streaming_extension(self):
        """Load streaming extension"""
        try:
            # Import streaming extension
            from extensions.streaming import STREAMING_AVAILABLE
            if not STREAMING_AVAILABLE:
                raise ImportError("Streaming dependencies not available")

            from extensions.streaming.processors import WindowedAggregationProcessor, RealTimeAggregator, SlidingWindowAnalyzer

            # Register streaming processors
            self.extension_processors['windowed_aggregation'] = WindowedAggregationProcessor
            self.extension_processors['realtime_aggregator'] = RealTimeAggregator
            self.extension_processors['sliding_window_analyzer'] = SlidingWindowAnalyzer

            self.extension_plugins['streaming'] = {'processors': {
                'windowed_aggregation': WindowedAggregationProcessor,
                'realtime_aggregator': RealTimeAggregator,
                'sliding_window_analyzer': SlidingWindowAnalyzer,
            }}

            self.loaded_extensions['streaming'] = {
                'processors': ['windowed_aggregation', 'realtime_aggregator', 'sliding_window_analyzer'],
                'status': 'loaded'
            }

        except ImportError as e:
            logging.error(f"Streaming extension import failed: {e}")
            raise
        except Exception as e:
            logging.error(f"Streaming extension loading failed: {e}")
            raise

    def _load_web_extension(self):
        """Load web extension"""
        try:
            # Import web extension
            from extensions.web import WEB_AVAILABLE
            if not WEB_AVAILABLE:
                raise ImportError("Web dependencies not available")

            from extensions.web.server import WebAPIServer

            # Store web server class for later instantiation
            self.extension_processors['web_api_server'] = WebAPIServer

            self.loaded_extensions['web'] = {
                'components': ['web_api_server'],
                'status': 'loaded'
            }

        except ImportError as e:
            logging.error(f"Web extension import failed: {e}")
            raise
        except Exception as e:
            logging.error(f"Web extension loading failed: {e}")
            raise

    def _load_cloud_extension(self):
        """Load cloud extension"""
        try:
            # Import cloud extension
            from extensions.cloud import CLOUD_AVAILABLE, AWS_AVAILABLE, AZURE_AVAILABLE, GCP_AVAILABLE
            if not CLOUD_AVAILABLE:
                raise ImportError("Cloud dependencies not available")

            available_providers = []
            available_inputs = []

            # Load AWS components if available
            if AWS_AVAILABLE:
                from extensions.cloud.providers.aws import AWSCloudProvider
                from extensions.cloud.inputs.cloudwatch import CloudWatchInput

                self.extension_processors['aws_provider'] = AWSCloudProvider
                self.extension_processors['cloudwatch_input'] = CloudWatchInput
                available_providers.append('aws')
                available_inputs.append('cloudwatch')
                self.extension_plugins['cloud'] = {'inputs': {'cloudwatch': CloudWatchInput}}

            # Future: Azure and GCP components would be loaded here

            self.loaded_extensions['cloud'] = {
                'providers': available_providers,
                'inputs': available_inputs,
                'outputs': [],
                'status': 'loaded',
                'aws_available': AWS_AVAILABLE,
                'azure_available': AZURE_AVAILABLE,
                'gcp_available': GCP_AVAILABLE
            }

        except ImportError as e:
            logging.error(f"Cloud extension import failed: {e}")
            raise
        except Exception as e:
            logging.error(f"Cloud extension loading failed: {e}")
            raise

    def _load_agentic_extension(self):
        """Load agentic extension"""
        try:
            from extensions.agentic import AGENTIC_AVAILABLE
            if not AGENTIC_AVAILABLE:
                raise ImportError("anthropic package not installed")

            from extensions.agentic.main import AgenticExtension
            self.extension_processors['agentic'] = AgenticExtension
            self.loaded_extensions['agentic'] = {'status': 'loaded'}

        except ImportError as e:
            logging.error(f"Agentic extension import failed: {e}")
            raise
        except Exception as e:
            logging.error(f"Agentic extension loading failed: {e}")
            raise

    def plugin_specs(self, section: str) -> List[tuple]:
        """Plugins configured under [extensions.<ext>.<section>.<key>] for every
        loaded extension, as (extension, key, class_or_None, config).

        The class is looked up by the config's `processor_type`/`type` key, falling
        back to the section key. Used for both 'inputs' and 'processors'. An array of
        tables ([[...]]) gives one entry per table. Extension-wide settings fill in
        whatever the plugin's own table does not set."""
        specs = []
        for ext in self.loaded_extensions:
            ext_config = self.extensions_config.get(ext, {})
            if not isinstance(ext_config, dict):
                continue
            classes = self.extension_plugins.get(ext, {}).get(section, {})
            defaults = {param: ext_config[setting]
                        for setting, param in PLUGIN_DEFAULTS.get((ext, section), {}).items()
                        if setting in ext_config}
            for key, tables in (ext_config.get(section) or {}).items():
                for table in tables if isinstance(tables, list) else [tables]:
                    # [extensions.cloud.aws] holds the credentials and region for cloudwatch
                    shared = ext_config.get('aws', {}) if (ext, key) == ('cloud', 'cloudwatch') else {}
                    config = {**defaults, **shared, **table}
                    if ext == 'ml' and ext_config.get('models_path') and 'model_path' not in config:
                        name = table.get('alias') or key
                        config['model_path'] = str(Path(ext_config['models_path']) / f"{name}.pkl")
                    type_name = config.pop('processor_type', None) or config.pop('type', None) or key
                    specs.append((ext, key, classes.get(type_name), config))
        return specs

    def create_extension_processor(self, processor_type: str, name: str, config: Dict[str, Any]) -> Optional[Processor]:
        """Create an extension processor if available"""
        if processor_type not in self.extension_processors:
            return None

        try:
            processor_class = self.extension_processors[processor_type]
            return processor_class(**config)

        except Exception as e:
            logging.error(f"Failed to create extension processor '{processor_type}': {e}")
            return None

    def start_services(self, agent) -> None:
        """Start extension services that run next to the pipeline (the web API)."""
        if 'web' not in self.loaded_extensions or self.web_server:
            return
        try:
            web_config = self.extensions_config.get('web', {})
            server_class = self.extension_processors['web_api_server']
            server = server_class(
                port=web_config.get('port', 8080),
                host=web_config.get('host', '0.0.0.0'),
                enable_cors=web_config.get('enable_cors', True),
                api_key=web_config.get('api_key'),
                max_connections=web_config.get('max_connections'),
                security=web_config.get('security'),
                request_timeout=web_config.get('request_timeout'),
                telegraf_instance=agent,
            )
            if server.start_server_background():
                self.web_server = server
        except Exception as e:
            logging.error(f"Web API server failed to start: {e}")

    def is_extension_enabled(self, ext_name: str) -> bool:
        """Check if an extension is enabled and loaded"""
        return ext_name in self.loaded_extensions

    def get_extension_status(self) -> Dict[str, Any]:
        """Get status of all extensions"""
        return {
            'available_extensions': self.available_extensions,
            'loaded_extensions': self.loaded_extensions,
            'extension_processors': list(self.extension_processors.keys())
        }

    def get_available_processors(self) -> List[str]:
        """Get list of available extension processors"""
        return list(self.extension_processors.keys())

    def shutdown_extensions(self):
        """Shutdown all loaded extensions"""
        if self.web_server:
            try:
                self.web_server.stop_server()
            except Exception as e:
                logging.error(f"Error stopping Web API server: {e}")
            self.web_server = None

        for ext_name in self.loaded_extensions:
            logging.info(f"Shutting down extension: {ext_name}")

        self.loaded_extensions.clear()
        self.extension_processors.clear()
        self.extension_plugins.clear()