# plugins/inputs/cloudwatch_input.py
"""
AWS CloudWatch Metrics Input Plugin
Collects metrics from AWS CloudWatch for EC2, RDS, Lambda, and other services
"""

import logging
import threading
from typing import Optional, List, Dict, Any
from base import Metric, InputPlugin

logger = logging.getLogger(__name__)


class CloudWatchInput(InputPlugin):
    """
    AWS CloudWatch metrics collection plugin.

    Features:
    - Support for multiple AWS namespaces (EC2, RDS, Lambda, etc.)
    - Authentication via boto3 (IAM roles, env vars, profiles)
    - Dimension-based metric filtering
    - Pagination support for large metric sets
    - Custom metric dimension mapping to tags
    - Thread-safe operation
    """

    # Supported AWS service namespaces
    SUPPORTED_NAMESPACES = [
        "AWS/EC2",
        "AWS/RDS",
        "AWS/Lambda",
        "AWS/ECS",
        "AWS/ELB",
        "AWS/ALB",
        "AWS/AppStream",
        "AWS/Backup",
        "AWS/CloudFront",
        "AWS/DocumentDB",
        "AWS/DynamoDB",
        "AWS/ElastiCache",
        "AWS/ElasticSearch",
        "AWS/EMR",
        "AWS/Kinesis",
        "AWS/CloudWatch",
        "AWS/SNS",
        "AWS/SQS",
    ]

    def __init__(self,
                 aws_region: str = "us-east-1",
                 aws_profile: Optional[str] = None,
                 namespaces: Optional[List[str]] = None,
                 dimensions: Optional[Dict[str, str]] = None,
                 period: int = 300,
                 stat_names: Optional[List[str]] = None,
                 cache_ttl: int = 300,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        """
        Initialize CloudWatch input plugin.

        Args:
            aws_region: AWS region (e.g., "us-east-1")
            aws_profile: AWS profile name (uses default if None)
            namespaces: List of CloudWatch namespaces to query
            dimensions: Dictionary of dimensions to filter metrics
            period: Period for statistics in seconds (default 300)
            stat_names: List of statistics to retrieve (Average, Sum, Maximum, Minimum, SampleCount)
            cache_ttl: Cache TTL for metrics in seconds
            namespace: Optional namespace for metrics
            namedrop: Optional name drop filter
            fielddrop: Optional field drop filter
            fieldpass: Optional field pass filter
        """
        self.aws_region = aws_region
        self.aws_profile = aws_profile
        self.namespaces = namespaces or ["AWS/EC2"]
        self.dimensions = dimensions or {}
        self.period = period
        self.stat_names = stat_names or ["Average", "Sum", "Maximum", "Minimum"]
        self.cache_ttl = cache_ttl
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        self._lock = threading.RLock()
        self._client = None
        self._last_metrics_time = 0
        self._cached_metrics: List[Metric] = []

        # Validate namespaces
        invalid_ns = [ns for ns in self.namespaces if ns not in self.SUPPORTED_NAMESPACES]
        if invalid_ns:
            logger.warning(f"Unsupported namespaces will be skipped: {invalid_ns}")

        # Initialize boto3 client
        self._initialize_client()

    def _initialize_client(self) -> None:
        """Initialize AWS CloudWatch client."""
        try:
            import boto3
            from botocore.exceptions import BotoCoreError, ClientError

            try:
                if self.aws_profile:
                    session = boto3.Session(profile_name=self.aws_profile, region_name=self.aws_region)
                else:
                    session = boto3.Session(region_name=self.aws_region)

                # No connectivity probe here: missing credentials or an unreachable
                # endpoint are logged by gather() instead of killing the input at startup.
                self._client = session.client('cloudwatch')
                logger.info(f"CloudWatchInput initialized for region {self.aws_region}")

            except (BotoCoreError, ClientError) as e:
                logger.error(f"Failed to initialize CloudWatch client: {e}")
                raise

        except ImportError:
            logger.error("boto3 not installed. Install with: pip install boto3")
            raise

    def _list_metrics(self) -> List[Dict[str, Any]]:
        """List available metrics from CloudWatch."""
        metrics = []

        if not self._client:
            return metrics

        try:
            for namespace in self.namespaces:
                if namespace not in self.SUPPORTED_NAMESPACES:
                    continue

                paginator = self._client.get_paginator('list_metrics')
                page_iterator = paginator.paginate(
                    Namespace=namespace,
                    Dimensions=[
                        {'Name': k, 'Value': v}
                        for k, v in self.dimensions.items()
                    ] if self.dimensions else [],
                )

                for page in page_iterator:
                    metrics.extend(page.get('Metrics', []))

        except Exception as e:
            logger.error(f"Error listing CloudWatch metrics: {e}")

        return metrics

    def _get_metric_statistics(self, namespace: str, metric_name: str,
                              dimensions: List[Dict[str, str]]) -> List[Metric]:
        """Get statistics for a specific metric."""
        metrics = []

        if not self._client:
            return metrics

        try:
            import datetime

            end_time = datetime.datetime.utcnow()
            start_time = end_time - datetime.timedelta(seconds=self.period)

            response = self._client.get_metric_statistics(
                Namespace=namespace,
                MetricName=metric_name,
                Dimensions=dimensions,
                StartTime=start_time,
                EndTime=end_time,
                Period=self.period,
                Statistics=self.stat_names,
            )

            datapoints = response.get('Datapoints', [])
            if datapoints:
                # Use the latest datapoint
                latest = sorted(datapoints, key=lambda x: x['Timestamp'])[-1]

                # Build tags from dimensions
                tags = {"namespace": namespace, "metric_name": metric_name}
                for dim in dimensions:
                    tags[dim.get('Name', '').lower()] = dim.get('Value', '')

                # Extract statistics as fields
                fields = {}
                for stat in self.stat_names:
                    if stat in latest:
                        field_name = stat.lower().replace(' ', '_')
                        fields[field_name] = latest[stat]

                if fields:
                    metric = Metric(
                        name="cloudwatch_metrics",
                        tags=tags,
                        fields=fields,
                    )
                    metrics.append(metric)

        except Exception as e:
            logger.error(f"Error getting metrics for {namespace}/{metric_name}: {e}")

        return metrics

    def gather(self) -> List[Metric]:
        """Gather CloudWatch metrics."""
        with self._lock:
            if not self._client:
                return []

            import time

            # Check cache
            current_time = time.time()
            if self._cached_metrics and (current_time - self._last_metrics_time) < self.cache_ttl:
                return self._cached_metrics

            metrics = []

            try:
                # List available metrics
                available_metrics = self._list_metrics()

                # Get statistics for each metric
                for metric_info in available_metrics[:100]:  # Limit to prevent API throttling
                    namespace = metric_info.get('Namespace')
                    metric_name = metric_info.get('MetricName')
                    dimensions = metric_info.get('Dimensions', [])

                    if namespace and metric_name:
                        metric_stats = self._get_metric_statistics(namespace, metric_name, dimensions)
                        metrics.extend(metric_stats)

                # Update cache
                self._cached_metrics = metrics
                self._last_metrics_time = current_time

            except Exception as e:
                logger.error(f"Error gathering CloudWatch metrics: {e}")
                # Return cached metrics on error if available
                if self._cached_metrics:
                    return self._cached_metrics

            return metrics
