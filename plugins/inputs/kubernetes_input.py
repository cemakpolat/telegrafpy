"""
Kubernetes Input Plugin
Collects metrics from Kubernetes clusters including nodes, pods, services, and deployments
"""

import asyncio
import logging
import time
from typing import List, Dict, Any, Optional
from base import InputPlugin, Metric, ReadError, read_result
import json


class KubernetesInput(InputPlugin):
    """
    Kubernetes metrics collection plugin

    Features:
    - Node metrics (CPU, memory, disk, network)
    - Pod metrics and status
    - Container resource usage
    - Service and deployment status
    - Cluster-wide resource utilization
    - Custom resource monitoring
    """

    own_settings = ("namespace",)  # the cluster's namespace, not the filter on metric names

    def __init__(self,
                 interval: int = 60,
                 kubeconfig_path: Optional[str] = None,
                 k8s_namespace: Optional[str] = None,
                 node_metrics: bool = True,
                 pod_metrics: bool = True,
                 container_metrics: bool = True,
                 service_metrics: bool = True,
                 deployment_metrics: bool = True,
                 resource_quotas: bool = True,
                 custom_resources: List[str] = None,
                 label_selectors: Dict[str, str] = None,
                 field_selectors: Dict[str, str] = None,
                 include_labels: List[str] = None,
                 include_annotations: List[str] = None,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        """
        Initialize Kubernetes input plugin

        Args:
            interval: Collection interval in seconds
            kubeconfig_path: Path to kubeconfig file (None for in-cluster)
            k8s_namespace: Target Kubernetes namespace (None for all namespaces)
            node_metrics: Collect node metrics
            pod_metrics: Collect pod metrics
            container_metrics: Collect container metrics
            service_metrics: Collect service metrics
            deployment_metrics: Collect deployment metrics
            resource_quotas: Collect resource quota metrics
            custom_resources: Custom resources to count, as "group/version/plural"
            label_selectors: Only pods, services and deployments with these labels
            field_selectors: Only pods matching these fields, e.g. {"spec.nodeName": "n1"}
            include_labels: Labels to include in metrics
            include_annotations: Annotations to include in metrics
            namespace: Same as k8s_namespace
            namedrop: Optional name drop filter
            fielddrop: Optional field drop filter
            fieldpass: Optional field pass filter
        """
        self.interval = interval

        self.kubeconfig_path = kubeconfig_path
        self.namespace = k8s_namespace or namespace or None  # None: all namespaces
        self.node_metrics = node_metrics
        self.pod_metrics = pod_metrics
        self.container_metrics = container_metrics
        self.service_metrics = service_metrics
        self.deployment_metrics = deployment_metrics
        self.resource_quotas = resource_quotas
        self.custom_resources = custom_resources or []
        self.label_selectors = label_selectors or {}
        self.field_selectors = field_selectors or {}
        self.include_labels = set(include_labels or ['app', 'version', 'component', 'tier'])
        self.include_annotations = set(include_annotations or [])

        # Field filtering parameters
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        # Kubernetes clients
        self.core_client = None
        self.apps_client = None
        self.metrics_client = None
        self.custom_objects_client = None

        # Initialize clients
        self._initialize_clients()

        logging.info(f"Kubernetes input plugin initialized for namespace: {self.namespace or 'all'}")

    def _initialize_clients(self):
        """Initialize Kubernetes API clients"""
        try:
            from kubernetes import client, config

            # Load configuration
            if self.kubeconfig_path:
                config.load_kube_config(config_file=self.kubeconfig_path)
                logging.info(f"Loaded kubeconfig from {self.kubeconfig_path}")
            else:
                try:
                    # Try in-cluster configuration first
                    config.load_incluster_config()
                    logging.info("Loaded in-cluster Kubernetes configuration")
                except config.ConfigException:
                    # Fall back to local kubeconfig
                    config.load_kube_config()
                    logging.info("Loaded local kubeconfig")

            # Initialize clients
            self.core_client = client.CoreV1Api()
            self.apps_client = client.AppsV1Api()
            self.custom_objects_client = client.CustomObjectsApi()

            # Try to initialize metrics client
            try:
                from kubernetes.client.api import custom_objects_api
                self.metrics_client = custom_objects_api.CustomObjectsApi()
            except ImportError:
                logging.warning("Metrics API not available")

            logging.info("Kubernetes API clients initialized successfully")

        except ImportError as e:
            logging.error("kubernetes library is required for Kubernetes input plugin")
            raise e
        except Exception as e:
            logging.error(f"Failed to initialize Kubernetes clients: {e}")
            raise e

    def _list(self, client, kind: str, **filters):
        """All objects of a kind, in the configured namespace or in every namespace"""
        filters = {k: v for k, v in filters.items() if v}
        if self.namespace:
            return getattr(client, f"list_namespaced_{kind}")(self.namespace, **filters).items
        return getattr(client, f"list_{kind}_for_all_namespaces")(**filters).items

    @staticmethod
    def _selector(wanted: Dict[str, str]) -> str:
        return ",".join(f"{key}={value}" for key, value in wanted.items())

    def _extract_labels_and_annotations(self, metadata) -> Dict[str, str]:
        """Extract relevant labels and annotations from metadata"""
        tags = {}

        # Add labels
        if metadata.labels:
            for label_key, label_value in metadata.labels.items():
                if label_key in self.include_labels or not self.include_labels:
                    tags[f"label_{label_key}"] = str(label_value)

        # Add annotations
        if metadata.annotations:
            for annotation_key, annotation_value in metadata.annotations.items():
                if annotation_key in self.include_annotations:
                    tags[f"annotation_{annotation_key}"] = str(annotation_value)

        return tags

    def _collect_node_metrics(self) -> List[Metric]:
        """Collect node metrics"""
        if not self.node_metrics or not self.core_client:
            return []

        metrics = []
        current_time = int(time.time())

        try:
            # Get nodes
            nodes = self.core_client.list_node()

            for node in nodes.items:
                node_name = node.metadata.name

                # Base tags
                tags = {
                    'node_name': node_name,
                    'cluster': 'kubernetes',
                    'resource_type': 'node'
                }

                # Add labels and annotations
                tags.update(self._extract_labels_and_annotations(node.metadata))

                # Node status metrics
                node_status = node.status
                fields = {}

                # Capacity and allocatable resources
                if node_status.capacity:
                    fields['capacity_cpu_cores'] = self._parse_cpu(node_status.capacity.get('cpu', '0'))
                    fields['capacity_memory_bytes'] = self._parse_memory(node_status.capacity.get('memory', '0'))
                    fields['capacity_pods'] = int(node_status.capacity.get('pods', '0'))

                if node_status.allocatable:
                    fields['allocatable_cpu_cores'] = self._parse_cpu(node_status.allocatable.get('cpu', '0'))
                    fields['allocatable_memory_bytes'] = self._parse_memory(node_status.allocatable.get('memory', '0'))
                    fields['allocatable_pods'] = int(node_status.allocatable.get('pods', '0'))

                # Node conditions
                if node_status.conditions:
                    for condition in node_status.conditions:
                        condition_name = condition.type.lower().replace(' ', '_')
                        fields[f'condition_{condition_name}'] = 1 if condition.status == 'True' else 0

                # Node info
                if node_status.node_info:
                    node_info = node_status.node_info
                    tags['os_image'] = node_info.os_image or 'unknown'
                    tags['kernel_version'] = node_info.kernel_version or 'unknown'
                    tags['container_runtime'] = node_info.container_runtime_version or 'unknown'
                    tags['kubelet_version'] = node_info.kubelet_version or 'unknown'

                if fields:
                    metric = Metric(
                        name='kubernetes_node',
                        tags=tags,
                        fields=fields,
                        timestamp=current_time
                    )
                    metrics.append(metric)

        except Exception as e:
            raise ReadError(f"Error collecting node metrics: {e}", metrics) from e

        return metrics

    def _collect_pod_metrics(self) -> List[Metric]:
        """Collect pod metrics"""
        if not self.pod_metrics or not self.core_client:
            return []

        metrics = []
        current_time = int(time.time())

        try:
            # Get pods
            pods = self._list(self.core_client, "pod",
                              label_selector=self._selector(self.label_selectors), field_selector=self._selector(self.field_selectors))

            for pod in pods:
                pod_name = pod.metadata.name
                namespace = pod.metadata.namespace

                # Base tags
                tags = {
                    'pod_name': pod_name,
                    'namespace': namespace,
                    'cluster': 'kubernetes',
                    'resource_type': 'pod'
                }

                # Add labels and annotations
                tags.update(self._extract_labels_and_annotations(pod.metadata))

                # Pod status metrics
                pod_status = pod.status
                fields = {}

                # Pod phase
                if pod_status.phase:
                    tags['phase'] = pod_status.phase.lower()
                    fields['phase_running'] = 1 if pod_status.phase == 'Running' else 0
                    fields['phase_pending'] = 1 if pod_status.phase == 'Pending' else 0
                    fields['phase_failed'] = 1 if pod_status.phase == 'Failed' else 0
                    fields['phase_succeeded'] = 1 if pod_status.phase == 'Succeeded' else 0

                # Container status
                if pod_status.container_statuses:
                    total_containers = len(pod_status.container_statuses)
                    ready_containers = sum(1 for cs in pod_status.container_statuses if cs.ready)
                    fields['containers_total'] = total_containers
                    fields['containers_ready'] = ready_containers
                    fields['containers_not_ready'] = total_containers - ready_containers

                # Pod conditions
                if pod_status.conditions:
                    for condition in pod_status.conditions:
                        condition_name = condition.type.lower().replace(' ', '_')
                        fields[f'condition_{condition_name}'] = 1 if condition.status == 'True' else 0

                # Resource requests and limits
                if pod.spec.containers:
                    total_cpu_requests = 0.0  # InfluxDB refuses a field that is an integer only at times
                    total_memory_requests = 0
                    total_cpu_limits = 0.0
                    total_memory_limits = 0

                    for container in pod.spec.containers:
                        if container.resources:
                            if container.resources.requests:
                                cpu_req = container.resources.requests.get('cpu', '0')
                                mem_req = container.resources.requests.get('memory', '0')
                                total_cpu_requests += self._parse_cpu(cpu_req)
                                total_memory_requests += self._parse_memory(mem_req)

                            if container.resources.limits:
                                cpu_limit = container.resources.limits.get('cpu', '0')
                                mem_limit = container.resources.limits.get('memory', '0')
                                total_cpu_limits += self._parse_cpu(cpu_limit)
                                total_memory_limits += self._parse_memory(mem_limit)

                    fields['cpu_requests_cores'] = total_cpu_requests
                    fields['memory_requests_bytes'] = total_memory_requests
                    fields['cpu_limits_cores'] = total_cpu_limits
                    fields['memory_limits_bytes'] = total_memory_limits

                if fields:
                    metric = Metric(
                        name='kubernetes_pod',
                        tags=tags,
                        fields=fields,
                        timestamp=current_time
                    )
                    metrics.append(metric)

        except Exception as e:
            raise ReadError(f"Error collecting pod metrics: {e}", metrics) from e

        return metrics

    def _collect_service_metrics(self) -> List[Metric]:
        """Collect service metrics"""
        if not self.service_metrics or not self.core_client:
            return []

        metrics = []
        current_time = int(time.time())

        try:
            # Get services
            services = self._list(self.core_client, "service",
                              label_selector=self._selector(self.label_selectors))

            for service in services:
                service_name = service.metadata.name
                namespace = service.metadata.namespace

                # Base tags
                tags = {
                    'service_name': service_name,
                    'namespace': namespace,
                    'cluster': 'kubernetes',
                    'resource_type': 'service'
                }

                # Add labels and annotations
                tags.update(self._extract_labels_and_annotations(service.metadata))

                # Service type
                if service.spec.type:
                    tags['service_type'] = service.spec.type

                # Service metrics
                fields = {}

                # Port information
                if service.spec.ports:
                    fields['ports_count'] = len(service.spec.ports)

                # Selector information
                if service.spec.selector:
                    fields['has_selector'] = 1
                    fields['selector_labels_count'] = len(service.spec.selector)
                else:
                    fields['has_selector'] = 0

                metric = Metric(
                    name='kubernetes_service',
                    tags=tags,
                    fields=fields,
                    timestamp=current_time
                )
                metrics.append(metric)

        except Exception as e:
            raise ReadError(f"Error collecting service metrics: {e}", metrics) from e

        return metrics

    def _collect_deployment_metrics(self) -> List[Metric]:
        """Collect deployment metrics"""
        if not self.deployment_metrics or not self.apps_client:
            return []

        metrics = []
        current_time = int(time.time())

        try:
            # Get deployments
            deployments = self._list(self.apps_client, "deployment",
                              label_selector=self._selector(self.label_selectors))

            for deployment in deployments:
                deployment_name = deployment.metadata.name
                namespace = deployment.metadata.namespace

                # Base tags
                tags = {
                    'deployment_name': deployment_name,
                    'namespace': namespace,
                    'cluster': 'kubernetes',
                    'resource_type': 'deployment'
                }

                # Add labels and annotations
                tags.update(self._extract_labels_and_annotations(deployment.metadata))

                # Deployment status metrics
                fields = {}

                if deployment.spec:
                    fields['replicas_desired'] = deployment.spec.replicas or 0

                if deployment.status:
                    fields['replicas_available'] = deployment.status.available_replicas or 0
                    fields['replicas_ready'] = deployment.status.ready_replicas or 0
                    fields['replicas_updated'] = deployment.status.updated_replicas or 0
                    fields['replicas_unavailable'] = deployment.status.unavailable_replicas or 0

                    # Calculate health percentage
                    desired = fields['replicas_desired']
                    available = fields['replicas_available']
                    if desired > 0:
                        fields['health_percentage'] = (available / desired) * 100
                    else:
                        fields['health_percentage'] = 100.0

                metric = Metric(
                    name='kubernetes_deployment',
                    tags=tags,
                    fields=fields,
                    timestamp=current_time
                )
                metrics.append(metric)

        except Exception as e:
            raise ReadError(f"Error collecting deployment metrics: {e}", metrics) from e

        return metrics

    def _collect_container_metrics(self) -> List[Metric]:
        """State, restarts and requested resources of each container"""
        metrics = []
        try:
            for pod in self._list(self.core_client, "pod",
                                  label_selector=self._selector(self.label_selectors),
                                  field_selector=self._selector(self.field_selectors)):
                specs = {c.name: c.resources for c in pod.spec.containers or []}
                for status in pod.status.container_statuses or []:
                    resources = specs.get(status.name)
                    requests = (resources and resources.requests) or {}
                    limits = (resources and resources.limits) or {}
                    metrics.append(Metric(
                        name='kubernetes_container',
                        tags={'container_name': status.name, 'pod_name': pod.metadata.name,
                              'namespace': pod.metadata.namespace, 'cluster': 'kubernetes',
                              'resource_type': 'container', 'image': status.image or 'unknown'},
                        fields={'ready': int(bool(status.ready)),
                                'running': int(bool(status.state and status.state.running)),
                                'restarts': status.restart_count or 0,
                                'cpu_requests_cores': self._parse_cpu(requests.get('cpu', '0')),
                                'memory_requests_bytes': self._parse_memory(requests.get('memory', '0')),
                                'cpu_limits_cores': self._parse_cpu(limits.get('cpu', '0')),
                                'memory_limits_bytes': self._parse_memory(limits.get('memory', '0'))}))
        except Exception as e:
            raise ReadError(f"Error collecting container metrics: {e}", metrics) from e
        return metrics

    def _collect_resource_quotas(self) -> List[Metric]:
        """Hard limit and current use of every resource quota"""
        metrics = []
        try:
            for quota in self._list(self.core_client, "resource_quota"):
                fields = {}
                for kind, amounts in (('hard', quota.status.hard), ('used', quota.status.used)):
                    for resource, amount in (amounts or {}).items():
                        # Same number format for all: "10", "500m", "4Gi"
                        fields[f"{kind}_{resource}"] = self._parse_quantity(amount)
                if fields:
                    metrics.append(Metric(
                        name='kubernetes_resource_quota',
                        tags={'quota_name': quota.metadata.name, 'namespace': quota.metadata.namespace,
                              'cluster': 'kubernetes', 'resource_type': 'resource_quota'},
                        fields=fields))
        except Exception as e:
            raise ReadError(f"Error collecting resource quotas: {e}", metrics) from e
        return metrics

    def _collect_custom_resources(self) -> List[Metric]:
        """Number of objects of each configured custom resource"""
        metrics, errors = [], []
        for resource in self.custom_resources:
            try:
                group, version, plural = resource.split('/')
                if self.namespace:
                    found = self.custom_objects_client.list_namespaced_custom_object(
                        group, version, self.namespace, plural)
                else:
                    found = self.custom_objects_client.list_cluster_custom_object(group, version, plural)
                metrics.append(Metric(
                    name='kubernetes_custom_resource',
                    tags={'resource': plural, 'group': group, 'cluster': 'kubernetes',
                          'namespace': self.namespace or 'all', 'resource_type': 'custom_resource'},
                    fields={'count': len(found['items'])}))
            except Exception as e:
                errors.append(f"Error collecting custom resource '{resource}' "
                              f"(expected \"group/version/plural\"): {e}")
        return read_result(metrics, errors)

    @staticmethod
    def _parse_quantity(quantity: str) -> float:
        """Kubernetes quantity ("500m", "4Gi", "1e3") as a number. Suffixes are
        case-sensitive: "m" is a thousandth, "M" a million."""
        units = {'Ki': 2**10, 'Mi': 2**20, 'Gi': 2**30, 'Ti': 2**40, 'Pi': 2**50, 'Ei': 2**60,
                 'n': 1e-9, 'u': 1e-6, 'm': 1e-3,
                 'k': 10**3, 'K': 10**3, 'M': 10**6, 'G': 10**9, 'T': 10**12, 'P': 10**15, 'E': 10**18}
        quantity = str(quantity or '0')
        for suffix, factor in units.items():
            if quantity.endswith(suffix):
                return float(quantity[:-len(suffix)]) * factor
        return float(quantity)

    def _parse_cpu(self, quantity: str) -> float:
        """CPU quantity in cores"""
        return self._parse_quantity(quantity)

    def _parse_memory(self, quantity: str) -> int:
        """Memory quantity in bytes"""
        return int(self._parse_quantity(quantity))

    def gather(self) -> List[Metric]:
        """Gather all Kubernetes metrics"""
        metrics, errors = [], []
        for wanted, collect in (
                (self.node_metrics, self._collect_node_metrics),
                (self.pod_metrics, self._collect_pod_metrics),
                (self.service_metrics, self._collect_service_metrics),
                (self.deployment_metrics, self._collect_deployment_metrics),
                (self.container_metrics, self._collect_container_metrics),
                (self.resource_quotas, self._collect_resource_quotas),
                (True, self._collect_custom_resources)):
            if not wanted:
                continue
            try:
                metrics.extend(collect())
            except ReadError as e:
                logging.error(str(e))
                metrics.extend(e.metrics)
                errors.append(str(e))

        logging.debug(f"Collected {len(metrics)} Kubernetes metrics")
        return read_result(metrics, errors)

    def is_healthy(self) -> bool:
        """Check if the plugin is healthy"""
        try:
            if self.core_client:
                # Test API connectivity
                self.core_client.get_api_resources()
                return True
        except Exception as e:
            logging.error(f"Kubernetes plugin health check failed: {e}")

        return False