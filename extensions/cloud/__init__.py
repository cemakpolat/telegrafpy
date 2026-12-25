# Cloud Provider Integration Extension for TelegrafPy
# Optional cloud services integration (AWS, Azure, GCP)

import logging

# Check if cloud dependencies are available
CLOUD_AVAILABLE = True
CLOUD_DEPENDENCIES = []

# Cloud providers availability
AWS_AVAILABLE = True
AZURE_AVAILABLE = True
GCP_AVAILABLE = True

# Check AWS dependencies
try:
    import boto3
    import botocore
except ImportError as e:
    AWS_AVAILABLE = False
    CLOUD_DEPENDENCIES.append(f"AWS: {e}")

# Check Azure dependencies
try:
    import azure.identity
    import azure.monitor
except ImportError as e:
    AZURE_AVAILABLE = False
    CLOUD_DEPENDENCIES.append(f"Azure: {e}")

# Check GCP dependencies
try:
    import google.cloud.monitoring
    import google.auth
except ImportError as e:
    GCP_AVAILABLE = False
    CLOUD_DEPENDENCIES.append(f"GCP: {e}")

# Overall cloud availability
CLOUD_AVAILABLE = AWS_AVAILABLE or AZURE_AVAILABLE or GCP_AVAILABLE

if CLOUD_AVAILABLE:
    try:
        from .base import CloudProvider, CloudMetric
        # Only AWS is implemented; add azure/gcp imports here when those modules exist
        from .providers import aws
        from .inputs import cloudwatch

        __all__ = [
            'CloudProvider',
            'CloudMetric',
            'CLOUD_AVAILABLE',
            'AWS_AVAILABLE',
            'AZURE_AVAILABLE',
            'GCP_AVAILABLE',
            'aws',
            'cloudwatch'
        ]
    except ImportError as e:
        logging.warning(f"Some cloud components failed to import: {e}")
        CLOUD_AVAILABLE = False
        __all__ = ['CLOUD_AVAILABLE', 'AWS_AVAILABLE', 'AZURE_AVAILABLE', 'GCP_AVAILABLE']
else:
    __all__ = ['CLOUD_AVAILABLE', 'AWS_AVAILABLE', 'AZURE_AVAILABLE', 'GCP_AVAILABLE']

def check_cloud_dependencies():
    """Check which cloud providers are available"""
    return {
        'overall_available': CLOUD_AVAILABLE,
        'aws_available': AWS_AVAILABLE,
        'azure_available': AZURE_AVAILABLE,
        'gcp_available': GCP_AVAILABLE,
        'missing_dependencies': CLOUD_DEPENDENCIES
    }