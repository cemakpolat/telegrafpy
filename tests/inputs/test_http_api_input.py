"""
Tests for HTTP API Input Plugin
"""

import pytest
import requests
from unittest.mock import Mock, patch
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../'))

from plugins.inputs.http_api_input import Http_apiInputPlugin as HTTPAPIInputPlugin


class TestHTTPAPIInputPlugin:
    """Test HTTP API Input Plugin communication and error handling"""

    def test_initialization(self):
        """Test HTTP API plugin initialization"""
        plugin = HTTPAPIInputPlugin("http://test.com/api", interval=10, timeout=5)

        assert plugin.url == "http://test.com/api"
        assert plugin.interval == 10
        assert plugin.timeout == 5
        assert plugin.headers["Content-Type"] == "application/json"

    def test_initialization_with_auth(self):
        """Test HTTP API plugin initialization with authentication"""
        plugin = HTTPAPIInputPlugin(
            "http://test.com/api",
            auth=["user", "pass"],
            headers={"Custom-Header": "value"}
        )

        assert plugin.auth == ("user", "pass")
        assert plugin.headers["Custom-Header"] == "value"

    @patch('plugins.inputs.http_api_input.requests.get')
    def test_successful_json_response(self, mock_get):
        """Test successful JSON response handling"""
        plugin = HTTPAPIInputPlugin("http://test.com/api")

        # Mock successful response
        mock_response = Mock()
        mock_response.json.return_value = {"temperature": 22.5, "humidity": 65}
        mock_response.headers = {"content-type": "application/json"}
        mock_response.status_code = 200
        mock_get.return_value = mock_response

        metrics = plugin.gather()

        # Verify request was made correctly
        mock_get.assert_called_once_with(
            "http://test.com/api",
            timeout=10,
            headers=plugin.headers,
            auth=None
        )

        # Verify metric creation
        assert len(metrics) == 1
        metric = metrics[0]
        assert metric.name == "http_api"
        assert metric.fields["temperature"] == 22.5
        assert metric.fields["humidity"] == 65
        assert metric.tags["status_code"] == "200"

    @patch('plugins.inputs.http_api_input.requests.get')
    def test_plain_text_response(self, mock_get):
        """Test plain text response handling"""
        plugin = HTTPAPIInputPlugin("http://test.com/api")

        mock_response = Mock()
        mock_response.text.strip.return_value = "sensor_value_42.5"
        mock_response.headers = {"content-type": "text/plain"}
        mock_response.status_code = 200
        mock_get.return_value = mock_response

        metrics = plugin.gather()

        assert len(metrics) == 1
        assert metrics[0].fields["value"] == "sensor_value_42.5"

    @patch('plugins.inputs.http_api_input.requests.get')
    def test_array_response_handling(self, mock_get):
        """Test handling of JSON array responses"""
        plugin = HTTPAPIInputPlugin("http://test.com/api")

        mock_response = Mock()
        mock_response.json.return_value = [
            {"sensor": "temp01", "value": 23.5},
            {"sensor": "temp02", "value": 24.1}
        ]
        mock_response.headers = {"content-type": "application/json"}
        mock_response.status_code = 200
        mock_get.return_value = mock_response

        metrics = plugin.gather()

        assert len(metrics) == 2
        assert metrics[0].fields["sensor"] == "temp01"
        assert metrics[0].tags["index"] == "0"
        assert metrics[1].fields["sensor"] == "temp02"
        assert metrics[1].tags["index"] == "1"

    @patch('plugins.inputs.http_api_input.requests.get')
    def test_connection_timeout(self, mock_get):
        """Test connection timeout handling"""
        plugin = HTTPAPIInputPlugin("http://test.com/api", timeout=1)

        mock_get.side_effect = requests.exceptions.Timeout("Connection timed out")

        with pytest.raises(requests.exceptions.Timeout):
            plugin.gather()

    @patch('plugins.inputs.http_api_input.requests.get')
    def test_connection_error(self, mock_get):
        """Test connection error handling"""
        plugin = HTTPAPIInputPlugin("http://test.com/api")

        mock_get.side_effect = requests.exceptions.ConnectionError("Connection refused")

        with pytest.raises(requests.exceptions.ConnectionError):
            plugin.gather()

    @patch('plugins.inputs.http_api_input.requests.get')
    def test_http_error_handling(self, mock_get):
        """Test HTTP error status handling"""
        plugin = HTTPAPIInputPlugin("http://test.com/api")

        mock_response = Mock()
        mock_response.raise_for_status.side_effect = requests.exceptions.HTTPError("404 Not Found")
        mock_get.return_value = mock_response

        with pytest.raises(requests.exceptions.HTTPError):
            plugin.gather()

    @patch('plugins.inputs.http_api_input.requests.get')
    def test_invalid_json_fallback(self, mock_get):
        """Test fallback when JSON parsing fails"""
        plugin = HTTPAPIInputPlugin("http://test.com/api")

        mock_response = Mock()
        mock_response.json.side_effect = ValueError("Invalid JSON")
        mock_response.text = "invalid json response"
        mock_response.headers = {"content-type": "application/json"}
        mock_response.status_code = 200
        mock_get.return_value = mock_response

        metrics = plugin.gather()

        assert len(metrics) == 1
        assert metrics[0].fields["value"] == "invalid json response"

    @patch('plugins.inputs.http_api_input.requests.get')
    def test_authentication_headers(self, mock_get):
        """Test that authentication is properly passed"""
        plugin = HTTPAPIInputPlugin(
            "http://test.com/api",
            auth=["username", "password"],
            headers={"Authorization": "Bearer token123"}
        )

        mock_response = Mock()
        mock_response.json.return_value = {"status": "ok"}
        mock_response.headers = {"content-type": "application/json"}
        mock_response.status_code = 200
        mock_get.return_value = mock_response

        plugin.gather()

        # Verify auth and headers were passed
        call_kwargs = mock_get.call_args[1]
        assert call_kwargs["auth"] == ("username", "password")
        assert call_kwargs["headers"]["Authorization"] == "Bearer token123"

    @patch('plugins.inputs.http_api_input.requests.get')
    def test_various_content_types(self, mock_get):
        """Test handling of various content types"""
        plugin = HTTPAPIInputPlugin("http://test.com/api")

        # Test XML content type (should fall back to text)
        mock_response = Mock()
        mock_response.json.side_effect = ValueError("Not JSON")
        mock_response.text = "<xml>data</xml>"
        mock_response.headers = {"content-type": "application/xml"}
        mock_response.status_code = 200
        mock_get.return_value = mock_response

        metrics = plugin.gather()

        assert len(metrics) == 1
        assert metrics[0].fields["value"] == "<xml>data</xml>"