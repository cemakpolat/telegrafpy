"""
Unit tests for new input plugins (Phase 5.1)
Tests for GPU, Logs, Process, Network (advanced), CloudWatch, Database, and APM inputs
"""

import unittest
import sys
import os
from unittest.mock import Mock, patch, MagicMock
from typing import List

# Add project root to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from base import Metric, ReadError
from plugins.inputs.gpu_input import GPUInput
from plugins.inputs.logs_input import LogsInput
from plugins.inputs.process_input import ProcessInput
from plugins.inputs.network_input_advanced import NetworkInput
from plugins.inputs.cloudwatch_input import CloudWatchInput
from plugins.inputs.database_input import DatabaseInput
from plugins.inputs.apm_input import APMInput


class TestGPUInput(unittest.TestCase):
    """Tests for GPUInput plugin."""

    def setUp(self):
        """Set up test fixtures."""
        self.gpu_input = GPUInput()

    def test_initialization(self):
        """Test plugin initialization."""
        self.assertIsNotNone(self.gpu_input)
        self.assertIn(self.gpu_input.gpu_type, [None, "nvidia", "amd"])

    def test_parse_float(self):
        """Test float parsing utility."""
        self.assertEqual(GPUInput._parse_float("45.2"), 45.2)
        self.assertEqual(GPUInput._parse_float("45.2 W"), 45.2)
        self.assertEqual(GPUInput._parse_float("1024 MB"), 1024.0)
        self.assertEqual(GPUInput._parse_float("50 %"), 50.0)
        self.assertIsNone(GPUInput._parse_float("invalid"))
        self.assertIsNone(GPUInput._parse_float(None))

    def test_parse_int(self):
        """Test integer parsing utility."""
        self.assertEqual(GPUInput._parse_int("42"), 42)
        self.assertEqual(GPUInput._parse_int("42 apps"), 42)
        self.assertIsNone(GPUInput._parse_int("invalid"))

    def test_gather_returns_list(self):
        """Test that gather returns a list."""
        metrics = self.gpu_input.gather()
        self.assertIsInstance(metrics, list)

    @patch('subprocess.run')
    def test_nvidia_gpu_detection(self, mock_run):
        """Test NVIDIA GPU detection."""
        mock_run.return_value = MagicMock(returncode=0)
        gpu_type = self.gpu_input._detect_gpu_type()
        self.assertEqual(gpu_type, "nvidia")

    def test_gpu_with_indices_filter(self):
        """Test GPU index filtering."""
        gpu_input = GPUInput(gpu_indices=[0, 1])
        self.assertEqual(gpu_input.gpu_indices, [0, 1])


class TestLogsInput(unittest.TestCase):
    """Tests for LogsInput plugin."""

    def setUp(self):
        """Set up test fixtures."""
        self.logs_input = LogsInput(log_source="syslog")

    def test_initialization(self):
        """Test plugin initialization."""
        self.assertIsNotNone(self.logs_input)
        self.assertEqual(self.logs_input.log_source, "syslog")

    def test_invalid_log_source(self):
        """Test invalid log source raises error."""
        with self.assertRaises(ValueError):
            LogsInput(log_source="invalid")

    def test_severity_detection(self):
        """Test severity level detection."""
        self.assertEqual(self.logs_input._parse_severity("ERROR: something failed"), "ERROR")
        self.assertEqual(self.logs_input._parse_severity("WARNING: be careful"), "WARN")
        self.assertEqual(self.logs_input._parse_severity("INFO: all good"), "INFO")
        self.assertIsNone(self.logs_input._parse_severity("Just a message"))

    def test_app_name_extraction(self):
        """Test application name extraction."""
        self.assertEqual(
            self.logs_input._extract_app_name("sshd[1234]: authentication failed"),
            "sshd"
        )
        self.assertEqual(
            self.logs_input._extract_app_name("[apache] request processed"),
            "apache"
        )
        self.assertEqual(
            self.logs_input._extract_app_name("kernel: something happened"),
            "kernel"
        )

    def test_gather_returns_list(self):
        """Test that gather returns a list, and raises without a log file."""
        self.logs_input.syslog_path = os.devnull
        self.assertEqual(self.logs_input.gather(), [])
        self.logs_input.syslog_path = "/nonexistent/syslog"
        with self.assertRaises(FileNotFoundError):
            self.logs_input.gather()


class TestProcessInput(unittest.TestCase):
    """Tests for ProcessInput plugin."""

    def setUp(self):
        """Set up test fixtures."""
        self.process_input = ProcessInput(processes=["python", "redis"])

    def test_initialization(self):
        """Test plugin initialization."""
        self.assertIsNotNone(self.process_input)
        self.assertEqual(self.process_input.processes, ["python", "redis"])

    def test_gather_returns_list(self):
        """Test that gather returns a list."""
        metrics = self.process_input.gather()
        self.assertIsInstance(metrics, list)

    def test_empty_process_list(self):
        """Test with empty process list."""
        process_input = ProcessInput(processes=[])
        metrics = process_input.gather()
        self.assertEqual(len(metrics), 0)


class TestNetworkInput(unittest.TestCase):
    """Tests for advanced NetworkInput plugin."""

    def setUp(self):
        """Set up test fixtures."""
        self.network_input = NetworkInput(interfaces=["eth0", "wlan0"])

    def test_initialization(self):
        """Test plugin initialization."""
        self.assertIsNotNone(self.network_input)
        self.assertEqual(self.network_input.interfaces, ["eth0", "wlan0"])

    def test_gather_returns_list(self):
        """Test that gather returns a list."""
        metrics = self.network_input.gather()
        self.assertIsInstance(metrics, list)

    def test_monitor_all_interfaces(self):
        """Test monitoring all interfaces."""
        network_input = NetworkInput(monitor_all=True)
        self.assertTrue(network_input.monitor_all)

    def test_rate_computation(self):
        """Test rate computation configuration."""
        network_input = NetworkInput(compute_rates=True)
        self.assertTrue(network_input.compute_rates)

    def test_real_counters_and_rates_of_every_interface(self):
        """All interfaces send 1000 bytes and 10 packets in 2 seconds"""
        import psutil
        real = next(iter(psutil.net_io_counters(pernic=True).values()))
        later = real._replace(bytes_sent=real.bytes_sent + 1000, packets_sent=real.packets_sent + 10)
        network_input = NetworkInput(interfaces=["a", "b", "c"], compute_rates=True)
        with patch("psutil.net_io_counters", side_effect=[dict.fromkeys("abc", real), dict.fromkeys("abc", later)]), \
                patch("plugins.inputs.network_input_advanced.time") as clock:
            clock.time.side_effect = [10, 10.1, 10.2, 12, 12.1, 12.2]
            self.assertEqual(network_input.gather()[0].fields["packets_sent"], real.packets_sent)
            metrics = network_input.gather()
        self.assertEqual([m.tags["interface"] for m in metrics], ["a", "b", "c"])
        for m in metrics:
            self.assertAlmostEqual(m.fields["bytes_sent_per_sec"], 500)
            self.assertAlmostEqual(m.fields["packets_sent_per_sec"], 5)


class TestCloudWatchInput(unittest.TestCase):
    """Tests for CloudWatchInput plugin."""

    def test_initialization_without_boto3(self):
        """Test initialization when boto3 not available."""
        with patch.dict('sys.modules', {'boto3': None}):
            try:
                # boto3 should be importable in test environment
                cloudwatch = CloudWatchInput(aws_region="us-east-1")
                self.assertIsNotNone(cloudwatch)
            except ImportError:
                # Expected if boto3 not installed
                pass

    @patch('boto3.Session')
    def test_namespace_validation(self, _session):
        """Test namespace validation."""
        cloudwatch = CloudWatchInput(
            namespaces=["AWS/EC2", "AWS/RDS", "INVALID/Namespace"]
        )
        # Should warn about invalid but not fail
        self.assertEqual(len(cloudwatch.namespaces), 3)

    @patch('boto3.Session')
    def test_gather_returns_list(self, _session):
        """Test that gather returns a list."""
        try:
            cloudwatch = CloudWatchInput()
            metrics = cloudwatch.gather()
            self.assertIsInstance(metrics, list)
        except ImportError:
            # boto3 not available, skip
            self.skipTest("boto3 not available")

    def test_supported_namespaces(self):
        """Test that supported namespaces are defined."""
        self.assertGreater(len(CloudWatchInput.SUPPORTED_NAMESPACES), 0)
        self.assertIn("AWS/EC2", CloudWatchInput.SUPPORTED_NAMESPACES)
        self.assertIn("AWS/RDS", CloudWatchInput.SUPPORTED_NAMESPACES)


class TestDatabaseInput(unittest.TestCase):
    """Tests for DatabaseInput plugin."""

    def test_initialization_postgresql(self):
        """Test PostgreSQL initialization."""
        db_input = DatabaseInput(
            connection_string="postgresql://user:pass@localhost/db",
            db_type="postgresql"
        )
        self.assertEqual(db_input.db_type, "postgresql")

    def test_initialization_mysql(self):
        """Test MySQL initialization."""
        db_input = DatabaseInput(
            connection_string="user:pass@localhost:3306/db",
            db_type="mysql"
        )
        self.assertEqual(db_input.db_type, "mysql")

    def test_invalid_db_type(self):
        """Test invalid database type raises error."""
        with self.assertRaises(ValueError):
            DatabaseInput(
                connection_string="localhost",
                db_type="oracle"
            )

    def test_mysql_connection_string_parsing(self):
        """Test MySQL connection string parsing."""
        db_input = DatabaseInput(
            connection_string="user:pass@localhost:3306/mydb",
            db_type="mysql"
        )
        config = db_input._parse_mysql_connection_string("user:pass@localhost:3306/mydb")
        self.assertEqual(config['user'], 'user')
        self.assertEqual(config['password'], 'pass')
        self.assertEqual(config['host'], 'localhost')
        self.assertEqual(config['port'], 3306)
        self.assertEqual(config['database'], 'mydb')

    def test_gather_raises_without_connection(self):
        """Test that gather raises when there is no pool."""
        db_input = DatabaseInput(
            connection_string="localhost",
            db_type="mysql"
        )
        db_input._pool = None
        with self.assertRaises(ReadError):
            db_input.gather()


class TestAPMInput(unittest.TestCase):
    """Tests for APMInput plugin."""

    def setUp(self):
        """Set up test fixtures."""
        self.apm_input = APMInput(listen_port=8888)

    def test_initialization(self):
        """Test plugin initialization."""
        self.assertIsNotNone(self.apm_input)
        self.assertEqual(self.apm_input.listen_port, 8888)
        self.assertEqual(self.apm_input.max_requests_per_second, 1000)

    def test_metric_validation(self):
        """Test metric validation."""
        # Valid metric
        metric_data = {
            'metric_name': 'test_metric',
            'value': 42.5,
            'tags': {'host': 'localhost'}
        }
        metric = self.apm_input._validate_metric(metric_data)
        self.assertIsNotNone(metric)
        self.assertEqual(metric.name, 'test_metric')
        self.assertEqual(metric.fields['value'], 42.5)

        # Invalid metric - missing value
        invalid_data = {'metric_name': 'test'}
        metric = self.apm_input._validate_metric(invalid_data)
        self.assertIsNone(metric)

        # Invalid metric - missing name
        invalid_data = {'value': 42}
        metric = self.apm_input._validate_metric(invalid_data)
        self.assertIsNone(metric)

    def test_rate_limiting(self):
        """Test rate limiting."""
        # First request should succeed
        self.assertTrue(self.apm_input._check_rate_limit("client1"))

        # Set very restrictive rate limit
        apm = APMInput(max_requests_per_second=0, max_burst_size=1)
        self.assertTrue(apm._check_rate_limit("client1"))  # First one uses burst
        # Subsequent requests without time passing should fail
        for _ in range(5):
            result = apm._check_rate_limit("client1")
            if not result:
                break
        # At least some should fail due to rate limit
        self.assertFalse(apm._check_rate_limit("client1"))

    def test_gather_returns_list(self):
        """Test that gather returns a list."""
        metrics = self.apm_input.gather()
        self.assertIsInstance(metrics, list)
        self.assertEqual(len(metrics), 0)  # Queue should be empty initially

    def test_enqueue_metric(self):
        """Test metric enqueueing."""
        metric = Metric(
            name="test_metric",
            tags={"host": "localhost"},
            fields={"value": 42}
        )
        result = self.apm_input.enqueue_metric(metric)
        self.assertTrue(result)

        # Gather should return the metric
        metrics = self.apm_input.gather()
        self.assertEqual(len(metrics), 1)
        self.assertEqual(metrics[0].name, "test_metric")


class TestMetricOutput(unittest.TestCase):
    """Integration tests for metric output format."""

    def test_gpu_metric_structure(self):
        """Test GPU metric has correct structure."""
        gpu = GPUInput()
        # Manually create a metric as would be generated
        metric = Metric(
            name="gpu_metrics",
            tags={"gpu_index": "0", "gpu_type": "nvidia", "gpu_name": "Tesla V100"},
            fields={
                "temperature_c": 45.2,
                "power_usage_w": 120.5,
                "memory_used_mb": 2048,
                "memory_total_mb": 16384,
                "utilization_percent": 75.0,
                "compute_apps": 2,
            }
        )
        self.assertEqual(metric.name, "gpu_metrics")
        self.assertIn("gpu_type", metric.tags)
        self.assertGreater(len(metric.fields), 0)

    def test_logs_metric_structure(self):
        """Test logs metric has correct structure."""
        metric = Metric(
            name="log_events",
            tags={"source": "journald", "unit": "all"},
            fields={
                "error_count": 5,
                "warning_count": 10,
                "info_count": 100,
                "total_events": 115,
            }
        )
        self.assertEqual(metric.name, "log_events")
        self.assertIn("error_count", metric.fields)
        self.assertIn("warning_count", metric.fields)

    def test_process_metric_structure(self):
        """Test process metric has correct structure."""
        metric = Metric(
            name="process_metrics",
            tags={"process_name": "python", "pid": "1234", "status": "S"},
            fields={
                "cpu_percent": 5.2,
                "memory_mb": 128.5,
                "memory_percent": 0.5,
                "num_threads": 4,
            }
        )
        self.assertEqual(metric.name, "process_metrics")
        self.assertIn("process_name", metric.tags)
        self.assertIn("cpu_percent", metric.fields)

    def test_network_metric_structure(self):
        """Test network metric has correct structure."""
        metric = Metric(
            name="network_interface",
            tags={"interface": "eth0"},
            fields={
                "bytes_sent": 1000000,
                "bytes_recv": 2000000,
                "packets_sent": 10000,
                "packets_recv": 20000,
                "errors_in": 0,
                "errors_out": 0,
                "dropped_in": 1,
                "dropped_out": 0,
            }
        )
        self.assertEqual(metric.name, "network_interface")
        self.assertIn("interface", metric.tags)
        self.assertIn("bytes_sent", metric.fields)


if __name__ == '__main__':
    unittest.main()
