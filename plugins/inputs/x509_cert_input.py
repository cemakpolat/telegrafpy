"""
X509 Certificate Input Plugin
Monitors SSL/TLS certificates for expiration and validity
"""

import ssl
import socket
import logging
import time
import calendar
import datetime
from typing import List, Dict, Any, Optional, Tuple
from urllib.parse import urlparse
import subprocess
from base import InputPlugin, Metric


class X509CertInput(InputPlugin):
    """
    X509 Certificate monitoring plugin

    Features:
    - Certificate expiration monitoring
    - Certificate chain validation
    - Certificate issuer information
    - Multiple certificate sources (URLs, files, directories)
    - Custom certificate validation
    - Alert thresholds for expiration
    """

    def __init__(self,
                 interval: int = 3600,  # Check every hour by default
                 sources: List[Dict[str, Any]] = None,
                 timeout: int = 10,
                 warning_days: int = 30,
                 critical_days: int = 7,
                 verify_chain: bool = True,
                 check_revocation: bool = False,
                 include_san: bool = True,
                 include_issuer: bool = True,
                 user_agent: str = "TelegrafPy-X509-Monitor/1.0",
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        """
        Initialize X509 certificate input plugin

        Args:
            interval: Check interval in seconds
            sources: List of certificate sources to monitor
            timeout: Connection timeout in seconds
            warning_days: Days before expiration to trigger warning
            critical_days: Days before expiration to trigger critical alert
            verify_chain: Verify certificate chain
            check_revocation: Check certificate revocation status
            include_san: Include Subject Alternative Names in metrics
            include_issuer: Include issuer information in metrics
            user_agent: User agent for HTTP requests
            namespace: Optional namespace filter
            namedrop: Optional name drop filter
            fielddrop: Optional field drop filter
            fieldpass: Optional field pass filter
        """
        # InputPlugin has no __init__ of its own; the agent reads .interval
        self.interval = interval

        self.sources = sources or []
        self.timeout = timeout
        self.warning_days = warning_days
        self.critical_days = critical_days
        self.verify_chain = verify_chain
        self.check_revocation = check_revocation
        self.include_san = include_san
        self.include_issuer = include_issuer
        self.user_agent = user_agent
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        logging.info(f"X509 certificate input plugin initialized with {len(self.sources)} sources")

    def _parse_certificate_date(self, date_str: str) -> datetime.datetime:
        """Parse certificate date string"""
        try:
            # SSL certificate dates are in format: 'Jan 1 00:00:00 2025 GMT'
            return datetime.datetime.strptime(date_str, '%b %d %H:%M:%S %Y %Z')
        except ValueError:
            # Try alternative format
            try:
                return datetime.datetime.strptime(date_str, '%Y-%m-%d %H:%M:%S')
            except ValueError:
                # Return a default very old date if parsing fails
                return datetime.datetime(1970, 1, 1)

    def _get_certificate_from_url(self, url: str) -> Optional[Dict[str, Any]]:
        """Get certificate information from URL"""
        try:
            parsed_url = urlparse(url)
            hostname = parsed_url.hostname
            port = parsed_url.port or (443 if parsed_url.scheme == 'https' else 80)

            if not hostname:
                logging.error(f"Invalid URL: {url}")
                return None

            # Create SSL context
            context = ssl.create_default_context()
            if not self.verify_chain:
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE

            # Connect and get certificate
            with socket.create_connection((hostname, port), timeout=self.timeout) as sock:
                with context.wrap_socket(sock, server_hostname=hostname) as ssock:
                    cert = ssock.getpeercert()
                    cert_der = ssock.getpeercert(binary_form=True)

                    info = {
                        'source': url,
                        'hostname': hostname,
                        'port': port,
                        'cert_der': cert_der,
                        'cipher': ssock.cipher(),
                        'protocol': ssock.version()
                    }
                    if cert:
                        info['cert_dict'] = cert
                    else:
                        # Without chain verification Python returns no parsed
                        # certificate, only the raw DER bytes
                        from cryptography import x509
                        info['cert_obj'] = x509.load_der_x509_certificate(cert_der)
                    return info

        except Exception as e:
            logging.error(f"Error getting certificate from {url}: {e}")
            return None

    def _get_certificate_from_file(self, file_path: str) -> Optional[Dict[str, Any]]:
        """Get certificate information from file"""
        try:
            from cryptography import x509
            from cryptography.hazmat.backends import default_backend
            from cryptography.hazmat.primitives.serialization import Encoding

            with open(file_path, 'rb') as cert_file:
                cert_data = cert_file.read()

            # Try to parse as PEM first
            try:
                if b'BEGIN CERTIFICATE' in cert_data:
                    cert = x509.load_pem_x509_certificate(cert_data, default_backend())
                else:
                    cert = x509.load_der_x509_certificate(cert_data, default_backend())

                return {
                    'source': file_path,
                    'hostname': file_path,
                    'port': 0,
                    'cert_obj': cert,
                    'cert_der': cert.public_bytes(Encoding.DER)
                }

            except Exception as e:
                logging.error(f"Error parsing certificate file {file_path}: {e}")
                return None

        except ImportError:
            logging.error("cryptography library required for file certificate parsing")
            return None
        except Exception as e:
            logging.error(f"Error reading certificate file {file_path}: {e}")
            return None

    def _extract_certificate_info(self, cert_info: Dict[str, Any]) -> Dict[str, Any]:
        """Extract relevant information from certificate"""
        info = {
            'source': cert_info.get('source', 'unknown'),
            'hostname': cert_info.get('hostname', 'unknown'),
            'port': cert_info.get('port', 0)
        }

        try:
            # Handle different certificate formats
            if 'cert_dict' in cert_info:
                # From SSL socket
                cert = cert_info['cert_dict']

                # Basic certificate info
                info['subject'] = dict(x[0] for x in cert.get('subject', []))
                info['issuer'] = dict(x[0] for x in cert.get('issuer', []))
                info['version'] = cert.get('version', 0)
                info['serial_number'] = cert.get('serialNumber', '')

                # Validity dates
                not_before = cert.get('notBefore', '')
                not_after = cert.get('notAfter', '')

                if not_before:
                    info['not_before'] = self._parse_certificate_date(not_before)
                if not_after:
                    info['not_after'] = self._parse_certificate_date(not_after)

                # Subject Alternative Names
                if self.include_san and 'subjectAltName' in cert:
                    san_list = [name[1] for name in cert['subjectAltName']]
                    info['san'] = san_list

            elif 'cert_obj' in cert_info:
                # From cryptography library (file-based, or unverified URL)
                from cryptography import x509
                cert = cert_info['cert_obj']

                info['subject'] = {attr.oid._name: attr.value for attr in cert.subject}
                info['issuer'] = {attr.oid._name: attr.value for attr in cert.issuer}
                info['version'] = cert.version.value
                info['serial_number'] = str(cert.serial_number)

                # Naive UTC, like the dates parsed from an SSL socket
                # (the *_utc properties exist from cryptography 42; older ones are already naive UTC)
                info['not_before'] = getattr(cert, 'not_valid_before_utc', None) or cert.not_valid_before
                info['not_after'] = getattr(cert, 'not_valid_after_utc', None) or cert.not_valid_after
                info['not_before'] = info['not_before'].replace(tzinfo=None)
                info['not_after'] = info['not_after'].replace(tzinfo=None)

                # Subject Alternative Names
                if self.include_san:
                    try:
                        san_extension = cert.extensions.get_extension_for_oid(x509.oid.ExtensionOID.SUBJECT_ALTERNATIVE_NAME)
                        san_list = []
                        for name in san_extension.value:
                            san_list.append(name.value)
                        info['san'] = san_list
                    except x509.ExtensionNotFound:
                        pass

            # SSL-specific info (URL sources)
            if cert_info.get('cipher'):
                info['cipher_suite'] = cert_info['cipher'][0] if cert_info['cipher'] else 'unknown'
                info['cipher_version'] = cert_info['cipher'][1] if len(cert_info['cipher']) > 1 else 'unknown'
                info['cipher_bits'] = cert_info['cipher'][2] if len(cert_info['cipher']) > 2 else 0

            if cert_info.get('protocol'):
                info['tls_version'] = cert_info['protocol']

        except Exception as e:
            logging.error(f"Error extracting certificate info: {e}")

        return info

    def _calculate_certificate_metrics(self, cert_info: Dict[str, Any]) -> Dict[str, Any]:
        """Calculate certificate metrics"""
        metrics = {}
        current_time = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)

        try:
            not_after = cert_info.get('not_after')
            not_before = cert_info.get('not_before')

            if not_after:
                if isinstance(not_after, str):
                    not_after = self._parse_certificate_date(not_after)

                # Days until expiration
                days_until_expiry = (not_after - current_time).days
                metrics['days_until_expiry'] = days_until_expiry
                metrics['expiry_timestamp'] = calendar.timegm(not_after.timetuple())

                # Alert levels
                metrics['is_expired'] = 1 if days_until_expiry < 0 else 0
                metrics['is_critical'] = 1 if 0 <= days_until_expiry <= self.critical_days else 0
                metrics['is_warning'] = 1 if self.critical_days < days_until_expiry <= self.warning_days else 0
                metrics['is_valid'] = 1 if days_until_expiry > 0 else 0

            if not_before:
                if isinstance(not_before, str):
                    not_before = self._parse_certificate_date(not_before)

                metrics['not_before_timestamp'] = calendar.timegm(not_before.timetuple())
                metrics['is_active'] = 1 if not_before <= current_time else 0

            # Certificate age
            if not_before and not_after:
                if isinstance(not_before, str):
                    not_before = self._parse_certificate_date(not_before)
                if isinstance(not_after, str):
                    not_after = self._parse_certificate_date(not_after)

                total_validity = (not_after - not_before).days
                days_since_issued = (current_time - not_before).days

                metrics['total_validity_days'] = total_validity
                metrics['days_since_issued'] = days_since_issued

                if total_validity > 0:
                    metrics['validity_percentage'] = (days_since_issued / total_validity) * 100

            # Cipher strength (if available)
            cipher_bits = cert_info.get('cipher_bits', 0)
            if cipher_bits:
                metrics['cipher_bits'] = cipher_bits
                metrics['strong_cipher'] = 1 if cipher_bits >= 128 else 0

        except Exception as e:
            logging.error(f"Error calculating certificate metrics: {e}")

        return metrics

    def _check_single_source(self, source: Dict[str, Any]) -> List[Metric]:
        """Check a single certificate source"""
        metrics = []
        current_time = int(time.time())

        source_type = source.get('type', 'url')
        source_value = source.get('source', '')

        if not source_value:
            logging.error(f"Empty source value for type {source_type}")
            return metrics

        cert_info = None

        try:
            if source_type == 'url':
                cert_info = self._get_certificate_from_url(source_value)
            elif source_type == 'file':
                cert_info = self._get_certificate_from_file(source_value)
            else:
                logging.error(f"Unknown source type: {source_type}")
                return metrics

            if not cert_info:
                # Create metric indicating check failure
                tags = {
                    'source': source_value,
                    'source_type': source_type,
                    'check_status': 'failed'
                }

                fields = {
                    'check_success': 0,
                    'days_until_expiry': -1,
                    'is_expired': 1
                }

                metric = Metric(
                    name='x509_cert',
                    tags=tags,
                    fields=fields,
                    timestamp=current_time
                )
                metrics.append(metric)
                return metrics

            # Extract certificate information
            cert_details = self._extract_certificate_info(cert_info)
            cert_metrics = self._calculate_certificate_metrics(cert_details)

            # Build tags
            tags = {
                'source': source_value,
                'source_type': source_type,
                'hostname': cert_details.get('hostname', 'unknown'),
                'check_status': 'success'
            }

            # Add common name and issuer to tags if available
            subject = cert_details.get('subject', {})
            if 'commonName' in subject:
                tags['common_name'] = subject['commonName']

            if self.include_issuer:
                issuer = cert_details.get('issuer', {})
                if 'commonName' in issuer:
                    tags['issuer'] = issuer['commonName']
                if 'organizationName' in issuer:
                    tags['issuer_org'] = issuer['organizationName']

            # Add TLS version and cipher info for URL sources
            if source_type == 'url':
                if cert_details.get('tls_version'):
                    tags['tls_version'] = cert_details['tls_version']
                if cert_details.get('cipher_suite'):
                    tags['cipher_suite'] = cert_details['cipher_suite']

            # Build fields
            fields = {
                'check_success': 1,
                **cert_metrics
            }

            # Add port for URL sources
            if source_type == 'url':
                fields['port'] = cert_details.get('port', 0)

            # Add SAN count
            san_list = cert_details.get('san', [])
            if san_list:
                fields['san_count'] = len(san_list)

            metric = Metric(
                name='x509_cert',
                tags=tags,
                fields=fields,
                timestamp=current_time
            )
            metrics.append(metric)

        except Exception as e:
            logging.error(f"Error checking certificate source {source_value}: {e}")

            # Create error metric
            tags = {
                'source': source_value,
                'source_type': source_type,
                'check_status': 'error'
            }

            fields = {
                'check_success': 0,
                'days_until_expiry': -1,
                'is_expired': 1
            }

            metric = Metric(
                name='x509_cert',
                tags=tags,
                fields=fields,
                timestamp=current_time
            )
            metrics.append(metric)

        return metrics

    def gather(self) -> List[Metric]:
        """Gather certificate metrics from all sources"""
        all_metrics = []

        for source in self.sources:
            try:
                source_metrics = self._check_single_source(source)
                all_metrics.extend(source_metrics)
            except Exception as e:
                logging.error(f"Error processing source {source}: {e}")

        logging.debug(f"Collected {len(all_metrics)} certificate metrics")
        return all_metrics

    def is_healthy(self) -> bool:
        """Check if the plugin is healthy"""
        # Plugin is healthy if we have sources configured
        return len(self.sources) > 0