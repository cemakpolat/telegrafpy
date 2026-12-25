"""
Secret Management System
Handles secure credential storage and retrieval from multiple backends
"""

import os
import logging
import json
import base64
import hashlib
from typing import Dict, Any, Optional, Union, List
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
import subprocess


@dataclass
class SecretConfig:
    """Configuration for secret management"""
    backend: str  # env, vault, aws_secrets, azure_keyvault, file
    config: Dict[str, Any]
    cache_ttl: int = 300  # Cache TTL in seconds


class SecretBackend(ABC):
    """Abstract base class for secret backends"""

    @abstractmethod
    def get_secret(self, secret_ref: str) -> Optional[str]:
        """Retrieve a secret by reference"""
        pass

    @abstractmethod
    def is_available(self) -> bool:
        """Check if backend is available/configured"""
        pass


class EnvironmentSecretBackend(SecretBackend):
    """Environment variable secret backend"""

    def get_secret(self, secret_ref: str) -> Optional[str]:
        """Get secret from environment variable"""
        # Support both direct env var and prefixed
        env_var = secret_ref
        if not env_var.startswith('TELEGRAFPY_'):
            env_var = f"TELEGRAFPY_{secret_ref.upper()}"

        value = os.getenv(env_var) or os.getenv(secret_ref)
        if value:
            logging.debug(f"Retrieved secret from environment: {secret_ref}")
        return value

    def is_available(self) -> bool:
        return True


class FileSecretBackend(SecretBackend):
    """File-based secret backend with basic encryption"""

    def __init__(self, config: Dict[str, Any]):
        self.secrets_file = Path(config.get('file_path', '/etc/telegrafpy/secrets.json'))
        self.encryption_key = config.get('encryption_key', '')
        self._secrets_cache = {}
        self._load_secrets()

    def _load_secrets(self):
        """Load secrets from file"""
        try:
            if self.secrets_file.exists():
                with open(self.secrets_file, 'r') as f:
                    content = f.read()

                    if self.encryption_key:
                        content = self._decrypt(content)

                    self._secrets_cache = json.loads(content)
                    logging.info(f"Loaded {len(self._secrets_cache)} secrets from file")
        except Exception as e:
            logging.error(f"Failed to load secrets file: {e}")
            self._secrets_cache = {}

    def _encrypt(self, data: str) -> str:
        """Basic encryption (use proper encryption in production)"""
        if not self.encryption_key:
            return data

        # Simple XOR encryption for demo (use proper encryption like Fernet in production)
        key_bytes = hashlib.sha256(self.encryption_key.encode()).digest()
        encrypted = []
        for i, char in enumerate(data):
            encrypted.append(chr(ord(char) ^ key_bytes[i % len(key_bytes)]))
        return base64.b64encode(''.join(encrypted).encode()).decode()

    def _decrypt(self, encrypted_data: str) -> str:
        """Basic decryption"""
        if not self.encryption_key:
            return encrypted_data

        try:
            decoded = base64.b64decode(encrypted_data.encode()).decode()
            key_bytes = hashlib.sha256(self.encryption_key.encode()).digest()
            decrypted = []
            for i, char in enumerate(decoded):
                decrypted.append(chr(ord(char) ^ key_bytes[i % len(key_bytes)]))
            return ''.join(decrypted)
        except Exception as e:
            logging.error(f"Failed to decrypt data: {e}")
            return encrypted_data

    def get_secret(self, secret_ref: str) -> Optional[str]:
        """Get secret from file"""
        return self._secrets_cache.get(secret_ref)

    def is_available(self) -> bool:
        return self.secrets_file.exists() or len(self._secrets_cache) > 0


class HashiCorpVaultBackend(SecretBackend):
    """HashiCorp Vault secret backend"""

    def __init__(self, config: Dict[str, Any]):
        self.vault_url = config.get('url', 'http://localhost:8200')
        self.token = config.get('token', os.getenv('VAULT_TOKEN'))
        self.mount_path = config.get('mount_path', 'secret')
        self.timeout = config.get('timeout', 10)

    def get_secret(self, secret_ref: str) -> Optional[str]:
        """Get secret from Vault"""
        if not self.token:
            logging.error("Vault token not configured")
            return None

        try:
            import requests

            # Parse secret reference (e.g., "database/mysql/password")
            path_parts = secret_ref.split('/')
            if len(path_parts) < 2:
                logging.error(f"Invalid Vault secret reference: {secret_ref}")
                return None

            secret_path = '/'.join(path_parts[:-1])
            field_name = path_parts[-1]

            # Construct Vault API URL
            url = f"{self.vault_url}/v1/{self.mount_path}/data/{secret_path}"

            headers = {
                'X-Vault-Token': self.token,
                'Content-Type': 'application/json'
            }

            response = requests.get(url, headers=headers, timeout=self.timeout)

            if response.status_code == 200:
                data = response.json()
                secret_data = data.get('data', {}).get('data', {})
                value = secret_data.get(field_name)

                if value:
                    logging.debug(f"Retrieved secret from Vault: {secret_ref}")
                return value
            else:
                logging.error(f"Failed to retrieve secret from Vault: {response.status_code}")
                return None

        except ImportError:
            logging.error("requests library required for Vault backend")
            return None
        except Exception as e:
            logging.error(f"Error retrieving secret from Vault: {e}")
            return None

    def is_available(self) -> bool:
        try:
            import requests
            return bool(self.token)
        except ImportError:
            return False


class AWSSecretsManagerBackend(SecretBackend):
    """AWS Secrets Manager backend"""

    def __init__(self, config: Dict[str, Any]):
        self.region = config.get('region', os.getenv('AWS_DEFAULT_REGION', 'us-east-1'))
        self.profile = config.get('profile')

    def get_secret(self, secret_ref: str) -> Optional[str]:
        """Get secret from AWS Secrets Manager"""
        try:
            import boto3

            session = boto3.Session(profile_name=self.profile) if self.profile else boto3.Session()
            client = session.client('secretsmanager', region_name=self.region)

            # Parse secret reference (e.g., "db-credentials:password")
            if ':' in secret_ref:
                secret_name, field_name = secret_ref.split(':', 1)
            else:
                secret_name = secret_ref
                field_name = None

            response = client.get_secret_value(SecretId=secret_name)

            if 'SecretString' in response:
                secret_data = json.loads(response['SecretString'])

                if field_name:
                    value = secret_data.get(field_name)
                else:
                    value = response['SecretString']

                if value:
                    logging.debug(f"Retrieved secret from AWS Secrets Manager: {secret_ref}")
                return value

            return None

        except ImportError:
            logging.error("boto3 library required for AWS Secrets Manager backend")
            return None
        except Exception as e:
            logging.error(f"Error retrieving secret from AWS Secrets Manager: {e}")
            return None

    def is_available(self) -> bool:
        try:
            import boto3
            # Basic check for AWS credentials
            try:
                session = boto3.Session()
                session.get_credentials()
                return True
            except:
                return False
        except ImportError:
            return False


class SecretManager:
    """
    Central secret management system

    Supports multiple backends and secret reference formats:
    - ${secret:env:MY_PASSWORD} - Environment variable
    - ${secret:vault:database/mysql/password} - HashiCorp Vault
    - ${secret:aws:db-credentials:password} - AWS Secrets Manager
    - ${secret:file:database_password} - File-based secrets
    """

    def __init__(self, config: List[SecretConfig] = None):
        self.backends: Dict[str, SecretBackend] = {}
        self.secret_cache: Dict[str, str] = {}
        self.cache_timestamps: Dict[str, float] = {}

        # Initialize default backends
        self._initialize_backends(config or [])

    def _initialize_backends(self, configs: List[SecretConfig]):
        """Initialize secret backends"""

        # Always add environment backend
        self.backends['env'] = EnvironmentSecretBackend()

        # Initialize configured backends
        for config in configs:
            try:
                if config.backend == 'vault':
                    self.backends['vault'] = HashiCorpVaultBackend(config.config)
                elif config.backend == 'aws_secrets':
                    self.backends['aws'] = AWSSecretsManagerBackend(config.config)
                elif config.backend == 'file':
                    self.backends['file'] = FileSecretBackend(config.config)

                logging.info(f"Initialized secret backend: {config.backend}")
            except Exception as e:
                logging.error(f"Failed to initialize secret backend {config.backend}: {e}")

        # Log available backends
        available_backends = [name for name, backend in self.backends.items() if backend.is_available()]
        logging.info(f"Available secret backends: {available_backends}")

    def resolve_secret(self, secret_ref: str) -> str:
        """
        Resolve a secret reference

        Args:
            secret_ref: Secret reference in format ${secret:backend:reference}
                       or just the reference for backward compatibility

        Returns:
            The resolved secret value or the original reference if not found
        """
        # Check if it's a secret reference
        if not secret_ref.startswith('${secret:'):
            return secret_ref

        # Remove ${secret: prefix and } suffix
        if not secret_ref.endswith('}'):
            return secret_ref

        secret_spec = secret_ref[9:-1]  # Remove ${secret: and }

        # Parse backend and reference
        parts = secret_spec.split(':', 2)
        if len(parts) < 2:
            logging.error(f"Invalid secret reference format: {secret_ref}")
            return secret_ref

        backend_name = parts[0]
        reference = ':'.join(parts[1:])

        # Check cache first
        cache_key = f"{backend_name}:{reference}"
        if cache_key in self.secret_cache:
            # Check if cache is still valid (simplified TTL)
            import time
            if time.time() - self.cache_timestamps.get(cache_key, 0) < 300:  # 5 minute TTL
                return self.secret_cache[cache_key]

        # Get secret from backend
        if backend_name not in self.backends:
            logging.error(f"Unknown secret backend: {backend_name}")
            return secret_ref

        backend = self.backends[backend_name]
        if not backend.is_available():
            logging.error(f"Secret backend {backend_name} is not available")
            return secret_ref

        try:
            secret_value = backend.get_secret(reference)

            if secret_value:
                # Cache the secret
                import time
                self.secret_cache[cache_key] = secret_value
                self.cache_timestamps[cache_key] = time.time()

                logging.debug(f"Resolved secret: {backend_name}:{reference}")
                return secret_value
            else:
                logging.warning(f"Secret not found: {secret_ref}")
                return secret_ref

        except Exception as e:
            logging.error(f"Error resolving secret {secret_ref}: {e}")
            return secret_ref

    def resolve_config_secrets(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """
        Recursively resolve secrets in configuration dictionary
        """
        if isinstance(config, dict):
            resolved_config = {}
            for key, value in config.items():
                resolved_config[key] = self.resolve_config_secrets(value)
            return resolved_config
        elif isinstance(config, list):
            return [self.resolve_config_secrets(item) for item in config]
        elif isinstance(config, str):
            return self.resolve_secret(config)
        else:
            return config

    def clear_cache(self):
        """Clear the secret cache"""
        self.secret_cache.clear()
        self.cache_timestamps.clear()
        logging.info("Secret cache cleared")

    def get_status(self) -> Dict[str, Any]:
        """Get secret manager status"""
        backend_status = {}
        for name, backend in self.backends.items():
            backend_status[name] = {
                'available': backend.is_available(),
                'type': type(backend).__name__
            }

        return {
            'backends': backend_status,
            'cached_secrets': len(self.secret_cache),
            'available_backends': [name for name, info in backend_status.items() if info['available']]
        }