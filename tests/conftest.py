"""
Pytest configuration and shared fixtures for TelegrafPy tests
"""

import pytest
import sys
import os
import logging
from unittest.mock import Mock

# Add the project root to Python path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from base import Metric

# Configure logging for tests
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)

@pytest.fixture
def sample_metric():
    """Create a sample metric for testing"""
    return Metric(
        name="test_metric",
        tags={"host": "localhost", "region": "us-east"},
        fields={"value": 42.5, "count": 10, "status": "ok"},
        timestamp=1234567890
    )

@pytest.fixture
def sample_metrics():
    """Create multiple sample metrics for testing"""
    return [
        Metric("cpu", {"host": "server1"}, {"usage": 45.2}, 1234567890),
        Metric("memory", {"host": "server1"}, {"usage": 67.8}, 1234567891),
        Metric("disk", {"host": "server2"}, {"usage": 23.1}, 1234567892),
    ]

@pytest.fixture
def mock_logger():
    """Mock logger for testing"""
    return Mock()

# Test configuration
def pytest_configure(config):
    """Configure pytest with custom markers"""
    config.addinivalue_line(
        "markers", "integration: mark test as integration test"
    )
    config.addinivalue_line(
        "markers", "slow: mark test as slow running"
    )
    config.addinivalue_line(
        "markers", "network: mark test as requiring network access"
    )