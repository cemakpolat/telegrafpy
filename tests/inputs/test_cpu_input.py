import unittest
import psutil
from plugins.inputs.cpu_input import CPUInputPlugin
from base import Metric

class TestCPUInputPlugin(unittest.TestCase):
    def test_gather(self):
        plugin = CPUInputPlugin(interval=1)
        metrics = plugin.gather()

        # Check that metrics are returned
        self.assertIsInstance(metrics, list)
        self.assertGreater(len(metrics), 0)

        # Check the structure of the first metric
        metric = metrics[0]
        self.assertIsInstance(metric, Metric)
        self.assertEqual(metric.name, "cpu")
        self.assertIn("usage_percent", metric.fields)
        self.assertIn("cpu_count", metric.fields)