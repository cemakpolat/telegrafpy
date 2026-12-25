# plugins/inputs/jenkins_input.py
from typing import Any, Dict, List, Optional
import requests
from base import InputPlugin, Metric, hide_secrets
from plugins.http_tools import http_auth, requests_tls

RESULTS = {"SUCCESS": 0, "FAILURE": 1, "NOT_BUILT": 2, "UNSTABLE": 3, "ABORTED": 4}
NODES = "busyExecutors,totalExecutors,computer[displayName,offline,numExecutors,monitorData[*]]"
JOB = "name,lastCompletedBuild[number,result,duration,timestamp]"


class JenkinsInput(InputPlugin):
    """Nodes of a Jenkins server and the last completed build of every job"""

    def __init__(self, url: str, username: Optional[str] = None, password: Optional[str] = None, timeout: float = 10,
                 folder_depth: int = 4, tls_ca_cert: Optional[str] = None, tls_cert: Optional[str] = None,
                 tls_key: Optional[str] = None, tls_insecure: bool = False):
        """password: better an API token. folder_depth: how many levels of folders to look into"""
        self.url, self.timeout = url.rstrip("/"), timeout
        self.auth = http_auth(username, password)
        self.options = requests_tls(tls_ca_cert, tls_cert, tls_key, tls_insecure)
        self.jobs = f"jobs[{JOB}]"
        for _ in range(folder_depth):
            self.jobs = f"jobs[{JOB},{self.jobs}]"

    def _get(self, path: str, tree: str) -> Dict[str, Any]:
        response = requests.get(f"{self.url}{path}/api/json", params={"tree": tree}, auth=self.auth,
                                timeout=self.timeout, **self.options)
        response.raise_for_status()
        return response.json()

    def gather(self) -> List[Metric]:
        source = {"source": hide_secrets(self.url)}
        nodes = self._get("/computer", NODES)
        metrics = [Metric("jenkins", source, {"busy_executors": nodes.get("busyExecutors", 0),
                                              "total_executors": nodes.get("totalExecutors", 0)})]
        for node in nodes.get("computer", []):
            fields = {"online": int(not node.get("offline")), "num_executors": node.get("numExecutors", 0)}
            monitors = node.get("monitorData") or {}
            for name, monitor, key in (("disk_available", "DiskSpaceMonitor", "size"),
                                       ("temp_available", "TemporarySpaceMonitor", "size"),
                                       ("memory_available", "SwapSpaceMonitor", "availablePhysicalMemory"),
                                       ("swap_available", "SwapSpaceMonitor", "availableSwapSpace"),
                                       ("response_time", "ResponseTimeMonitor", "average")):
                value = (monitors.get(f"hudson.node_monitors.{monitor}") or {}).get(key)
                if value is not None:
                    fields[name] = value
            metrics.append(Metric("jenkins_node", {**source, "node_name": node["displayName"]}, fields))
        self._add_jobs(metrics, source, self._get("", self.jobs).get("jobs", []), "")
        return metrics

    def _add_jobs(self, metrics: List[Metric], source: Dict[str, str], jobs: List[Dict[str, Any]], folder: str):
        for job in jobs:
            build = job.get("lastCompletedBuild")
            if build:
                result = build.get("result") or "NOT_BUILT"
                metrics.append(Metric(
                    "jenkins_job", {**source, "name": job["name"], "parents": folder, "result": result},
                    {"number": build["number"], "duration": build["duration"], "result_code": RESULTS.get(result, 2),
                     "finished": (build["timestamp"] + build["duration"]) // 1000}))
            self._add_jobs(metrics, source, job.get("jobs") or [], f"{folder}/{job['name']}".lstrip("/"))
