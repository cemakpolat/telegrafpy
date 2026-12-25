# Streaming Extension for TelegrafPy
# Optional real-time stream processing capabilities

import asyncio
import logging

# Streaming is always available (uses built-in asyncio)
STREAMING_AVAILABLE = True

try:
    # Original base classes for legacy compatibility
    from .base import StreamProcessor, StreamWindow
    from .processors.windowed_aggregation import WindowedAggregationProcessor

    # Phase 3 modular streaming framework
    from .window import Window, TumblingWindow, SlidingWindow, SessionWindow
    from .operators import (
        StreamOperator,
        MapOperator,
        FilterOperator,
        AggregateOperator,
        RateOfChangeOperator,
        PipelineOperator,
    )
    from .stream import MetricStream
    from .config import StreamingConfig

    __all__ = [
        # Legacy components
        'StreamProcessor',
        'StreamWindow',
        'WindowedAggregationProcessor',
        # Phase 3 components
        'Window',
        'TumblingWindow',
        'SlidingWindow',
        'SessionWindow',
        'StreamOperator',
        'MapOperator',
        'FilterOperator',
        'AggregateOperator',
        'RateOfChangeOperator',
        'PipelineOperator',
        'MetricStream',
        'StreamingConfig',
        'STREAMING_AVAILABLE'
    ]

except Exception as e:
    logging.warning(f"Some streaming components failed to import: {e}")
    __all__ = ['STREAMING_AVAILABLE']


def check_streaming_dependencies():
    """Check if streaming dependencies are available"""
    # Streaming uses built-in Python libraries
    return True, []