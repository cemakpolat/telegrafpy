"""
Tests for MQTT Input Plugin
"""

import pytest
import asyncio
import json
from unittest.mock import Mock, patch, MagicMock
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../'))

from plugins.inputs.mqtt_input import MQTTInputPlugin
from base import Metric


class TestMQTTInputPlugin:
    """Test MQTT Input Plugin communication and data handling"""

    @patch('plugins.inputs.mqtt_input.mqtt.Client')
    def test_initialization_success(self, mock_client_class):
        """Test successful MQTT client initialization"""
        mock_client = Mock()
        mock_client_class.return_value = mock_client
        mock_client.connect.return_value = None

        plugin = MQTTInputPlugin("localhost", 1883, "test/topic")

        # Verify client setup
        mock_client_class.assert_called_once()
        mock_client.connect.assert_called_once_with("localhost", 1883, 60)
        mock_client.loop_start.assert_called_once()

        # Verify callbacks are set
        assert plugin.client.on_connect is not None
        assert plugin.client.on_disconnect is not None
        assert plugin.client.on_message is not None

    @patch('plugins.inputs.mqtt_input.mqtt.Client')
    def test_initialization_failure(self, mock_client_class):
        """Test MQTT client initialization failure"""
        mock_client = Mock()
        mock_client_class.return_value = mock_client
        mock_client.connect.side_effect = Exception("Connection failed")

        plugin = MQTTInputPlugin("invalid_host", 1883, "test/topic")

        # Should handle connection failure gracefully
        assert plugin.client is not None  # Client object created
        assert not plugin.connected  # But not connected

    @patch('plugins.inputs.mqtt_input.mqtt.Client')
    def test_on_connect_callback(self, mock_client_class):
        """Test MQTT on_connect callback handling"""
        mock_client = Mock()
        mock_client_class.return_value = mock_client

        plugin = MQTTInputPlugin("localhost", 1883, "sensors/+/data")

        # Test successful connection
        plugin.on_connect(mock_client, None, None, 0)
        assert plugin.connected is True
        mock_client.subscribe.assert_called_with("sensors/+/data", 0)

        # Test failed connection
        plugin.on_connect(mock_client, None, None, 1)
        assert plugin.connected is False

    @patch('plugins.inputs.mqtt_input.mqtt.Client')
    def test_message_handling_json(self, mock_client_class):
        """Test MQTT message handling with JSON payload"""
        mock_client = Mock()
        mock_client_class.return_value = mock_client

        plugin = MQTTInputPlugin("localhost", 1883, "sensors/temp/data")

        # Create mock message with JSON payload
        mock_msg = Mock()
        mock_msg.topic = "sensors/temp/data"
        mock_msg.payload.decode.return_value = '{"temperature": 25.5, "humidity": 65.2}'
        mock_msg.qos = 1

        # Process message
        plugin.on_message(mock_client, None, mock_msg)

        # Verify metric was created
        assert len(plugin.metrics) == 1
        metric = plugin.metrics[0]
        assert metric.name == "mqtt"
        assert metric.tags["topic"] == "sensors/temp/data"
        assert metric.tags["qos"] == "1"
        assert metric.fields["temperature"] == 25.5
        assert metric.fields["humidity"] == 65.2

    @patch('plugins.inputs.mqtt_input.mqtt.Client')
    def test_message_handling_plain_text(self, mock_client_class):
        """Test MQTT message handling with plain text payload"""
        mock_client = Mock()
        mock_client_class.return_value = mock_client

        plugin = MQTTInputPlugin("localhost", 1883, "sensors/status")

        # Create mock message with plain text
        mock_msg = Mock()
        mock_msg.topic = "sensors/status"
        mock_msg.payload.decode.return_value = "online"
        mock_msg.qos = 0

        plugin.on_message(mock_client, None, mock_msg)

        # Verify metric was created with text value
        assert len(plugin.metrics) == 1
        metric = plugin.metrics[0]
        assert metric.fields["value"] == "online"

    @patch('plugins.inputs.mqtt_input.mqtt.Client')
    def test_message_handling_invalid_json(self, mock_client_class):
        """Test MQTT message handling with invalid JSON"""
        mock_client = Mock()
        mock_client_class.return_value = mock_client

        plugin = MQTTInputPlugin("localhost", 1883, "sensors/data")

        # Create mock message with invalid JSON
        mock_msg = Mock()
        mock_msg.topic = "sensors/data"
        mock_msg.payload.decode.return_value = "invalid json {"
        mock_msg.qos = 0

        plugin.on_message(mock_client, None, mock_msg)

        # Should handle invalid JSON gracefully
        assert len(plugin.metrics) == 1
        metric = plugin.metrics[0]
        assert metric.fields["value"] == "invalid json {"

    @patch('plugins.inputs.mqtt_input.mqtt.Client')
    def test_gather_with_thread_safety(self, mock_client_class):
        """Test thread-safe metric gathering"""
        mock_client = Mock()
        mock_client_class.return_value = mock_client

        plugin = MQTTInputPlugin("localhost", 1883, "test/topic")
        plugin.on_connect(mock_client, None, None, 0)

        # Add some metrics
        mock_msg1 = Mock()
        mock_msg1.topic = "test/topic"
        mock_msg1.payload.decode.return_value = '{"value": 1}'
        mock_msg1.qos = 0

        mock_msg2 = Mock()
        mock_msg2.topic = "test/topic"
        mock_msg2.payload.decode.return_value = '{"value": 2}'
        mock_msg2.qos = 0

        plugin.on_message(mock_client, None, mock_msg1)
        plugin.on_message(mock_client, None, mock_msg2)

        # Gather metrics
        metrics = plugin.gather()

        # Should return all metrics and clear the buffer
        assert len(metrics) == 2
        assert metrics[0].fields["value"] == 1
        assert metrics[1].fields["value"] == 2

        # Buffer should be empty after gather
        empty_metrics = plugin.gather()
        assert len(empty_metrics) == 0

    @patch('plugins.inputs.mqtt_input.mqtt.Client')
    def test_disconnect_handling(self, mock_client_class):
        """Test MQTT disconnect callback"""
        mock_client = Mock()
        mock_client_class.return_value = mock_client

        plugin = MQTTInputPlugin("localhost", 1883, "test/topic")
        plugin.connected = True

        # Test disconnect
        plugin.on_disconnect(mock_client, None, 0)
        assert plugin.connected is False

    @patch('plugins.inputs.mqtt_input.mqtt.Client')
    def test_quality_of_service_levels(self, mock_client_class):
        """Test different QoS levels are handled correctly"""
        mock_client = Mock()
        mock_client_class.return_value = mock_client

        # Test with QoS 1
        plugin = MQTTInputPlugin("localhost", 1883, "test/topic", qos=1)

        plugin.on_connect(mock_client, None, None, 0)
        mock_client.subscribe.assert_called_with("test/topic", 1)

        # Test with QoS 2
        plugin2 = MQTTInputPlugin("localhost", 1883, "test/topic", qos=2)
        plugin2.on_connect(mock_client, None, None, 0)
        mock_client.subscribe.assert_called_with("test/topic", 2)