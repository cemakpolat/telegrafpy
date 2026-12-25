"""
Tests for InfluxDB Output Plugin
"""

import pytest
from unittest.mock import Mock, patch
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../'))

from plugins.outputs.influxdb_output import InfluxdbOutputPlugin as InfluxDBOutputPlugin
from base import Metric


class TestInfluxDBOutputPlugin:
    """Test InfluxDB Output Plugin communication and data handling"""

    @patch('plugins.outputs.influxdb_output.InfluxDBClient')
    def test_successful_initialization(self, mock_client_class):
        """Test successful InfluxDB client initialization"""
        mock_client = Mock()
        mock_client.ping.return_value = True
        mock_client.get_list_database.return_value = [{"name": "test_db"}]
        mock_client_class.return_value = mock_client

        plugin = InfluxDBOutputPlugin("localhost", 8086, "test_db")

        # Verify client creation
        mock_client_class.assert_called_once_with(
            host="localhost",
            port=8086,
            username=None,
            password=None,
            database="test_db",
            ssl=False,
            verify_ssl=True,
            timeout=5
        )

        # Verify connection test
        mock_client.ping.assert_called_once()
        mock_client.get_list_database.assert_called_once()

        assert plugin.connected is True

    @patch('plugins.outputs.influxdb_output.InfluxDBClient')
    def test_database_creation(self, mock_client_class):
        """Test automatic database creation"""
        mock_client = Mock()
        mock_client.ping.return_value = True
        mock_client.get_list_database.return_value = [{"name": "other_db"}]  # Database doesn't exist
        mock_client_class.return_value = mock_client

        plugin = InfluxDBOutputPlugin("localhost", 8086, "new_db")

        # Should create the database
        mock_client.create_database.assert_called_once_with("new_db")

    @patch('plugins.outputs.influxdb_output.InfluxDBClient')
    def test_connection_failure(self, mock_client_class):
        """Test connection failure handling"""
        mock_client = Mock()
        mock_client.ping.side_effect = Exception("Connection failed")
        mock_client_class.return_value = mock_client

        plugin = InfluxDBOutputPlugin("invalid_host", 8086, "test_db")

        assert plugin.connected is False

    @patch('plugins.outputs.influxdb_output.InfluxDBClient')
    def test_write_metrics_success(self, mock_client_class):
        """Test successful metric writing"""
        mock_client = Mock()
        mock_client.ping.return_value = True
        mock_client.get_list_database.return_value = [{"name": "test_db"}]
        mock_client.write_points.return_value = True
        mock_client_class.return_value = mock_client

        plugin = InfluxDBOutputPlugin("localhost", 8086, "test_db")

        # Create test metrics
        metrics = [
            Metric("cpu", {"host": "server1"}, {"usage": 45.2}, 1234567890),
            Metric("memory", {"host": "server1"}, {"usage": 67.8}, 1234567891)
        ]

        plugin.write(metrics)

        # Verify write_points was called
        mock_client.write_points.assert_called_once()
        call_args = mock_client.write_points.call_args

        points = call_args[0][0]
        assert len(points) == 2

        # Verify point structure
        cpu_point = points[0]
        assert cpu_point["measurement"] == "cpu"
        assert cpu_point["tags"]["host"] == "server1"
        assert cpu_point["fields"]["usage"] == 45.2
        assert cpu_point["time"] == 1234567890 * 1_000_000_000

    @patch('plugins.outputs.influxdb_output.InfluxDBClient')
    def test_data_type_validation(self, mock_client_class):
        """Test data type validation and conversion"""
        mock_client = Mock()
        mock_client.ping.return_value = True
        mock_client.get_list_database.return_value = [{"name": "test_db"}]
        mock_client.write_points.return_value = True
        mock_client_class.return_value = mock_client

        plugin = InfluxDBOutputPlugin("localhost", 8086, "test_db")

        # Create metric with various data types
        metric = Metric(
            "mixed_types",
            {"host": "server1"},
            {
                "int_val": 42,
                "float_val": 3.14,
                "str_val": "hello",
                "bool_val": True,
                "complex_val": {"nested": "data"},  # Should be converted to string
                "none_val": None  # Should be excluded
            }
        )

        plugin.write([metric])

        points = mock_client.write_points.call_args[0][0]
        fields = points[0]["fields"]

        assert fields["int_val"] == 42
        assert fields["float_val"] == 3.14
        assert fields["str_val"] == "hello"
        assert fields["bool_val"] is True
        assert isinstance(fields["complex_val"], str)
        assert "none_val" not in fields  # None values should be excluded

    @patch('plugins.outputs.influxdb_output.InfluxDBClient')
    def test_write_retry_logic(self, mock_client_class):
        """Test retry logic on write failures"""
        mock_client = Mock()
        mock_client.ping.return_value = True
        mock_client.get_list_database.return_value = [{"name": "test_db"}]

        # First two calls fail, third succeeds
        mock_client.write_points.side_effect = [
            Exception("Network error"),
            Exception("Timeout"),
            True
        ]
        mock_client_class.return_value = mock_client

        plugin = InfluxDBOutputPlugin("localhost", 8086, "test_db", retries=3)

        metric = Metric("test", {"host": "server1"}, {"value": 42})
        plugin.write([metric])

        # Should have been called 3 times (2 failures + 1 success)
        assert mock_client.write_points.call_count == 3

    @patch('plugins.outputs.influxdb_output.InfluxDBClient')
    def test_empty_metrics_handling(self, mock_client_class):
        """Test handling of empty metrics list"""
        mock_client = Mock()
        mock_client.ping.return_value = True
        mock_client.get_list_database.return_value = [{"name": "test_db"}]
        mock_client_class.return_value = mock_client

        plugin = InfluxDBOutputPlugin("localhost", 8086, "test_db")

        plugin.write([])

        # Should not call write_points for empty list
        mock_client.write_points.assert_not_called()

    @patch('plugins.outputs.influxdb_output.InfluxDBClient')
    def test_disconnected_client_handling(self, mock_client_class):
        """Test handling when client is not connected"""
        mock_client = Mock()
        mock_client.ping.side_effect = Exception("Connection failed")
        mock_client_class.return_value = mock_client

        plugin = InfluxDBOutputPlugin("localhost", 8086, "test_db")

        # Still down: nothing is sent, and the output manager is told
        metric = Metric("test", {"host": "server1"}, {"value": 42})
        with pytest.raises(Exception, match="Connection failed"):
            plugin.write([metric])
        mock_client.write_points.assert_not_called()

        # Server came up later: the same plugin connects and delivers
        mock_client.ping.side_effect = None
        mock_client.get_list_database.return_value = []
        plugin.write([metric])
        mock_client.create_database.assert_called_once_with("test_db")
        mock_client.write_points.assert_called_once()

    @patch('plugins.outputs.influxdb_output.InfluxDBClient')
    def test_failed_write_is_reported_but_rejected_data_is_dropped(self, mock_client_class):
        from influxdb.exceptions import InfluxDBClientError
        mock_client = mock_client_class.return_value
        mock_client.get_list_database.return_value = [{"name": "test_db"}]
        plugin = InfluxDBOutputPlugin("localhost", 8086, "test_db", retries=2)
        metric = Metric("test", {}, {"value": 42})

        mock_client.write_points.side_effect = InfluxDBClientError("unauthorized", 401)
        with pytest.raises(InfluxDBClientError):
            plugin.write([metric])
        assert mock_client.write_points.call_count == 2

        mock_client.write_points.reset_mock()
        mock_client.write_points.side_effect = InfluxDBClientError("field type conflict", 400)
        plugin.write([metric])
        assert mock_client.write_points.call_count == 1

    @patch('plugins.outputs.influxdb_output.InfluxDBClient')
    def test_writes_although_the_database_cannot_be_listed_or_created(self, mock_client_class):
        """As with a write-only token on InfluxDB 2.x"""
        from influxdb.exceptions import InfluxDBClientError
        mock_client = mock_client_class.return_value
        mock_client.get_list_database.return_value = []
        mock_client.create_database.side_effect = InfluxDBClientError("not implemented: CREATE DATABASE")
        InfluxDBOutputPlugin("localhost", 8086, "test_db").write([Metric("test", {}, {"value": 42})])
        mock_client.write_points.assert_called_once()

    @patch('plugins.outputs.influxdb_output.InfluxDBClient')
    def test_authentication_parameters(self, mock_client_class):
        """Test InfluxDB authentication parameters"""
        mock_client = Mock()
        mock_client.ping.return_value = True
        mock_client.get_list_database.return_value = [{"name": "test_db"}]
        mock_client_class.return_value = mock_client

        plugin = InfluxDBOutputPlugin(
            "localhost", 8086, "test_db",
            username="user", password="pass",
            ssl=True, verify_ssl=False
        )

        # Verify authentication parameters were passed
        mock_client_class.assert_called_once_with(
            host="localhost",
            port=8086,
            username="user",
            password="pass",
            database="test_db",
            ssl=True,
            verify_ssl=False,
            timeout=5
        )

    @patch('plugins.outputs.influxdb_output.InfluxDBClient')
    def test_tag_conversion_to_strings(self, mock_client_class):
        """Test that all tags are converted to strings"""
        mock_client = Mock()
        mock_client.ping.return_value = True
        mock_client.get_list_database.return_value = [{"name": "test_db"}]
        mock_client.write_points.return_value = True
        mock_client_class.return_value = mock_client

        plugin = InfluxDBOutputPlugin("localhost", 8086, "test_db")

        # Create metric with non-string tags
        metric = Metric(
            "test",
            {"host": "server1", "port": 8080, "active": True},
            {"value": 42}
        )

        plugin.write([metric])

        points = mock_client.write_points.call_args[0][0]
        tags = points[0]["tags"]

        # All tags should be strings
        assert tags["host"] == "server1"
        assert tags["port"] == "8080"
        assert tags["active"] == "True"