# plugins/outputs/elasticsearch_output.py
from elasticsearch import Elasticsearch
from elasticsearch.exceptions import ApiError
import logging
import json
from datetime import datetime, timezone
from typing import Optional, List
from base import Metric, OutputPlugin, REJECTED_STATUS, WriteError


class ElasticsearchOutputPlugin(OutputPlugin):
    def __init__(self, hosts: list, index_pattern: str = "telegrafpy-metrics-%Y.%m.%d",
                 timeout: int = 30, max_retries: int = 3, verify_certs: bool = True,
                 username: str = None, password: str = None,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 tls_ca_cert: Optional[str] = None, tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None, tls_insecure: bool = False):
        self.hosts = hosts
        self.index_pattern = index_pattern
        self.timeout = timeout
        self.max_retries = max_retries
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        try:
            # Configure authentication if provided
            auth = (username, password) if username and password else None

            self.client = Elasticsearch(
                hosts=hosts,
                request_timeout=timeout,   # 'timeout'/'http_auth' were removed in client 9
                max_retries=max_retries,
                retry_on_timeout=True,
                verify_certs=verify_certs and not tls_insecure,
                **{k: v for k, v in (("ca_certs", tls_ca_cert), ("client_cert", tls_cert), ("client_key", tls_key))
                   if v},
                basic_auth=auth
            )

            # Test connection
            if self.client.ping():
                logging.info(f"Connected to Elasticsearch: {hosts}")
                self.connected = True
            else:
                logging.error("Failed to connect to Elasticsearch")
                self.connected = False

        except Exception as e:
            logging.error(f"Failed to initialize Elasticsearch client: {e}")
            self.client = None
            self.connected = False

    def _get_index_name(self, timestamp: int = None):
        """Generate index name based on pattern and timestamp"""
        if timestamp:
            dt = datetime.fromtimestamp(timestamp)
        else:
            dt = datetime.now()
        return dt.strftime(self.index_pattern)

    def _prepare_document(self, metric: Metric):
        """Prepare metric for Elasticsearch indexing"""
        try:
            doc = {
                "@timestamp": datetime.fromtimestamp(metric.timestamp, tz=timezone.utc).isoformat(),
                "metric_name": metric.name,
                "tags": metric.tags,
                "fields": {},
                "timestamp": metric.timestamp
            }

            # Process fields with type validation
            for key, value in metric.fields.items():
                if isinstance(value, (int, float, bool, str)):
                    doc["fields"][key] = value
                elif value is None:
                    doc["fields"][key] = None
                else:
                    # Convert complex types to JSON string
                    try:
                        doc["fields"][key] = json.dumps(value)
                    except:
                        doc["fields"][key] = str(value)

            return doc

        except Exception as e:
            logging.error(f"Error preparing document for Elasticsearch: {e}")
            return None

    def write(self, metrics: list[Metric]):
        """Index metrics; raises when some were not stored. Documents that Elasticsearch
        refuses for good (e.g. a field type conflict) are logged and skipped."""
        if not metrics:
            return
        if not self.client:
            raise WriteError("Elasticsearch client could not be created, see the error at startup")

        prepared = [(metric, doc) for metric in metrics if (doc := self._prepare_document(metric))]
        if not prepared:
            return
        bulk_body = []
        for metric, doc in prepared:
            # (no "_type": mapping types are rejected since ES 8)
            bulk_body.append({"index": {"_index": self._get_index_name(metric.timestamp)}})
            bulk_body.append(doc)

        try:
            response = self.client.bulk(operations=bulk_body, refresh=False)
        except ApiError as e:
            if e.status_code in REJECTED_STATUS:
                logging.error(f"Elasticsearch refused {len(prepared)} metrics, skipped: {e}")
                return
            raise
        except Exception:
            self.connected = False
            raise
        self.connected = True

        if not response.get("errors"):
            logging.debug(f"Successfully indexed {len(prepared)} metrics to Elasticsearch")
            return

        # One result per document, in order. 429 and 5xx mean "not now", the rest "never".
        again, reason = [], ""
        for (metric, _), item in zip(prepared, response.get("items", [])):
            result = item.get("index", {})
            if "error" not in result:
                continue
            if result.get("status") == 429 or result.get("status", 0) >= 500:
                again.append(metric)
                reason = result["error"]
            else:
                logging.error(f"Elasticsearch refused {metric.name}, skipped: {result['error']}")
        if again:
            raise WriteError(f"Elasticsearch could not store {len(again)} of {len(prepared)} metrics: {reason}", again)

    def close(self):
        """Close the connections"""
        client, self.client = self.client, None
        if client:
            client.close()
