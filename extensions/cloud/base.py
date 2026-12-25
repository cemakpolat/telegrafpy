"""
Cloud Provider Base Classes for TelegrafPy
Provides foundation for cloud service integrations
"""

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import List, Dict, Any, Optional, Union
from enum import Enum

from base import InputPlugin, Metric


class CloudProviderType(Enum):
    """Supported cloud providers"""
    AWS = "aws"
    AZURE = "azure"
    GCP = "gcp"
    ALIBABA = "alibaba"
    ORACLE = "oracle"


class MetricAggregationType(Enum):
    """Cloud metric aggregation types"""
    AVERAGE = "average"
    MINIMUM = "minimum"
    MAXIMUM = "maximum"
    SUM = "sum"
    COUNT = "count"
    SAMPLE_COUNT = "sample_count"


@dataclass
class CloudMetric:
    """
    Represents a cloud provider metric
    """
    name: str
    namespace: str
    dimensions: Dict[str, str]
    timestamp: float
    value: Union[float, int]
    unit: str
    aggregation_type: MetricAggregationType
    provider: CloudProviderType
    resource_id: Optional[str] = None
    region: Optional[str] = None

    def to_telegraf_metric(self, measurement_name: Optional[str] = None) -> Metric:
        """Convert to TelegrafPy Metric format"""
        # Create tags from dimensions and metadata
        tags = dict(self.dimensions)
        tags['cloud_provider'] = self.provider.value
        tags['namespace'] = self.namespace
        tags['aggregation'] = self.aggregation_type.value

        if self.region:
            tags['region'] = self.region
        if self.resource_id:
            tags['resource_id'] = self.resource_id

        # Create fields
        fields = {
            'value': float(self.value),
            'unit': self.unit
        }

        # Use provided measurement name or derive from metric name
        metric_name = measurement_name or f"cloud_{self.name.lower()}"

        return Metric(
            name=metric_name,
            tags=tags,
            fields=fields,
            timestamp=int(self.timestamp)
        )


class CloudProvider(ABC):
    """
    Base class for cloud provider integrations

    Provides common interface for different cloud providers
    """

    def __init__(self,
                 provider_type: CloudProviderType,
                 region: str,
                 credentials: Optional[Dict[str, Any]] = None,
                 timeout: float = 30.0,
                 retry_attempts: int = 3):
        """
        Initialize cloud provider

        Args:
            provider_type: Type of cloud provider
            region: Cloud provider region
            credentials: Provider-specific credentials
            timeout: Request timeout in seconds
            retry_attempts: Number of retry attempts
        """
        self.provider_type = provider_type
        self.region = region
        self.credentials = credentials or {}
        self.timeout = timeout
        self.retry_attempts = retry_attempts

        # Provider state
        self._client = None
        self._authenticated = False

        logging.info(f"Cloud provider {provider_type.value} initialized for region {region}")

    @abstractmethod
    def authenticate(self) -> bool:
        """Authenticate with the cloud provider"""
        pass

    @abstractmethod
    def list_metrics(self, namespace: str, **kwargs) -> List[str]:
        """List available metrics in a namespace"""
        pass

    @abstractmethod
    def get_metric_data(self,
                       metric_name: str,
                       namespace: str,
                       dimensions: Dict[str, str],
                       start_time: float,
                       end_time: float,
                       aggregation: MetricAggregationType = MetricAggregationType.AVERAGE,
                       period: int = 300) -> List[CloudMetric]:
        """Get metric data for specified time range"""
        pass

    @abstractmethod
    def list_resources(self, resource_type: str, **kwargs) -> List[Dict[str, Any]]:
        """List cloud resources of specified type"""
        pass

    def is_authenticated(self) -> bool:
        """Check if provider is authenticated"""
        return self._authenticated

    def get_provider_info(self) -> Dict[str, Any]:
        """Get provider information"""
        return {
            'provider_type': self.provider_type.value,
            'region': self.region,
            'authenticated': self._authenticated,
            'timeout': self.timeout,
            'retry_attempts': self.retry_attempts
        }


class CloudInput(InputPlugin, ABC):
    """
    Base class for cloud provider input plugins

    Extends Input plugin to work with cloud providers
    """

    def __init__(self,
                 cloud_provider: CloudProvider,
                 metrics_config: List[Dict[str, Any]],
                 collection_interval: int = 300,
                 max_metrics_per_request: int = 100,
                 **kwargs):
        """
        Initialize cloud input plugin

        Args:
            cloud_provider: Cloud provider instance
            metrics_config: List of metrics to collect
            collection_interval: How often to collect metrics (seconds)
            max_metrics_per_request: Maximum metrics per API request
        """
        self.cloud_provider = cloud_provider
        self.metrics_config = metrics_config
        self.collection_interval = collection_interval
        self.interval = collection_interval  # the agent polls gather() at this rate
        self.max_metrics_per_request = max_metrics_per_request

        # Collection state
        self._last_collection = 0
        self._total_metrics_collected = 0
        self._failed_collections = 0

        logging.info(f"Cloud input initialized: {len(metrics_config)} metrics configured")

    def should_collect(self) -> bool:
        """Check if it's time to collect metrics"""
        current_time = time.time()
        return (current_time - self._last_collection) >= self.collection_interval

    @abstractmethod
    def collect_cloud_metrics(self) -> List[CloudMetric]:
        """Collect metrics from cloud provider"""
        pass

    def gather(self) -> List[Metric]:
        """InputPlugin interface: the agent calls this every `interval` seconds"""
        return self.collect()

    def collect(self) -> List[Metric]:
        """Collect metrics; returns [] (and logs why) when the provider is unreachable"""
        try:
            # Ensure provider is authenticated
            if not self.cloud_provider.is_authenticated():
                if not self.cloud_provider.authenticate():
                    self._failed_collections += 1
                    logging.error(
                        f"{self.__class__.__name__}: cannot authenticate with "
                        f"{self.cloud_provider.provider_type.value} (missing or invalid credentials?); "
                        f"no metrics collected, retrying in {self.interval}s")
                    return []

            # Collect cloud metrics
            cloud_metrics = self.collect_cloud_metrics()

            # Convert to TelegrafPy metrics
            telegraf_metrics = []
            for cloud_metric in cloud_metrics:
                try:
                    metric = cloud_metric.to_telegraf_metric()
                    telegraf_metrics.append(metric)
                except Exception as e:
                    logging.error(f"Error converting cloud metric: {e}")
                    continue

            # Update collection state
            self._last_collection = time.time()
            self._total_metrics_collected += len(telegraf_metrics)

            logging.debug(f"Collected {len(telegraf_metrics)} cloud metrics")
            return telegraf_metrics

        except Exception as e:
            self._failed_collections += 1
            logging.error(f"Error collecting cloud metrics: {e}")
            return []

    def get_collection_statistics(self) -> Dict[str, Any]:
        """Get collection statistics"""
        return {
            'provider': self.cloud_provider.get_provider_info(),
            'metrics_configured': len(self.metrics_config),
            'collection_interval': self.collection_interval,
            'last_collection': self._last_collection,
            'total_metrics_collected': self._total_metrics_collected,
            'failed_collections': self._failed_collections,
            'success_rate': (
                1.0 - (self._failed_collections / max(self._total_metrics_collected + self._failed_collections, 1))
            )
        }


class CloudResourceDiscovery(ABC):
    """
    Base class for cloud resource discovery

    Automatically discovers cloud resources and their metrics
    """

    def __init__(self, cloud_provider: CloudProvider):
        self.cloud_provider = cloud_provider
        self._discovered_resources: Dict[str, List[Dict[str, Any]]] = {}
        self._discovery_cache_ttl = 3600  # 1 hour cache
        self._last_discovery = 0

    @abstractmethod
    def discover_resources(self, resource_types: List[str]) -> Dict[str, List[Dict[str, Any]]]:
        """Discover resources of specified types"""
        pass

    @abstractmethod
    def get_resource_metrics(self, resource_type: str, resource_id: str) -> List[str]:
        """Get available metrics for a resource"""
        pass

    def should_rediscover(self) -> bool:
        """Check if resources should be rediscovered"""
        return (time.time() - self._last_discovery) > self._discovery_cache_ttl

    def get_discovered_resources(self, force_refresh: bool = False) -> Dict[str, List[Dict[str, Any]]]:
        """Get discovered resources (cached)"""
        if force_refresh or self.should_rediscover():
            self._refresh_discovery()

        return self._discovered_resources.copy()

    def _refresh_discovery(self):
        """Refresh resource discovery cache"""
        try:
            # This would be implemented by specific cloud providers
            logging.info("Refreshing cloud resource discovery cache")
            self._last_discovery = time.time()
        except Exception as e:
            logging.error(f"Error refreshing resource discovery: {e}")


class CloudMetricFilter:
    """
    Filter and transform cloud metrics based on rules
    """

    def __init__(self, filter_rules: List[Dict[str, Any]]):
        """
        Initialize metric filter

        Args:
            filter_rules: List of filter rule dictionaries
        """
        self.filter_rules = filter_rules

    def should_include_metric(self, cloud_metric: CloudMetric) -> bool:
        """Check if metric should be included based on filter rules"""
        # Implementation would check various filters
        # For now, include all metrics
        return True

    def transform_metric(self, cloud_metric: CloudMetric) -> CloudMetric:
        """Transform metric based on transformation rules"""
        # Implementation would apply transformations
        # For now, return unchanged
        return cloud_metric

    def filter_and_transform(self, cloud_metrics: List[CloudMetric]) -> List[CloudMetric]:
        """Filter and transform a list of cloud metrics"""
        result = []

        for metric in cloud_metrics:
            if self.should_include_metric(metric):
                transformed_metric = self.transform_metric(metric)
                result.append(transformed_metric)

        return result