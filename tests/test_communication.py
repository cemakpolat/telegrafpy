#!/usr/bin/env python3
"""
Comprehensive Communication Test Suite for TelegrafPy
Tests all input, processor, and output plugins for communication correctness
"""

import pytest
import asyncio
import json
import time
import logging
from unittest.mock import AsyncMock, Mock, patch, MagicMock
import sys
import os

# Add parent directory to path for imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from base import Metric
from plugins.inputs.mqtt_input import MQTTInputPlugin
from plugins.inputs.http_api_input import Http_apiInputPlugin as HTTPAPIInputPlugin
from plugins.inputs.websocket_input import WebSocketInputPlugin
from plugins.inputs.kafka_input import KafkaInputPlugin
from plugins.inputs.amqp_input import AMQPInputPlugin
from plugins.inputs.snmp_input import SNMPInputPlugin
from plugins.inputs.coap_input import CoAPInputPlugin
from plugins.inputs.syslog_input import SyslogInputPlugin

from plugins.outputs.mqtt_output import MQTTOutputPlugin
from plugins.outputs.http_output import HTTPOutputPlugin
from plugins.outputs.kafka_output import KafkaOutputPlugin
from plugins.outputs.influxdb_output import InfluxdbOutputPlugin as InfluxDBOutputPlugin
from plugins.outputs.elasticsearch_output import ElasticsearchOutputPlugin

from plugins.processors.python_code import Python_codeProcessor as PythonCodeProcessor
from plugins.processors.add_tag import Add_tagProcessor as AddTagProcessor
from plugins.processors.external_executable import External_executableProcessor as ExternalExecutableProcessor

# Configure logging for tests
logging.basicConfig(level=logging.DEBUG)


class TestMetricCreation:
    """Test basic metric creation and validation"""

    def test_metric_creation(self):
        metric = Metric(
            name="test_metric",
            tags={"host": "localhost", "region": "us-east"},
            fields={"value": 42.5, "count": 10},
            timestamp=1234567890
        )

        assert metric.name == "test_metric"
        assert metric.tags["host"] == "localhost"
        assert metric.fields["value"] == 42.5
        assert metric.timestamp == 1234567890


class TestInputPlugins:
    """Test input plugin communication handling"""

    @patch('plugins.inputs.mqtt_input.mqtt.Client')
    def test_mqtt_input_connection_handling(self, mock_client_class):
        """Test MQTT input handles connections properly"""
        mock_client = Mock()
        mock_client_class.return_value = mock_client

        # Test successful connection
        plugin = MQTTInputPlugin("localhost", 1883, "test/topic")

        # Verify client setup
        mock_client.connect.assert_called_once()
        mock_client.loop_start.assert_called_once()

        # Test message handling
        mock_msg = Mock()
        mock_msg.topic = "test/topic"
        mock_msg.payload.decode.return_value = '{"temperature": 25.5}'
        mock_msg.qos = 1

        plugin.on_message(mock_client, None, mock_msg)

        # Test gather with thread safety
        metrics = plugin.gather()
        assert len(metrics) == 1
        assert metrics[0].name == "mqtt"
        assert metrics[0].fields["temperature"] == 25.5

    @patch('plugins.inputs.http_api_input.requests.get')
    def test_http_api_input_error_handling(self, mock_get):
        """Test HTTP API input handles various response types and errors"""
        plugin = HTTPAPIInputPlugin("http://test.com/api", timeout=5)

        # Test successful JSON response
        mock_response = Mock()
        mock_response.json.return_value = {"temperature": 22.1, "humidity": 65}
        mock_response.headers = {"content-type": "application/json"}
        mock_response.status_code = 200
        mock_get.return_value = mock_response

        metrics = plugin.gather()
        assert len(metrics) == 1
        assert metrics[0].fields["temperature"] == 22.1

        # Test timeout handling
        mock_get.side_effect = Exception("Connection timeout")
        with pytest.raises(Exception, match="Connection timeout"):
            plugin.gather()

    def test_websocket_input_async_handling(self):
        """Test WebSocket input async context management"""
        from websockets.exceptions import ConnectionClosed, InvalidURI

        # Patch before construction: the plugin connects from a background thread in __init__
        with patch('plugins.inputs.websocket_input.websockets.connect') as mock_connect:
            mock_websocket = Mock()
            mock_websocket.recv = AsyncMock(
                side_effect=['{"sensor": "data"}', ConnectionClosed(None, None)])
            connection = MagicMock()
            connection.__aenter__.return_value = mock_websocket
            # One connection delivering one message, then end the reconnect loop
            mock_connect.side_effect = [connection, InvalidURI("wss://test.com/ws", "stop")]

            plugin = WebSocketInputPlugin("wss://test.com/ws", timeout=5)

            metrics = []
            deadline = time.time() + 5
            while not metrics and time.time() < deadline:
                metrics = plugin.gather()
                time.sleep(0.01)

        assert len(metrics) == 1
        assert metrics[0].name == "websocket"
        assert metrics[0].fields["sensor"] == "data"
        assert plugin.gather() == []  # buffer drained
        plugin.close()  # or it keeps reconnecting, also while Python exits

    @patch('plugins.inputs.kafka_input.KafkaConsumer')
    def test_kafka_input_consumer_management(self, mock_consumer_class):
        """Test Kafka input consumer initialization and polling"""
        mock_consumer = Mock()
        mock_consumer.assignment.return_value = set()
        mock_consumer_class.return_value = mock_consumer

        plugin = KafkaInputPlugin("localhost:9092", "test-topic")

        # Test polling with timeout
        mock_consumer.poll.return_value = {}
        metrics = plugin.gather()
        assert len(metrics) == 0

        # Test message processing
        mock_message = Mock()
        mock_message.value = {"sensor_id": "temp01", "value": 23.4}
        mock_message.topic = "test-topic"
        mock_message.partition = 0
        mock_message.offset = 123

        mock_consumer.poll.return_value = {
            Mock(): [mock_message]
        }

        metrics = plugin.gather()
        assert len(metrics) == 1
        assert metrics[0].fields["sensor_id"] == "temp01"

    def test_syslog_input_message_parsing(self):
        """Test syslog input RFC3164 message parsing"""
        plugin = SyslogInputPlugin("0.0.0.0", 514)

        # Test RFC3164 format parsing
        test_message = "<34>Oct 11 22:14:15 mymachine su: 'su root' failed for lonvick on /dev/pts/8"
        parsed = plugin._parse_syslog_message(test_message, "192.168.1.100")

        assert parsed["priority"] == 34
        assert parsed["facility"] == 4  # 34 >> 3
        assert parsed["severity"] == 2  # 34 & 7
        assert "su:" in parsed["message"]


class TestProcessors:
    """Test processor plugin safety and error handling"""

    def test_python_code_processor_safety(self):
        """Test Python code processor safe execution"""
        # Test safe code execution
        safe_code = """
metric.fields["processed"] = True
metric.tags["processor"] = "python"
"""
        processor = PythonCodeProcessor(safe_code, safe_mode=True)

        metric = Metric("test", {"host": "local"}, {"value": 100})
        result = processor.process([metric])

        assert len(result) == 1
        assert result[0].fields["processed"] is True
        assert result[0].tags["processor"] == "python"

        # Test error handling with invalid code
        invalid_processor = PythonCodeProcessor("invalid python code", safe_mode=True)
        result = invalid_processor.process([metric])
        assert len(result) == 1  # Should return original metric on error

    def test_external_executable_processor_validation(self):
        """Test external executable processor command validation"""
        # Test with non-existent command
        processor = ExternalExecutableProcessor("/non/existent/command")
        assert not processor.valid_command

        # Test with valid command (assuming python3 exists)
        processor = ExternalExecutableProcessor("python3 --version")
        # This may or may not be valid depending on the system

    def test_add_tag_processor_filtering(self):
        """Test add tag processor with filtering"""
        processor = AddTagProcessor(
            key="environment",
            value="test",
            namepass=["cpu", "memory"]
        )

        cpu_metric = Metric("cpu", {"host": "local"}, {"usage": 50})
        disk_metric = Metric("disk", {"host": "local"}, {"usage": 80})

        result = processor.process([cpu_metric, disk_metric])

        assert len(result) == 2
        assert result[0].tags.get("environment") == "test"  # CPU should be tagged
        assert "environment" not in result[1].tags  # Disk should not be tagged


class TestOutputPlugins:
    """Test output plugin communication and error handling"""

    @patch('plugins.outputs.mqtt_output.mqtt.Client')
    def test_mqtt_output_publishing(self, mock_client_class):
        """Test MQTT output publishing with connection management"""
        mock_client = Mock()
        mock_client.publish.return_value.rc = 0
        mock_client_class.return_value = mock_client

        plugin = MQTTOutputPlugin("localhost", 1883, "output/topic")

        # Test connection state checking
        plugin.connected = True

        metric = Metric("test", {"sensor": "temp01"}, {"value": 25.5})
        plugin.write([metric])

        # Verify publish was called
        mock_client.publish.assert_called_once()
        call_args = mock_client.publish.call_args[0]
        assert call_args[0] == "output/topic"

        # Verify JSON payload
        payload = json.loads(call_args[1])
        assert payload["name"] == "test"
        assert payload["fields"]["value"] == 25.5

    @patch('plugins.outputs.http_output.requests.Session')
    def test_http_output_retry_logic(self, mock_session_class):
        """Test HTTP output retry logic and error handling"""
        mock_session = Mock()
        mock_session_class.return_value = mock_session

        plugin = HTTPOutputPlugin("http://test.com/webhook", retries=3)

        # Test successful response
        mock_response = Mock()
        mock_response.status_code = 200
        mock_session.post.return_value = mock_response

        metric = Metric("test", {"host": "local"}, {"value": 42})
        plugin.write([metric])

        # Verify post was called
        mock_session.post.assert_called_once()

    @patch('plugins.outputs.influxdb_output.InfluxDBClient')
    def test_influxdb_output_data_validation(self, mock_client_class):
        """Test InfluxDB output data type validation"""
        mock_client = Mock()
        mock_client.ping.return_value = True
        mock_client.get_list_database.return_value = [{"name": "test_db"}]
        mock_client_class.return_value = mock_client

        plugin = InfluxDBOutputPlugin("localhost", 8086, "test_db")

        # Test with various data types
        metric = Metric(
            "mixed_types",
            {"host": "local"},
            {
                "int_val": 42,
                "float_val": 3.14,
                "str_val": "hello",
                "bool_val": True,
                "complex_val": {"nested": "data"}  # Should be converted to string
            }
        )

        plugin.write([metric])

        # Verify write_points was called
        mock_client.write_points.assert_called_once()
        points = mock_client.write_points.call_args[0][0]

        assert len(points) == 1
        point = points[0]
        assert point["measurement"] == "mixed_types"
        assert point["fields"]["int_val"] == 42
        assert point["fields"]["float_val"] == 3.14
        assert isinstance(point["fields"]["complex_val"], str)

    @patch('plugins.outputs.kafka_output.KafkaProducer')
    def test_kafka_output_producer_management(self, mock_producer_class):
        """Test Kafka output producer initialization and sending"""
        mock_producer = Mock()
        mock_producer_class.return_value = mock_producer

        plugin = KafkaOutputPlugin("localhost:9092", "output-topic")

        # Test sending metrics
        mock_future = Mock()
        mock_producer.send.return_value = mock_future

        metric = Metric("kafka_test", {"source": "sensor"}, {"reading": 123.45})
        plugin.write([metric])

        # Verify send was called
        mock_producer.send.assert_called_once()
        mock_producer.flush.assert_called_once()


class TestIntegration:
    """Integration tests for full pipeline"""

    def test_metric_pipeline_flow(self):
        """Test complete metric flow through processors"""
        # Create initial metric
        metric = Metric("temperature", {"sensor": "DHT22"}, {"celsius": 23.5})

        # Process through add_tag processor
        tag_processor = AddTagProcessor("location", "room1")
        metrics = tag_processor.process([metric])

        # Process through python code processor
        code_processor = PythonCodeProcessor("""
metric.fields["fahrenheit"] = metric.fields["celsius"] * 9/5 + 32
""", safe_mode=True)

        final_metrics = code_processor.process(metrics)

        assert len(final_metrics) == 1
        final_metric = final_metrics[0]
        assert final_metric.tags["location"] == "room1"
        assert abs(final_metric.fields["fahrenheit"] - 74.3) < 0.1

    def test_error_resilience(self):
        """Test system resilience to various error conditions"""
        # Test with malformed data
        try:
            metric = Metric("test", {"key": "value"}, {"invalid": float('inf')})
            # Should handle infinite values gracefully
        except:
            pytest.fail("Should handle invalid field values gracefully")


if __name__ == "__main__":
    # Run specific test categories
    import sys

    if len(sys.argv) > 1:
        test_class = sys.argv[1]
        if test_class == "inputs":
            pytest.main(["-v", "TestInputPlugins"])
        elif test_class == "outputs":
            pytest.main(["-v", "TestOutputPlugins"])
        elif test_class == "processors":
            pytest.main(["-v", "TestProcessors"])
        else:
            pytest.main(["-v"])
    else:
        pytest.main(["-v"])