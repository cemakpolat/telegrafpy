"""
Secret Management System
Handles secure credential storage and retrieval from multiple backends
"""

import os
import logging
import json
import base64
import hashlib
import re
import threading
import time
from concurrent.futures import Future, wait
from typing import Dict, Any, Optional, Union, List
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from base import call_in_thread


# Seconds for all secrets of a configuration together, before going on without the missing ones
SECRET_LIMIT = 5.0

REFERENCE = re.compile(r"\$\{secret:([^:}]+):([^}]+)\}")


def unresolved(config: Any) -> List[str]:
    """The references to secrets that are left in a configuration, because they were not found"""
    return sorted(set(re.findall(r"\$\{secret:[^}]*\}?", repr(config))))


def _cipher(password: str, salt: bytes):
    from cryptography.fernet import Fernet
    key = hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=2**26, dklen=32)
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(text: str, password: str) -> str:
    salt = os.urandom(16)
    return f"telegrafpy1:{salt.hex()}:{_cipher(password, salt).encrypt(text.encode()).decode()}\n"


def decrypt(text: str, password: str) -> str:
    from cryptography.fernet import InvalidToken
    version, _, rest = text.strip().partition(":")
    salt, _, token = rest.partition(":")
    if version != "telegrafpy1":
        raise ValueError("it is not encrypted, or by an older version: create it again with --encrypt-secrets")
    try:
        return _cipher(password, bytes.fromhex(salt)).decrypt(token.encode()).decode()
    except InvalidToken:
        raise ValueError("wrong encryption_key, or the file is damaged") from None


def encrypt_file(source: str, target: str):
    """Encrypt a JSON file with secrets, for [secrets.file]"""
    text = Path(source).read_text(encoding="utf-8")
    if not isinstance(json.loads(text), dict):
        raise ValueError(f"{source} must contain a JSON object, such as {{\"db_password\": \"...\"}}")
    password = os.environ.get("TELEGRAFPY_SECRET_KEY")
    if not password:
        import getpass
        password = getpass.getpass("Encryption key: ")
        if not password or getpass.getpass("Again: ") != password:
            raise ValueError("the keys are empty or differ")
    # Only for its owner, and never over an existing file
    with open(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        f.write(encrypt(text, password))
    print(f"Written: {target}. Now delete {source}.")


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
    """Secrets in a JSON file, which may be encrypted (see encrypt_file)"""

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
                        content = decrypt(content, self.encryption_key)

                    self._secrets_cache = json.loads(content)
                    logging.info(f"Loaded {len(self._secrets_cache)} secrets from file")
        except Exception as e:
            logging.error(f"Failed to load secrets file: {e}")
            self._secrets_cache = {}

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
            from botocore.config import Config

            session = boto3.Session(profile_name=self.profile) if self.profile else boto3.Session()
            client = session.client('secretsmanager', region_name=self.region, config=Config(
                connect_timeout=10, read_timeout=10, retries={'total_max_attempts': 2}))

            # Parse secret reference (e.g., "db-credentials:password")
            if ':' in secret_ref:
                secret_name, field_name = secret_ref.split(':', 1)
            else:
                secret_name = secret_ref
                field_name = None

            response = client.get_secret_value(SecretId=secret_name)

            if 'SecretString' in response:
                if field_name:
                    value = json.loads(response['SecretString']).get(field_name)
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
        self._running: Dict[tuple, Future] = {}  # a request that takes long is not sent again
        self._missing: set = set()  # reported once
        self._lock = threading.Lock()

        # Initialize default backends
        self._initialize_backends(config or [])

    def _initialize_backends(self, configs: List[SecretConfig]):
        """Initialize secret backends"""

        # Always add environment backend
        self.backends['env'] = EnvironmentSecretBackend()

        # Initialize configured backends
        for config in configs:
            try:
                if missing := unresolved(config.config):
                    raise ValueError(f"secret not found: {', '.join(missing)}")
                if config.backend == 'vault':
                    self.backends['vault'] = HashiCorpVaultBackend(config.config)
                elif config.backend == 'aws_secrets':
                    self.backends['aws'] = AWSSecretsManagerBackend(config.config)
                elif config.backend == 'file':
                    self.backends['file'] = FileSecretBackend(config.config)
                elif config.backend != 'env':
                    raise ValueError("unknown, use file, vault or aws_secrets")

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
            secret_ref: Any text; every ${secret:backend:reference} in it is replaced

        Returns:
            The text with the secrets; a reference that was not found stays in it
        """
        return self.resolve_config_secrets(secret_ref)

    def _find_all(self, references: set) -> Dict[tuple, Optional[str]]:
        """All secrets at the same time, those that arrive within SECRET_LIMIT. A later one
        goes into the cache, for the next time somebody asks."""
        with self._lock:
            for ref in references:
                if ref not in self._running or self._running[ref].done():
                    self._running[ref] = call_in_thread(self._find, *ref)
            running = {ref: self._running[ref] for ref in references}
        wait(running.values(), timeout=SECRET_LIMIT)
        found = {ref: future.result() for ref, future in running.items() if future.done()}
        for backend, name in sorted(references - set(found)):
            logging.error(f"No answer within {SECRET_LIMIT:g}s, going on without the secret: {backend}:{name}")
        return found

    def _find(self, backend_name: str, reference: str) -> Optional[str]:
        """One secret, from the cache or its backend; None if there is no such secret"""
        secret_ref = f"${{secret:{backend_name}:{reference}}}"

        # Check cache first
        cache_key = f"{backend_name}:{reference}"
        if cache_key in self.secret_cache:
            # Check if cache is still valid (simplified TTL)
            if time.time() - self.cache_timestamps.get(cache_key, 0) < 300:  # 5 minute TTL
                return self.secret_cache[cache_key]

        # Get secret from backend
        if backend_name not in self.backends:
            logging.error(f"Unknown secret backend: {backend_name}")
            return None

        backend = self.backends[backend_name]
        if not backend.is_available():
            logging.error(f"Secret backend {backend_name} is not available")
            return None

        try:
            secret_value = backend.get_secret(reference)

            if secret_value:
                # Cache the secret
                self.secret_cache[cache_key] = secret_value
                self.cache_timestamps[cache_key] = time.time()

                self._missing.discard(cache_key)
                logging.debug(f"Resolved secret: {backend_name}:{reference}")
                return secret_value
            else:
                if cache_key not in self._missing:
                    self._missing.add(cache_key)
                    logging.warning(f"Secret not found: {secret_ref}")
                return None

        except Exception as e:
            logging.error(f"Error resolving secret {secret_ref}: {e}")
            return None

    def resolve_config_secrets(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """
        Resolve the secrets in a configuration dictionary, with everything inside it
        """
        def walk(value, change):
            if isinstance(value, dict):
                return {key: walk(item, change) for key, item in value.items()}
            if isinstance(value, list):
                return [walk(item, change) for item in value]
            return REFERENCE.sub(change, value) if isinstance(value, str) else value

        references = set()
        walk(config, lambda m: references.add((m[1], m[2])) or m[0])
        found = self._find_all(references) if references else {}
        return walk(config, lambda m: found.get((m[1], m[2])) or m[0])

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
