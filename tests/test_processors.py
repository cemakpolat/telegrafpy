"""
Test suite for the 4 new processor plugins:
- RegexProcessor
- TemplateProcessor
- ConversionProcessor
- EnrichmentProcessor
"""

import pytest
import sys
from pathlib import Path

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from base import Metric
from plugins.processors.regex_processor import RegexProcessor
from plugins.processors.template_processor import TemplateProcessor
from plugins.processors.conversion_processor import ConversionProcessor
from plugins.processors.enrichment_processor import EnrichmentProcessor


class TestRegexProcessor:
    """Test RegexProcessor functionality."""

    def test_simple_regex_extraction(self):
        """Test basic regex pattern matching and field extraction."""
        patterns = [
            {
                'source_field': 'message',
                'regex': r'version=(\d+\.\d+\.\d+)',
                'dest_field': 'version'
            }
        ]
        processor = RegexProcessor(patterns=patterns)

        metric = Metric(
            name='app_info',
            tags={'app': 'myapp'},
            fields={'message': 'app=myapp version=1.2.3 status=ok'}
        )

        results = processor.process([metric])
        assert len(results) == 1
        assert results[0].fields.get('version') == '1.2.3'
        assert results[0].fields.get('message') == 'app=myapp version=1.2.3 status=ok'

    def test_regex_multiple_capture_groups(self):
        """Test regex with multiple capture groups."""
        patterns = [
            {
                'source_field': 'log_line',
                'regex': r'(\w+)=(\w+) (\w+)=(\d+)',
                'dest_fields': ['key1', 'val1', 'key2', 'val2']
            }
        ]
        processor = RegexProcessor(patterns=patterns)

        metric = Metric(
            name='logs',
            tags={},
            fields={'log_line': 'status=running level=5'}
        )

        results = processor.process([metric])
        assert len(results) == 1
        assert results[0].fields.get('key1') == 'status'
        assert results[0].fields.get('val1') == 'running'
        assert results[0].fields.get('key2') == 'level'
        assert results[0].fields.get('val2') == '5'

    def test_regex_case_insensitive(self):
        """Test case insensitive regex matching."""
        patterns = [
            {
                'source_field': 'message',
                'regex': r'ERROR: (.+)',
                'dest_field': 'error_msg',
                'case_insensitive': True
            }
        ]
        processor = RegexProcessor(patterns=patterns)

        metric = Metric(
            name='logs',
            tags={},
            fields={'message': 'error: Database connection failed'}
        )

        results = processor.process([metric])
        assert len(results) == 1
        assert results[0].fields.get('error_msg') == 'Database connection failed'

    def test_regex_no_match_optional(self):
        """Test metric passes through when optional pattern doesn't match."""
        patterns = [
            {
                'source_field': 'message',
                'regex': r'version=(\d+\.\d+\.\d+)',
                'dest_field': 'version',
                'required': False
            }
        ]
        processor = RegexProcessor(patterns=patterns)

        metric = Metric(
            name='app_info',
            tags={},
            fields={'message': 'app=myapp status=ok'}
        )

        results = processor.process([metric])
        assert len(results) == 1
        assert 'version' not in results[0].fields

    def test_regex_no_match_required(self):
        """Test metric is dropped when required pattern doesn't match."""
        patterns = [
            {
                'source_field': 'message',
                'regex': r'version=(\d+\.\d+\.\d+)',
                'dest_field': 'version',
                'required': True
            }
        ]
        processor = RegexProcessor(patterns=patterns)

        metric = Metric(
            name='app_info',
            tags={},
            fields={'message': 'app=myapp status=ok'}
        )

        results = processor.process([metric])
        assert len(results) == 0


class TestTemplateProcessor:
    """Test TemplateProcessor functionality."""

    def test_go_template_field_replacement(self):
        """Test Go-style template field replacement."""
        transforms = {
            'formatted_message': 'Host {{.host}}: {{.event}}'
        }
        processor = TemplateProcessor(transforms=transforms)

        metric = Metric(
            name='system',
            tags={'host': 'server-01'},
            fields={'event': 'CPU spike detected', 'cpu_usage': 85}
        )

        results = processor.process([metric])
        assert len(results) == 1
        assert results[0].fields.get('formatted_message') == 'Host server-01: CPU spike detected'

    def test_template_with_pipe_filters(self):
        """Test templates with pipe filter functions."""
        transforms = {
            'upper_name': '{{.name | upper}}'
        }
        processor = TemplateProcessor(transforms=transforms)

        metric = Metric(
            name='app',
            tags={},
            fields={'name': 'myapp'}
        )

        results = processor.process([metric])
        assert len(results) == 1
        assert results[0].fields.get('upper_name') == 'MYAPP'

    def test_template_multiple_transforms(self):
        """Test multiple template transformations."""
        transforms = {
            'message': '{{.service}} at {{.timestamp}}',
            'status_upper': '{{.status | upper}}'
        }
        processor = TemplateProcessor(transforms=transforms)

        metric = Metric(
            name='service_status',
            tags={},
            fields={'service': 'payment-api', 'status': 'healthy', 'timestamp': 1234567890}
        )

        results = processor.process([metric])
        assert len(results) == 1
        assert results[0].fields.get('message') == 'payment-api at 1234567890'
        assert results[0].fields.get('status_upper') == 'HEALTHY'

    def test_template_overwrite_flag(self):
        """Test overwrite_existing flag behavior."""
        transforms = {
            'cpu_usage': 'CPU: {{.cpu_usage}}%'
        }

        # Without overwrite
        processor = TemplateProcessor(transforms=transforms, overwrite_existing=False)
        metric = Metric(
            name='system',
            tags={},
            fields={'cpu_usage': 45}
        )

        results = processor.process([metric])
        assert len(results) == 1
        assert results[0].fields.get('cpu_usage_transformed') == 'CPU: 45%'
        assert results[0].fields.get('cpu_usage') == 45  # Original preserved

        # With overwrite
        processor = TemplateProcessor(transforms=transforms, overwrite_existing=True)
        results = processor.process([metric])
        assert len(results) == 1
        assert results[0].fields.get('cpu_usage') == 'CPU: 45%'


class TestConversionProcessor:
    """Test ConversionProcessor functionality."""

    def test_temperature_celsius_to_fahrenheit(self):
        """Test Celsius to Fahrenheit conversion."""
        conversions = [
            {'field': 'cpu_temp', 'from_unit': 'c', 'to_unit': 'f'}
        ]
        processor = ConversionProcessor(conversions=conversions)

        metric = Metric(
            name='system',
            tags={},
            fields={'cpu_temp': 25.0}
        )

        results = processor.process([metric])
        assert len(results) == 1
        # 25°C = 77°F
        assert abs(results[0].fields['cpu_temp'] - 77.0) < 0.01

    def test_temperature_fahrenheit_to_celsius(self):
        """Test Fahrenheit to Celsius conversion."""
        conversions = [
            {'field': 'temp', 'from_unit': 'f', 'to_unit': 'c'}
        ]
        processor = ConversionProcessor(conversions=conversions)

        metric = Metric(
            name='sensor',
            tags={},
            fields={'temp': 32.0}
        )

        results = processor.process([metric])
        assert len(results) == 1
        # 32°F = 0°C
        assert abs(results[0].fields['temp'] - 0.0) < 0.01

    def test_storage_mb_to_gb(self):
        """Test megabytes to gigabytes conversion."""
        conversions = [
            {'field': 'disk_usage', 'from_unit': 'mb', 'to_unit': 'gb'}
        ]
        processor = ConversionProcessor(conversions=conversions)

        metric = Metric(
            name='disk',
            tags={},
            fields={'disk_usage': 1024.0}
        )

        results = processor.process([metric])
        assert len(results) == 1
        # 1024 MB = 1 GB
        assert abs(results[0].fields['disk_usage'] - 1.0) < 0.01

    def test_storage_bytes_to_mb(self):
        """Test bytes to megabytes conversion."""
        conversions = [
            {'field': 'file_size', 'from_unit': 'b', 'to_unit': 'mb'}
        ]
        processor = ConversionProcessor(conversions=conversions)

        metric = Metric(
            name='file',
            tags={},
            fields={'file_size': 1048576.0}  # 1 MB in bytes
        )

        results = processor.process([metric])
        assert len(results) == 1
        assert abs(results[0].fields['file_size'] - 1.0) < 0.01

    def test_duration_seconds_to_milliseconds(self):
        """Test seconds to milliseconds conversion."""
        conversions = [
            {'field': 'response_time', 'from_unit': 's', 'to_unit': 'ms'}
        ]
        processor = ConversionProcessor(conversions=conversions)

        metric = Metric(
            name='api',
            tags={},
            fields={'response_time': 1.5}
        )

        results = processor.process([metric])
        assert len(results) == 1
        # 1.5 seconds = 1500 milliseconds
        assert abs(results[0].fields['response_time'] - 1500.0) < 0.01

    def test_speed_mps_to_kmh(self):
        """Test meters per second to kilometers per hour."""
        conversions = [
            {'field': 'wind_speed', 'from_unit': 'm/s', 'to_unit': 'km/h'}
        ]
        processor = ConversionProcessor(conversions=conversions)

        metric = Metric(
            name='weather',
            tags={},
            fields={'wind_speed': 10.0}
        )

        results = processor.process([metric])
        assert len(results) == 1
        # 10 m/s = 36 km/h
        assert abs(results[0].fields['wind_speed'] - 36.0) < 0.01

    def test_multiple_conversions(self):
        """Test multiple field conversions in one metric."""
        conversions = [
            {'field': 'temp', 'from_unit': 'c', 'to_unit': 'f'},
            {'field': 'disk_size', 'from_unit': 'mb', 'to_unit': 'gb'}
        ]
        processor = ConversionProcessor(conversions=conversions)

        metric = Metric(
            name='system',
            tags={},
            fields={'temp': 20.0, 'disk_size': 2048.0}
        )

        results = processor.process([metric])
        assert len(results) == 1
        assert abs(results[0].fields['temp'] - 68.0) < 0.01
        assert abs(results[0].fields['disk_size'] - 2.0) < 0.01

    def test_same_unit_no_conversion(self):
        """Test that same unit conversions are no-ops."""
        conversions = [
            {'field': 'value', 'from_unit': 'c', 'to_unit': 'c'}
        ]
        processor = ConversionProcessor(conversions=conversions)

        metric = Metric(
            name='sensor',
            tags={},
            fields={'value': 42.0}
        )

        results = processor.process([metric])
        assert len(results) == 1
        assert results[0].fields['value'] == 42.0


class TestEnrichmentProcessor:
    """Test EnrichmentProcessor functionality."""

    def test_dns_lookup_initialization(self):
        """Test that DNS enrichment processor initializes correctly."""
        processor = EnrichmentProcessor(
            enrichment_source='dns',
            lookup_field='hostname',
            output_field='ip_address'
        )

        assert processor.enrichment_source == 'dns'
        assert processor.lookup_field == 'hostname'
        assert processor.output_field == 'ip_address'

    def test_api_lookup_missing_url(self):
        """Test that API enrichment requires URL."""
        processor = EnrichmentProcessor(
            enrichment_source='api',
            lookup_field='ip',
            output_field='enrichment',
            api_url=None
        )

        # Should initialize but log error
        assert processor.api_url is None

    def test_geoip_processor_initialization(self):
        """Test GeoIP enrichment processor."""
        processor = EnrichmentProcessor(
            enrichment_source='geoip',
            lookup_field='source_ip',
            output_field='geo'
        )

        assert processor.enrichment_source == 'geoip'
        metric = Metric(
            name='network',
            tags={},
            fields={'source_ip': '8.8.8.8'}
        )

        # Process should handle gracefully even if lookup fails
        results = processor.process([metric])
        assert len(results) == 1
        assert results[0].fields.get('source_ip') == '8.8.8.8'

    def test_enrichment_missing_lookup_field(self):
        """Test that enrichment skips metrics without lookup field."""
        processor = EnrichmentProcessor(
            enrichment_source='dns',
            lookup_field='hostname',
            output_field='ip_address'
        )

        metric = Metric(
            name='network',
            tags={},
            fields={'other_field': 'value'}
        )

        results = processor.process([metric])
        assert len(results) == 1
        assert results[0].fields == {'other_field': 'value'}

    def test_namepass_filter(self):
        """Test that namepass filter works."""
        processor = EnrichmentProcessor(
            enrichment_source='dns',
            lookup_field='host',
            output_field='ip',
            namepass=['network_metric']
        )

        metric1 = Metric(name='network_metric', tags={}, fields={'host': 'localhost'})
        metric2 = Metric(name='other_metric', tags={}, fields={'host': 'localhost'})

        results = processor.process([metric1, metric2])
        assert len(results) == 2
        # Both should pass through but only first is processed for enrichment


if __name__ == '__main__':
    pytest.main([__file__, '-v'])
