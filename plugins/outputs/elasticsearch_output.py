# plugins/outputs/elasticsearch_output.py
from elasticsearch import Elasticsearch
from elasticsearch.exceptions import ConnectionError, RequestError, TransportError
import logging
import json
from datetime import datetime, timezone
from typing import Optional, List
from base import Metric, OutputPlugin


class ElasticsearchOutputPlugin(OutputPlugin):
    def __init__(self, hosts: list, index_pattern: str = "telegrafpy-metrics-%Y.%m.%d",
                 timeout: int = 30, max_retries: int = 3, verify_certs: bool = True,
                 username: str = None, password: str = None,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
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
                verify_certs=verify_certs,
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
        # Only a missing client is fatal: a failed ping or an earlier connection
        # error must not disable the output for good
        if not self.client:
            logging.warning("Elasticsearch client not initialized, skipping metrics")
            return

        if not metrics:
            return

        try:
            # Prepare bulk operations
            bulk_body = []

            for metric in metrics:
                try:
                    doc = self._prepare_document(metric)
                    if doc:
                        index_name = self._get_index_name(metric.timestamp)

                        # Add index operation
                        # (no "_type": mapping types are rejected since ES 8)
                        bulk_body.append({"index": {"_index": index_name}})
                        bulk_body.append(doc)

                except Exception as e:
                    logging.error(f"Error preparing metric for bulk insert: {e}")

            if bulk_body:
                try:
                    # Perform bulk insert
                    response = self.client.bulk(operations=bulk_body, refresh=False)
                    self.connected = True

                    # Check for errors in response
                    if response.get("errors"):
                        error_count = 0
                        for item in response.get("items", []):
                            if "index" in item and "error" in item["index"]:
                                error_count += 1
                                logging.error(f"Elasticsearch index error: {item['index']['error']}")

                        if error_count > 0:
                            logging.warning(f"{error_count} documents failed to index")

                    successful = len(bulk_body) // 2 - response.get("errors", 0)
                    logging.debug(f"Successfully indexed {successful} metrics to Elasticsearch")

                except ConnectionError as e:
                    logging.error(f"Elasticsearch connection error: {e}")
                    self.connected = False

                except RequestError as e:
                    logging.error(f"Elasticsearch request error: {e}")

                except TransportError as e:
                    logging.error(f"Elasticsearch transport error: {e}")

                except Exception as e:
                    logging.error(f"Unexpected error writing to Elasticsearch: {e}")

        except Exception as e:
            logging.error(f"Failed to write metrics to Elasticsearch: {e}")