"""
Tests for Python Code Processor
"""

import pytest
from unittest.mock import Mock, patch
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../'))

from plugins.processors.python_code import Python_codeProcessor as PythonCodeProcessor
from base import Metric


class TestPythonCodeProcessor:
    """Test Python Code Processor safety and execution"""

    def test_initialization_valid_code(self):
        """Test initialization with valid Python code"""
        code = "metric.fields['processed'] = True"
        processor = PythonCodeProcessor(code)

        assert processor.code == code
        assert processor.compiled_code is not None
        assert processor.safe_mode is True

    def test_initialization_invalid_code(self):
        """Test initialization with invalid Python code"""
        code = "invalid python syntax $$"
        processor = PythonCodeProcessor(code)

        assert processor.compiled_code is None

    def test_safe_mode_execution(self):
        """Test safe mode execution with restricted globals"""
        code = """
metric.fields['doubled'] = metric.fields['value'] * 2
metric.tags['processed'] = 'true'
"""
        processor = PythonCodeProcessor(code, safe_mode=True)

        metric = Metric("test", {"host": "localhost"}, {"value": 21})
        result = processor.process([metric])

        assert len(result) == 1
        processed_metric = result[0]
        assert processed_metric.fields['doubled'] == 42
        assert processed_metric.tags['processed'] == 'true'

    def test_unsafe_mode_execution(self):
        """Test unsafe mode with full globals access"""
        code = """
import os
metric.fields['env_user'] = os.environ.get('USER', 'unknown')
"""
        processor = PythonCodeProcessor(code, safe_mode=False)

        metric = Metric("test", {"host": "localhost"}, {"value": 42})
        result = processor.process([metric])

        assert len(result) == 1
        # Should have access to os module in unsafe mode
        assert 'env_user' in result[0].fields

    def test_restricted_builtins_safe_mode(self):
        """Test that dangerous builtins are restricted in safe mode"""
        code = """
# This should not work in safe mode
metric.fields['result'] = open('/etc/passwd', 'r')
"""
        processor = PythonCodeProcessor(code, safe_mode=True)

        metric = Metric("test", {"host": "localhost"}, {"value": 42})
        result = processor.process([metric])

        # Should return original metric on error
        assert len(result) == 1
        assert result[0] == metric  # Original metric preserved

    def test_allowed_builtins_safe_mode(self):
        """Test that safe builtins work in safe mode"""
        code = """
metric.fields['length'] = len(metric.tags)
metric.fields['max_val'] = max([1, 2, 3, 4, 5])
metric.fields['str_val'] = str(metric.fields['value'])
"""
        processor = PythonCodeProcessor(code, safe_mode=True)

        metric = Metric("test", {"host": "localhost", "region": "us"}, {"value": 42})
        result = processor.process([metric])

        assert len(result) == 1
        processed = result[0]
        assert processed.fields['length'] == 2  # Two tags
        assert processed.fields['max_val'] == 5
        assert processed.fields['str_val'] == "42"

    def test_available_modules_safe_mode(self):
        """Test that safe modules are available"""
        code = """
import time
import math
import json

metric.fields['timestamp'] = time.time()
metric.fields['sqrt'] = math.sqrt(metric.fields['value'])
metric.fields['json_data'] = json.dumps({"test": True})
"""
        processor = PythonCodeProcessor(code, safe_mode=True)

        metric = Metric("test", {"host": "localhost"}, {"value": 16})
        result = processor.process([metric])

        assert len(result) == 1
        processed = result[0]
        assert isinstance(processed.fields['timestamp'], float)
        assert processed.fields['sqrt'] == 4.0
        assert '"test": true' in processed.fields['json_data'].lower()

    def test_error_handling_preserves_original(self):
        """Test that errors preserve the original metric"""
        code = """
# This will cause an error
metric.fields['error'] = 1 / 0
"""
        processor = PythonCodeProcessor(code, safe_mode=True)

        original_metric = Metric("test", {"host": "localhost"}, {"value": 42})
        result = processor.process([original_metric])

        # Should return original metric when error occurs
        assert len(result) == 1
        assert result[0].name == original_metric.name
        assert result[0].tags == original_metric.tags
        assert result[0].fields == original_metric.fields

    def test_multiple_metrics_processing(self):
        """Test processing multiple metrics"""
        code = """
metric.fields['index'] = metric.tags.get('index', 0)
metric.fields['doubled'] = metric.fields['value'] * 2
"""
        processor = PythonCodeProcessor(code, safe_mode=True)

        metrics = [
            Metric("test", {"index": "1"}, {"value": 10}),
            Metric("test", {"index": "2"}, {"value": 20}),
            Metric("test", {"index": "3"}, {"value": 30}),
        ]

        result = processor.process(metrics)

        assert len(result) == 3
        assert result[0].fields['doubled'] == 20
        assert result[1].fields['doubled'] == 40
        assert result[2].fields['doubled'] == 60

    def test_metric_mutation_isolation(self):
        """Test that metric mutations are isolated using deep copy"""
        code = """
metric.fields['new_field'] = 'added'
"""
        processor = PythonCodeProcessor(code, safe_mode=True)

        original_metric = Metric("test", {"host": "localhost"}, {"value": 42})
        original_fields_count = len(original_metric.fields)

        result = processor.process([original_metric])

        # Original metric should be unchanged
        assert len(original_metric.fields) == original_fields_count
        assert 'new_field' not in original_metric.fields

        # Processed metric should have the new field
        assert len(result[0].fields) == original_fields_count + 1
        assert result[0].fields['new_field'] == 'added'

    def test_invalid_compiled_code_handling(self):
        """Test handling when compiled code is None"""
        processor = PythonCodeProcessor("invalid syntax")
        processor.compiled_code = None  # Simulate compilation failure

        metric = Metric("test", {"host": "localhost"}, {"value": 42})
        result = processor.process([metric])

        # Should return original metrics when no compiled code
        assert len(result) == 1
        assert result[0] == metric

    def test_non_metric_return_handling(self):
        """Test handling when code returns non-Metric object"""
        code = """
metric = "not a metric object"
"""
        processor = PythonCodeProcessor(code, safe_mode=True)

        original_metric = Metric("test", {"host": "localhost"}, {"value": 42})
        result = processor.process([original_metric])

        # Should return original metric when invalid object returned
        assert len(result) == 1
        assert isinstance(result[0], Metric)
        assert result[0].name == "test"

    def test_complex_data_processing(self):
        """Test complex data transformation"""
        code = """
# Calculate statistics
values = [metric.fields.get('cpu', 0), metric.fields.get('memory', 0), metric.fields.get('disk', 0)]
metric.fields['avg_usage'] = sum(values) / len(values)
metric.fields['max_usage'] = max(values)
metric.fields['total_usage'] = sum(values)

# Add severity based on average
if metric.fields['avg_usage'] > 80:
    metric.tags['severity'] = 'critical'
elif metric.fields['avg_usage'] > 60:
    metric.tags['severity'] = 'warning'
else:
    metric.tags['severity'] = 'normal'
"""
        processor = PythonCodeProcessor(code, safe_mode=True)

        metric = Metric("system", {"host": "server1"}, {"cpu": 75, "memory": 85, "disk": 60})
        result = processor.process([metric])

        assert len(result) == 1
        processed = result[0]
        assert processed.fields['avg_usage'] == 220/3  # (75+85+60)/3
        assert processed.fields['max_usage'] == 85
        assert processed.fields['total_usage'] == 220
        assert processed.tags['severity'] == 'warning'  # avg is ~73.3