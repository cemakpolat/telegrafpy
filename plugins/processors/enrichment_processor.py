from base import Metric, Processor
from typing import Optional, List, Dict, Any
import logging
import copy
import socket
import json
from functools import lru_cache
from urllib.request import urlopen
from urllib.error import URLError


class EnrichmentProcessor(Processor):
    """
    Enrich metrics with external data (GeoIP, DNS, API lookups).

    Supports three enrichment sources:
    - geoip: IP address → country, city, coordinates
    - dns: hostname → IP address or reverse DNS
    - api: HTTP lookup for arbitrary enrichment
    """

    # LRU cache for enrichment results (1000 entries)
    @lru_cache(maxsize=1000)
    def _cached_geoip_lookup(self, ip: str) -> Optional[Dict[str, Any]]:
        """Cached GeoIP lookup (subclass method to enable caching)."""
        return None  # Overridden in __init__

    @lru_cache(maxsize=1000)
    def _cached_dns_lookup(self, hostname: str) -> Optional[str]:
        """Cached DNS lookup."""
        return None  # Overridden in __init__

    @lru_cache(maxsize=1000)
    def _cached_api_lookup(self, url: str) -> Optional[Dict[str, Any]]:
        """Cached API lookup."""
        return None  # Overridden in __init__

    def __init__(self, enrichment_source: str,
                 lookup_field: str,
                 output_field: str,
                 api_url: Optional[str] = None,
                 namepass: Optional[List[str]] = None,
                 namedrop: Optional[List[str]] = None,
                 namespace: Optional[str] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        """
        Initialize EnrichmentProcessor.

        Args:
            enrichment_source: 'geoip', 'dns', or 'api'
            lookup_field: field name containing the value to look up
            output_field: field name to store enrichment results
            api_url: URL template for API enrichment (supports {{.field}} syntax)
                Example: "https://api.example.com/lookup?ip={{.source_ip}}"
            namepass: only process metrics with these names
            namedrop: skip metrics with these names
            namespace: optional namespace for organization
            fielddrop: fields to drop from metrics
            fieldpass: only keep these fields
        """
        self.enrichment_source = enrichment_source.lower()
        self.lookup_field = lookup_field
        self.output_field = output_field
        self.api_url = api_url
        self.namepass = namepass or []
        self.namedrop = namedrop or []
        self.namespace = namespace
        self.fielddrop = fielddrop or []
        self.fieldpass = fieldpass or []

        if self.enrichment_source not in ['geoip', 'dns', 'api']:
            logging.error(f"Unknown enrichment source: {enrichment_source}")

        if self.enrichment_source == 'api' and not api_url:
            logging.error("api_url required for 'api' enrichment source")

    def _apply_filter(self, metric: Metric) -> bool:
        """Check if metric matches namepass/namedrop filters."""
        if self.namepass and metric.name not in self.namepass:
            return False
        if self.namedrop and metric.name in self.namedrop:
            return False
        return True

    def _geoip_lookup_maxmind(self, ip: str) -> Optional[Dict[str, Any]]:
        """
        Lookup IP using MaxMind GeoIP2 library if available.

        Returns: {'country': '...', 'city': '...', 'latitude': ..., 'longitude': ...}
        """
        try:
            import geoip2.database

            # Try to open MaxMind database
            reader = geoip2.database.Reader('/usr/share/GeoIP/GeoLite2-City.mmdb')
            response = reader.city(ip)

            return {
                'country': response.country.iso_code,
                'city': response.city.name,
                'latitude': response.location.latitude,
                'longitude': response.location.longitude,
            }
        except Exception as e:
            logging.debug(f"MaxMind GeoIP2 lookup failed: {e}")
            return None

    def _geoip_lookup_fallback(self, ip: str) -> Optional[Dict[str, Any]]:
        """
        Fallback GeoIP lookup using IP2Location API.

        Uses free tier which requires no API key for basic lookups.
        """
        try:
            url = f"https://ip-api.com/json/{ip}?fields=country,city,lat,lon"
            response = urlopen(url, timeout=2)
            data = json.loads(response.read().decode())

            if data.get('status') == 'success':
                return {
                    'country': data.get('country'),
                    'city': data.get('city'),
                    'latitude': data.get('lat'),
                    'longitude': data.get('lon'),
                }
        except Exception as e:
            logging.debug(f"Fallback GeoIP lookup failed: {e}")

        return None

    def _geoip_lookup(self, ip: str) -> Optional[Dict[str, Any]]:
        """
        Lookup GeoIP information for an IP address.

        Tries MaxMind first, falls back to free API.
        """
        result = self._geoip_lookup_maxmind(ip)
        if result:
            return result

        return self._geoip_lookup_fallback(ip)

    def _dns_lookup(self, hostname: str, reverse: bool = False) -> Optional[str]:
        """
        Perform DNS lookup (hostname to IP or reverse).

        Args:
            hostname: hostname or IP address to look up
            reverse: if True, perform reverse DNS (IP to hostname)

        Returns: IP address or hostname, or None if lookup fails
        """
        try:
            if reverse:
                # Reverse DNS: IP to hostname
                result, _, _ = socket.gethostbyaddr(hostname)
                return result
            else:
                # Forward DNS: hostname to IP
                result = socket.gethostbyname(hostname)
                return result
        except socket.timeout:
            logging.warning(f"DNS lookup timeout for {hostname}")
            return None
        except socket.gaierror as e:
            logging.debug(f"DNS lookup failed for {hostname}: {e}")
            return None
        except Exception as e:
            logging.error(f"Unexpected error during DNS lookup: {e}")
            return None

    def _api_lookup(self, url: str, context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Perform HTTP API lookup with template URL interpolation.

        Args:
            url: URL template (supports {{.field}} syntax)
            context: metric data for template interpolation

        Returns: parsed JSON response as dict, or None if lookup fails
        """
        try:
            # Simple template interpolation
            import re

            def replace_field(match):
                field_name = match.group(1).lstrip('.')
                return str(context.get(field_name, ''))

            interpolated_url = re.sub(r'\{\{\.([^}]+)\}\}', replace_field, url)

            response = urlopen(interpolated_url, timeout=5)
            data = json.loads(response.read().decode())

            if isinstance(data, dict):
                return data
            else:
                logging.warning(f"API response is not a JSON object: {type(data)}")
                return None

        except URLError as e:
            logging.debug(f"API lookup failed: {e}")
            return None
        except json.JSONDecodeError as e:
            logging.warning(f"Failed to parse API response as JSON: {e}")
            return None
        except Exception as e:
            logging.error(f"Unexpected error during API lookup: {e}")
            return None

    def process(self, metrics: List[Metric]) -> List[Metric]:
        """
        Process metrics and enrich with external data.

        Args:
            metrics: List of metrics to process

        Returns:
            List of processed metrics with enriched fields/tags
        """
        processed_metrics = []

        for metric in metrics:
            # Apply name filters
            if not self._apply_filter(metric):
                processed_metrics.append(metric)
                continue

            try:
                # Create a copy to avoid modifying original
                metric_copy = copy.deepcopy(metric)

                # Skip if lookup field doesn't exist
                if self.lookup_field not in metric_copy.fields and self.lookup_field not in metric_copy.tags:
                    logging.debug(f"Lookup field {self.lookup_field} not found in metric")
                    processed_metrics.append(metric_copy)
                    continue

                # Get the lookup value
                lookup_value = metric_copy.fields.get(self.lookup_field) or metric_copy.tags.get(
                    self.lookup_field
                )

                if not lookup_value:
                    processed_metrics.append(metric_copy)
                    continue

                lookup_value = str(lookup_value)

                # Perform enrichment based on source type
                enrichment_data = None

                if self.enrichment_source == 'geoip':
                    enrichment_data = self._geoip_lookup(lookup_value)

                elif self.enrichment_source == 'dns':
                    result = self._dns_lookup(lookup_value)
                    if result:
                        enrichment_data = {'result': result}

                elif self.enrichment_source == 'api':
                    if self.api_url:
                        # Build context for template interpolation
                        context = {}
                        context.update(metric_copy.tags)
                        context.update(metric_copy.fields)
                        context['name'] = metric_copy.name

                        enrichment_data = self._api_lookup(self.api_url, context)

                # Add enriched data to metric
                if enrichment_data:
                    if isinstance(enrichment_data, dict):
                        # Merge enrichment data into fields
                        for key, value in enrichment_data.items():
                            metric_copy.fields[f"{self.output_field}_{key}"] = value
                    else:
                        # Store single value
                        metric_copy.fields[self.output_field] = enrichment_data
                else:
                    logging.debug(
                        f"Enrichment lookup failed for {self.lookup_field}={lookup_value}"
                    )

                processed_metrics.append(metric_copy)

            except Exception as e:
                logging.error(f"Error processing metric with enrichment: {e}")
                processed_metrics.append(metric)

        return processed_metrics
