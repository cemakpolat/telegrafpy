"""
AWS Cloud Provider Implementation for TelegrafPy
Provides AWS-specific cloud service integrations
"""

import logging
import time
from typing import List, Dict, Any, Optional
from datetime import datetime, timedelta, timezone

from ..base import CloudProvider, CloudMetric, MetricAggregationType, CloudProviderType

try:
    import boto3
    import botocore.exceptions
    AWS_AVAILABLE = True
except ImportError:
    AWS_AVAILABLE = False


class AWSCloudProvider(CloudProvider):
    """
    AWS Cloud Provider implementation

    Supports EC2, RDS, Lambda, S3, and other AWS services
    """

    def __init__(self,
                 region: str = "us-east-1",
                 access_key_id: Optional[str] = None,
                 secret_access_key: Optional[str] = None,
                 session_token: Optional[str] = None,
                 profile_name: Optional[str] = None,
                 **kwargs):
        """
        Initialize AWS Cloud Provider

        Args:
            region: AWS region
            access_key_id: AWS access key ID (optional, uses default credential chain)
            secret_access_key: AWS secret access key
            session_token: AWS session token (for temporary credentials)
            profile_name: AWS profile name (alternative to keys)
        """
        if not AWS_AVAILABLE:
            raise ImportError("AWS dependencies not available. Install: pip install boto3")

        credentials = {
            'access_key_id': access_key_id,
            'secret_access_key': secret_access_key,
            'session_token': session_token,
            'profile_name': profile_name
        }

        super().__init__(
            provider_type=CloudProviderType.AWS,
            region=region,
            credentials=credentials,
            **kwargs
        )

        # AWS clients
        self._cloudwatch = None
        self._ec2 = None
        self._rds = None
        self._lambda = None
        self._s3 = None

    def authenticate(self) -> bool:
        """Authenticate with AWS"""
        try:
            # Create session with provided credentials
            session_kwargs = {'region_name': self.region}

            if self.credentials.get('profile_name'):
                session_kwargs['profile_name'] = self.credentials['profile_name']
            else:
                if self.credentials.get('access_key_id'):
                    session_kwargs['aws_access_key_id'] = self.credentials['access_key_id']
                if self.credentials.get('secret_access_key'):
                    session_kwargs['aws_secret_access_key'] = self.credentials['secret_access_key']
                if self.credentials.get('session_token'):
                    session_kwargs['aws_session_token'] = self.credentials['session_token']

            session = boto3.Session(**session_kwargs)

            # Create CloudWatch client to test authentication
            self._cloudwatch = session.client('cloudwatch', region_name=self.region)

            # Test authentication with a simple API call
            self._cloudwatch.describe_alarms(MaxRecords=1)

            # Create other service clients
            self._ec2 = session.client('ec2', region_name=self.region)
            self._rds = session.client('rds', region_name=self.region)
            self._lambda = session.client('lambda', region_name=self.region)
            self._s3 = session.client('s3', region_name=self.region)

            self._authenticated = True
            logging.info(f"Successfully authenticated with AWS in region {self.region}")
            return True

        except Exception as e:
            logging.error(f"AWS authentication failed: {e}")
            self._authenticated = False
            return False

    def list_metrics(self, namespace: str, **kwargs) -> List[str]:
        """List available metrics in a CloudWatch namespace"""
        if not self._authenticated or not self._cloudwatch:
            return []

        try:
            paginator = self._cloudwatch.get_paginator('list_metrics')
            metrics = []

            for page in paginator.paginate(Namespace=namespace):
                for metric in page['Metrics']:
                    metrics.append(metric['MetricName'])

            return list(set(metrics))  # Remove duplicates

        except Exception as e:
            logging.error(f"Error listing AWS metrics: {e}")
            return []

    def get_metric_data(self,
                       metric_name: str,
                       namespace: str,
                       dimensions: Dict[str, str],
                       start_time: float,
                       end_time: float,
                       aggregation: MetricAggregationType = MetricAggregationType.AVERAGE,
                       period: int = 300) -> List[CloudMetric]:
        """Get metric data from CloudWatch"""
        if not self._authenticated or not self._cloudwatch:
            return []

        try:
            # Convert dimensions to CloudWatch format
            cw_dimensions = [
                {'Name': key, 'Value': value}
                for key, value in dimensions.items()
            ]

            # Map aggregation type to CloudWatch statistic
            stat_map = {
                MetricAggregationType.AVERAGE: 'Average',
                MetricAggregationType.MINIMUM: 'Minimum',
                MetricAggregationType.MAXIMUM: 'Maximum',
                MetricAggregationType.SUM: 'Sum',
                MetricAggregationType.COUNT: 'SampleCount',
                MetricAggregationType.SAMPLE_COUNT: 'SampleCount',
            }
            statistic = stat_map.get(aggregation, 'Average')

            # Get metric statistics
            response = self._cloudwatch.get_metric_statistics(
                Namespace=namespace,
                MetricName=metric_name,
                Dimensions=cw_dimensions,
                StartTime=datetime.fromtimestamp(start_time, tz=timezone.utc),
                EndTime=datetime.fromtimestamp(end_time, tz=timezone.utc),
                Period=period,
                Statistics=[statistic]
            )

            # Convert to CloudMetric objects
            cloud_metrics = []
            for datapoint in response['Datapoints']:
                cloud_metric = CloudMetric(
                    name=metric_name,
                    namespace=namespace,
                    dimensions=dimensions,
                    timestamp=datapoint['Timestamp'].timestamp(),
                    value=datapoint[statistic],
                    unit=datapoint['Unit'],
                    aggregation_type=aggregation,
                    provider=CloudProviderType.AWS,
                    region=self.region
                )
                cloud_metrics.append(cloud_metric)

            return cloud_metrics

        except Exception as e:
            logging.error(f"Error getting AWS metric data: {e}")
            return []

    def list_resources(self, resource_type: str, **kwargs) -> List[Dict[str, Any]]:
        """List AWS resources of specified type"""
        if not self._authenticated:
            return []

        try:
            if resource_type.lower() == 'ec2':
                return self._list_ec2_instances()
            elif resource_type.lower() == 'rds':
                return self._list_rds_instances()
            elif resource_type.lower() == 'lambda':
                return self._list_lambda_functions()
            elif resource_type.lower() == 's3':
                return self._list_s3_buckets()
            else:
                logging.warning(f"Unsupported AWS resource type: {resource_type}")
                return []

        except Exception as e:
            logging.error(f"Error listing AWS resources: {e}")
            return []

    @staticmethod
    def _pages(client, operation: str, key: str):
        """Yield the items under `key` from every page of a list operation"""
        for page in client.get_paginator(operation).paginate():
            yield from page[key]

    def _list_ec2_instances(self) -> List[Dict[str, Any]]:
        """List EC2 instances"""
        if not self._ec2:
            return []

        try:
            instances = []

            for reservation in self._pages(self._ec2, 'describe_instances', 'Reservations'):
                for instance in reservation['Instances']:
                    instances.append({
                        'resource_id': instance['InstanceId'],
                        'resource_type': 'ec2',
                        'state': instance['State']['Name'],
                        'instance_type': instance['InstanceType'],
                        'availability_zone': instance['Placement']['AvailabilityZone'],
                        'tags': {tag['Key']: tag['Value'] for tag in instance.get('Tags', [])}
                    })

            return instances

        except Exception as e:
            logging.error(f"Error listing EC2 instances: {e}")
            return []

    def _list_rds_instances(self) -> List[Dict[str, Any]]:
        """List RDS instances"""
        if not self._rds:
            return []

        try:
            instances = []

            for instance in self._pages(self._rds, 'describe_db_instances', 'DBInstances'):
                instances.append({
                    'resource_id': instance['DBInstanceIdentifier'],
                    'resource_type': 'rds',
                    'state': instance['DBInstanceStatus'],
                    'engine': instance['Engine'],
                    'instance_class': instance['DBInstanceClass'],
                    'availability_zone': instance.get('AvailabilityZone'),  # absent while creating
                    'tags': {}  # Would need separate API call to get tags
                })

            return instances

        except Exception as e:
            logging.error(f"Error listing RDS instances: {e}")
            return []

    def _list_lambda_functions(self) -> List[Dict[str, Any]]:
        """List Lambda functions"""
        if not self._lambda:
            return []

        try:
            functions = []

            for function in self._pages(self._lambda, 'list_functions', 'Functions'):
                functions.append({
                    'resource_id': function['FunctionName'],
                    'resource_type': 'lambda',
                    'state': function.get('State'),  # ListFunctions does not return it
                    'runtime': function.get('Runtime'),  # absent for container images
                    'memory_size': function['MemorySize'],
                    'timeout': function['Timeout'],
                    'tags': {}  # Would need separate API call to get tags
                })

            return functions

        except Exception as e:
            logging.error(f"Error listing Lambda functions: {e}")
            return []

    def _list_s3_buckets(self) -> List[Dict[str, Any]]:
        """List S3 buckets"""
        if not self._s3:
            return []

        try:
            response = self._s3.list_buckets()
            buckets = []

            for bucket in response['Buckets']:
                buckets.append({
                    'resource_id': bucket['Name'],
                    'resource_type': 's3',
                    'creation_date': bucket['CreationDate'].isoformat(),
                    'tags': {}  # Would need separate API call to get tags
                })

            return buckets

        except Exception as e:
            logging.error(f"Error listing S3 buckets: {e}")
            return []

    def get_account_id(self) -> Optional[str]:
        """Get AWS account ID"""
        if not self._authenticated:
            return None

        try:
            sts = boto3.client('sts', region_name=self.region)
            response = sts.get_caller_identity()
            return response.get('Account')

        except Exception as e:
            logging.error(f"Error getting AWS account ID: {e}")
            return None

    def get_available_regions(self) -> List[str]:
        """Get list of available AWS regions"""
        try:
            if not self._ec2:
                return []

            response = self._ec2.describe_regions()
            return [region['RegionName'] for region in response['Regions']]

        except Exception as e:
            logging.error(f"Error getting AWS regions: {e}")
            return []