# plugins/inputs/gpu_input.py
"""
GPU Metrics Input Plugin
Collects metrics from NVIDIA GPUs (nvidia-smi) and AMD GPUs (rocm-smi)
"""

import subprocess
import logging
import re
import threading
from typing import Optional, List, Dict, Any
from base import Metric, InputPlugin

logger = logging.getLogger(__name__)


class GPUInput(InputPlugin):
    """
    GPU metrics collection plugin for NVIDIA and AMD GPUs.

    Features:
    - NVIDIA GPU metrics via nvidia-smi
    - AMD GPU metrics via rocm-smi
    - Per-GPU metrics: temperature, power, memory, utilization
    - Running compute applications tracking
    - Automatic GPU type detection
    - Graceful degradation if GPU tools unavailable
    """

    def __init__(self,
                 gpu_type: Optional[str] = None,
                 gpu_indices: Optional[List[int]] = None,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        """
        Initialize GPU input plugin.

        Args:
            gpu_type: "nvidia", "amd", or None for auto-detection
            gpu_indices: List of GPU indices to monitor (None for all)
            namespace: Optional namespace for metrics
            namedrop: Optional name drop filter
            fielddrop: Optional field drop filter
            fieldpass: Optional field pass filter
        """
        self.gpu_type = gpu_type
        self.gpu_indices = gpu_indices
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass
        self._lock = threading.RLock()

        # Detect GPU type if not specified
        if not self.gpu_type:
            self.gpu_type = self._detect_gpu_type()

        if self.gpu_type:
            logger.info(f"GPUInput initialized for {self.gpu_type} GPUs")
        else:
            logger.warning("No GPU support detected (nvidia-smi or rocm-smi not available)")

    def _detect_gpu_type(self) -> Optional[str]:
        """Detect available GPU type (nvidia or amd)."""
        try:
            subprocess.run(["nvidia-smi"], capture_output=True, timeout=5)
            return "nvidia"
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

        try:
            subprocess.run(["rocm-smi"], capture_output=True, timeout=5)
            return "amd"
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

        return None

    def _gather_nvidia_metrics(self) -> List[Metric]:
        """Gather metrics from NVIDIA GPUs via nvidia-smi."""
        metrics = []

        try:
            # Query format: gpu_index, gpu_name, temperature, power draw, memory used/total, utilization
            query_format = "index,name,temperature.gpu,power.draw,memory.used,memory.total,utilization.gpu,compute_apps"
            cmd = ["nvidia-smi", "--query-gpu=" + query_format, "--format=csv,nounits,noheader"]

            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)

            if result.returncode != 0:
                logger.error(f"nvidia-smi failed: {result.stderr}")
                return metrics

            for line in result.stdout.strip().split('\n'):
                if not line.strip():
                    continue

                try:
                    parts = [p.strip() for p in line.split(',')]
                    if len(parts) < 8:
                        continue

                    gpu_index = parts[0]
                    gpu_name = parts[1]

                    # Skip if filtering by indices
                    if self.gpu_indices and int(gpu_index) not in self.gpu_indices:
                        continue

                    # Parse numeric fields with error handling
                    temp = self._parse_float(parts[2])
                    power = self._parse_float(parts[3])
                    mem_used = self._parse_float(parts[4])
                    mem_total = self._parse_float(parts[5])
                    util = self._parse_float(parts[6])
                    compute_apps = self._parse_int(parts[7]) if len(parts) > 7 else 0

                    fields = {}
                    if temp is not None:
                        fields['temperature_c'] = temp
                    if power is not None:
                        fields['power_usage_w'] = power
                    if mem_used is not None:
                        fields['memory_used_mb'] = mem_used
                    if mem_total is not None:
                        fields['memory_total_mb'] = mem_total
                    if util is not None:
                        fields['utilization_percent'] = util
                    if compute_apps is not None:
                        fields['compute_apps'] = compute_apps

                    if fields:
                        metric = Metric(
                            name="gpu_metrics",
                            tags={
                                "gpu_index": gpu_index,
                                "gpu_type": "nvidia",
                                "gpu_name": gpu_name,
                            },
                            fields=fields,
                        )
                        metrics.append(metric)

                except (ValueError, IndexError) as e:
                    logger.warning(f"Failed to parse NVIDIA GPU line: {line}, error: {e}")
                    continue

        except subprocess.TimeoutExpired:
            logger.error("nvidia-smi timed out")
        except FileNotFoundError:
            logger.warning("nvidia-smi not found")
        except Exception as e:
            logger.error(f"Error gathering NVIDIA GPU metrics: {e}")

        return metrics

    def _gather_amd_metrics(self) -> List[Metric]:
        """Gather metrics from AMD GPUs via rocm-smi."""
        metrics = []

        try:
            cmd = ["rocm-smi"]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)

            if result.returncode != 0:
                logger.error(f"rocm-smi failed: {result.stderr}")
                return metrics

            # Parse rocm-smi output which has a tabular format
            lines = result.stdout.strip().split('\n')
            if len(lines) < 3:
                return metrics

            # rocm-smi output is a table with headers on first lines
            # GPU Index: 0, Card serial number: ..., etc
            gpu_sections = {}
            current_gpu = None

            for line in lines:
                if "GPU" in line and "Index" in line:
                    # Extract GPU index from lines like "GPU Index: 0"
                    match = re.search(r"GPU\s+Index:\s+(\d+)", line)
                    if match:
                        current_gpu = match.group(1)
                        gpu_sections[current_gpu] = {}
                elif current_gpu and ":" in line:
                    # Parse key: value pairs
                    key, value = line.split(":", 1)
                    key = key.strip().lower()
                    value = value.strip()
                    gpu_sections[current_gpu][key] = value

            # Extract metrics from parsed data
            for gpu_index, data in gpu_sections.items():
                if self.gpu_indices and int(gpu_index) not in self.gpu_indices:
                    continue

                fields = {}

                # Extract temperature (usually in format like "40.0'C")
                temp_raw = data.get("temperature (soc)", data.get("gpu temperature", None))
                if temp_raw:
                    temp = self._parse_float(temp_raw)
                    if temp is not None:
                        fields['temperature_c'] = temp

                # Extract power
                power_raw = data.get("sclk", data.get("power", None))
                if power_raw:
                    power = self._parse_float(power_raw)
                    if power is not None:
                        fields['power_usage_w'] = power

                # Extract memory (rocm-smi may not provide detailed memory)
                mem_raw = data.get("memory usage", None)
                if mem_raw:
                    mem = self._parse_float(mem_raw)
                    if mem is not None:
                        fields['memory_used_mb'] = mem

                fields['utilization_percent'] = 0  # rocm-smi doesn't always provide this

                if fields:
                    metric = Metric(
                        name="gpu_metrics",
                        tags={
                            "gpu_index": gpu_index,
                            "gpu_type": "amd",
                            "gpu_name": f"AMD GPU {gpu_index}",
                        },
                        fields=fields,
                    )
                    metrics.append(metric)

        except subprocess.TimeoutExpired:
            logger.error("rocm-smi timed out")
        except FileNotFoundError:
            logger.warning("rocm-smi not found")
        except Exception as e:
            logger.error(f"Error gathering AMD GPU metrics: {e}")

        return metrics

    @staticmethod
    def _parse_float(value: str) -> Optional[float]:
        """Safely parse float from string, removing units."""
        if not value:
            return None
        # Remove common units
        value = str(value).split()[0].replace('W', '').replace('MB', '').replace('%', '').strip()
        try:
            return float(value)
        except ValueError:
            return None

    @staticmethod
    def _parse_int(value: str) -> Optional[int]:
        """Safely parse integer from string."""
        if not value:
            return None
        try:
            return int(str(value).split()[0])
        except ValueError:
            return None

    def gather(self) -> List[Metric]:
        """Gather GPU metrics."""
        with self._lock:
            if not self.gpu_type:
                return []

            if self.gpu_type == "nvidia":
                return self._gather_nvidia_metrics()
            elif self.gpu_type == "amd":
                return self._gather_amd_metrics()

            return []
