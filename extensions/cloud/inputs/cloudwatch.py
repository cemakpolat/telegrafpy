"""
AWS CloudWatch Input Plugin for TelegrafPy
Collects metrics from AWS CloudWatch
"""

import logging
import time
from typing import List, Dict, Any, Optional
from datetime import datetime, timedelta

from base import Metric, read_result
from ..base import CloudInput, CloudMetric, MetricAggregationType
from ..providers.aws import AWSCloudProvider

try:
    import boto3
    AWS_AVAILABLE = True
except ImportError:
    AWS_AVAILABLE = False


class CloudWatchInput(CloudInput):
    """
    AWS CloudWatch input plugin

    Collects metrics from AWS CloudWatch for various AWS services
    """

    def __init__(self,
                 region: str = "us-east-1",
                 access_key_id: Optional[str] = None,
                 secret_access_key: Optional[str] = None,
                 session_token: Optional[str] = None,
                 profile_name: Optional[str] = None,
                 metrics: List[Dict[str, Any]] = None,
                 collection_interval: int = 300,
                 period: int = 300,
                 delay: int = 300,
                 auto_discover_resources: bool = False,
                 resource_types: List[str] = None,
                 timeout: float = 30.0,
                 retry_attempts: int = 3,
                 resource_discovery_ttl: int = 3600,
                 **kwargs):
        """
        Initialize CloudWatch input plugin

        Args:
            region: AWS region
            access_key_id: AWS access key ID
            secret_access_key: AWS secret access key
            session_token: AWS session token
            profile_name: AWS profile name
            metrics: List of metric configurations
            collection_interval: How often to collect metrics (seconds)
            period: CloudWatch metric period (seconds)
            delay: Delay before collecting metrics (to ensure data availability)
            auto_discover_resources: Automatically discover AWS resources
            resource_types: Resource types to discover (if auto_discover is True)
            timeout: Provider request timeout (seconds)
            retry_attempts: Provider retry attempts
            resource_discovery_ttl: How long discovered resources are cached (seconds)
            **kwargs: agent-level keys (interval, namepass, ...), applied by the agent
        """
        if not AWS_AVAILABLE:
            raise ImportError("AWS dependencies not available. Install: pip install boto3")

        # Create AWS provider
        aws_provider = AWSCloudProvider(
            region=region,
            access_key_id=access_key_id,
            secret_access_key=secret_access_key,
            session_token=session_token,
            profile_name=profile_name,
            timeout=timeout,
            retry_attempts=retry_attempts,
        )

        # Default metrics configuration
        default_metrics = [
            {
                'namespace': 'AWS/EC2',
                'metric_name': 'CPUUtilization',
                'dimensions': {},
                'statistics': ['Average', 'Maximum']
            },
            {
                'namespace': 'AWS/EC2',
                'metric_name': 'NetworkIn',
                'dimensions': {},
                'statistics': ['Sum']
            }
        ]

        metrics_config = metrics or default_metrics

        super().__init__(
            cloud_provider=aws_provider,
            metrics_config=metrics_config,
            collection_interval=collection_interval,
        )

        self.period = period
        self.delay = delay
        self.auto_discover_resources = auto_discover_resources
        self.resource_types = resource_types or ['ec2', 'rds', 'lambda']

        # Resource discovery cache
        self._discovered_resources: Dict[str, List[Dict[str, Any]]] = {}
        self._last_discovery = 0
        self._discovery_ttl = resource_discovery_ttl

        logging.info(f"CloudWatch input initialized: {len(metrics_config)} metrics, region {region}")

    def collect_cloud_metrics(self) -> List[CloudMetric]:
        """Collect metrics from CloudWatch"""
        cloud_metrics, errors = [], []

        # Auto-discover resources if enabled
        if self.auto_discover_resources:
            self._update_metrics_from_discovery()

        # Calculate time range for metric collection
        end_time = time.time() - self.delay  # Account for CloudWatch delay
        start_time = end_time - self.period

        for metric_config in self.metrics_config:
            try:
                metrics = self._collect_metric(metric_config, start_time, end_time)
                cloud_metrics.extend(metrics)
            except Exception as e:
                logging.error(f"Error collecting metric {metric_config.get('metric_name', 'unknown')}: {e}")
                cloud_metrics.extend(getattr(e, "metrics", []))
                errors.append(str(e) or repr(e))

        logging.debug(f"Collected {len(cloud_metrics)} CloudWatch metrics")
        return read_result(cloud_metrics, errors)

    def _collect_metric(self, metric_config: Dict[str, Any], start_time: float, end_time: float) -> List[CloudMetric]:
        """Collect a specific metric"""
        namespace = metric_config['namespace']
        metric_name = metric_config['metric_name']
        dimensions = metric_config.get('dimensions', {})
        statistics = metric_config.get('statistics', ['Average'])

        cloud_metrics, errors = [], []

        # If dimensions are empty, discover resources to get specific dimensions
        if not dimensions and self.auto_discover_resources:
            dimensions_list = self._get_dimensions_for_namespace(namespace)
        else:
            dimensions_list = [dimensions] if dimensions else [{}]

        for dims in dimensions_list:
            for stat in statistics:
                try:
                    # Map statistic to aggregation type
                    aggregation = self._map_statistic_to_aggregation(stat)

                    # Get metric data
                    metrics = self.cloud_provider.get_metric_data(
                        metric_name=metric_name,
                        namespace=namespace,
                        dimensions=dims,
                        start_time=start_time,
                        end_time=end_time,
                        aggregation=aggregation,
                        period=self.period
                    )

                    cloud_metrics.extend(metrics)

                except Exception as e:
                    errors.append(f"{namespace}/{metric_name}: {e}")

        return read_result(cloud_metrics, errors)

    def _get_dimensions_for_namespace(self, namespace: str) -> List[Dict[str, str]]:
        """Get dimensions for a namespace based on discovered resources"""
        dimensions_list = []

        if namespace == 'AWS/EC2':
            resources = self._get_discovered_resources('ec2')
            for resource in resources:
                dimensions_list.append({'InstanceId': resource['resource_id']})

        elif namespace == 'AWS/RDS':
            resources = self._get_discovered_resources('rds')
            for resource in resources:
                dimensions_list.append({'DBInstanceIdentifier': resource['resource_id']})

        elif namespace == 'AWS/Lambda':
            resources = self._get_discovered_resources('lambda')
            for resource in resources:
                dimensions_list.append({'FunctionName': resource['resource_id']})

        return dimensions_list or [{}]

    def _get_discovered_resources(self, resource_type: str) -> List[Dict[str, Any]]:
        """Get discovered resources, refreshing if necessary"""
        current_time = time.time()

        if (resource_type not in self._discovered_resources or
            current_time - self._last_discovery > self._discovery_ttl):
            self._discover_resources()

        return self._discovered_resources.get(resource_type, [])

    def _discover_resources(self):
        """Discover AWS resources"""
        try:
            for resource_type in self.resource_types:
                resources = self.cloud_provider.list_resources(resource_type)
                self._discovered_resources[resource_type] = resources
                logging.debug(f"Discovered {len(resources)} {resource_type} resources")

            self._last_discovery = time.time()

        except Exception as e:
            logging.error(f"Error discovering resources: {e}")

    def _update_metrics_from_discovery(self):
        """Update metrics configuration based on discovered resources"""
        # This would dynamically update metrics_config based on discovered resources
        # For now, we use the discovery in _get_dimensions_for_namespace
        pass

    def _map_statistic_to_aggregation(self, statistic: str) -> MetricAggregationType:
        """Map CloudWatch statistic to aggregation type"""
        stat_map = {
            'Average': MetricAggregationType.AVERAGE,
            'Minimum': MetricAggregationType.MINIMUM,
            'Maximum': MetricAggregationType.MAXIMUM,
            'Sum': MetricAggregationType.SUM,
            'SampleCount': MetricAggregationType.SAMPLE_COUNT
        }
        return stat_map.get(statistic, MetricAggregationType.AVERAGE)

    def get_plugin_info(self) -> Dict[str, Any]:
        """Get plugin information"""
        base_info = self.get_collection_statistics()

        plugin_info = {
            'plugin_type': 'cloudwatch_input',
            'period': self.period,
            'delay': self.delay,
            'auto_discover_resources': self.auto_discover_resources,
            'resource_types': self.resource_types,
            'discovered_resources': {
                resource_type: len(resources)
                for resource_type, resources in self._discovered_resources.items()
            }
        }

        return {**base_info, **plugin_info}

    @classmethod
    def create_from_config(cls, config: Dict[str, Any]) -> 'CloudWatchInput':
        """Create plugin instance from configuration"""
        return cls(**config)


# Predefined metric configurations for common AWS services
EC2_METRICS = [
    {
        'namespace': 'AWS/EC2',
        'metric_name': 'CPUUtilization',
        'dimensions': {},
        'statistics': ['Average', 'Maximum']
    },
    {
        'namespace': 'AWS/EC2',
        'metric_name': 'NetworkIn',
        'dimensions': {},
        'statistics': ['Sum']
    },
    {
        'namespace': 'AWS/EC2',
        'metric_name': 'NetworkOut',
        'dimensions': {},
        'statistics': ['Sum']
    },
    {
        'namespace': 'AWS/EC2',
        'metric_name': 'DiskReadBytes',
        'dimensions': {},
        'statistics': ['Sum']
    },
    {
        'namespace': 'AWS/EC2',
        'metric_name': 'DiskWriteBytes',
        'dimensions': {},
        'statistics': ['Sum']
    }
]

RDS_METRICS = [
    {
        'namespace': 'AWS/RDS',
        'metric_name': 'CPUUtilization',
        'dimensions': {},
        'statistics': ['Average', 'Maximum']
    },
    {
        'namespace': 'AWS/RDS',
        'metric_name': 'DatabaseConnections',
        'dimensions': {},
        'statistics': ['Average']
    },
    {
        'namespace': 'AWS/RDS',
        'metric_name': 'FreeableMemory',
        'dimensions': {},
        'statistics': ['Average']
    }
]

LAMBDA_METRICS = [
    {
        'namespace': 'AWS/Lambda',
        'metric_name': 'Invocations',
        'dimensions': {},
        'statistics': ['Sum']
    },
    {
        'namespace': 'AWS/Lambda',
        'metric_name': 'Duration',
        'dimensions': {},
        'statistics': ['Average', 'Maximum']
    },
    {
        'namespace': 'AWS/Lambda',
        'metric_name': 'Errors',
        'dimensions': {},
        'statistics': ['Sum']
    }
]