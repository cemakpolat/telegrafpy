import os
import subprocess
import json
import logging
import shlex
from typing import Optional, List
from base import Metric, Processor


class External_executableProcessor(Processor):
    def __init__(self, command: str, timeout: int = 30, working_dir: str = None,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.command = command
        self.timeout = timeout
        self.working_dir = working_dir or os.getcwd()
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        # Validate command exists
        self._validate_command()

    def _validate_command(self):
        """Validate that the command exists and is executable"""
        try:
            # Parse command safely
            if os.name == "nt":  # POSIX rules would eat the backslashes in Windows paths
                cmd_parts = [part.strip('"') for part in shlex.split(self.command, posix=False)]
            else:
                cmd_parts = shlex.split(self.command)
            if not cmd_parts:
                raise ValueError("Empty command")

            # Check if executable exists
            executable = cmd_parts[0]
            if not os.path.isabs(executable):
                # Try to find in PATH or relative to working directory
                if executable.startswith('./') or executable.startswith('../'):
                    executable = os.path.abspath(os.path.join(self.working_dir, executable))
                else:
                    # Check if it's in PATH
                    import shutil
                    executable = shutil.which(executable)

            if not executable or not os.path.isfile(executable):
                logging.warning(f"Executable not found: {self.command}")
                self.valid_command = False
            else:
                self.valid_command = True
                self.executable_path = executable
                self.cmd_args = cmd_parts[1:] if len(cmd_parts) > 1 else []

        except Exception as e:
            logging.error(f"Error validating command '{self.command}': {e}")
            self.valid_command = False

    def process(self, metrics: list[Metric]) -> list[Metric]:
        if not self.valid_command:
            logging.warning("External executable processor has invalid command, skipping")
            return metrics

        processed_metrics = []

        for metric in metrics:
            try:
                # Serialize the Metric object to JSON
                metric_data = {
                    "name": metric.name,
                    "tags": metric.tags,
                    "fields": metric.fields,
                    "timestamp": metric.timestamp
                }
                metric_json = json.dumps(metric_data, default=str)  # Handle non-serializable types

                # Prepare command
                cmd = [self.executable_path] + self.cmd_args

                # Run the external script with proper error handling
                try:
                    result = subprocess.run(
                        cmd,
                        input=metric_json.encode('utf-8'),
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        timeout=self.timeout,
                        cwd=self.working_dir,
                        check=False  # Don't raise on non-zero exit
                    )

                    if result.returncode == 0:
                        output = result.stdout.decode('utf-8').strip()
                        if output:
                            try:
                                # Parse the output as a Metric object
                                output_data = json.loads(output)

                                # Validate required fields
                                if isinstance(output_data, dict) and "name" in output_data:
                                    processed_metric = Metric(
                                        name=output_data.get("name", metric.name),
                                        tags=output_data.get("tags", {}),
                                        fields=output_data.get("fields", {}),
                                        timestamp=output_data.get("timestamp", metric.timestamp)
                                    )
                                    processed_metrics.append(processed_metric)
                                else:
                                    logging.warning(f"Invalid output format from external processor: {output}")
                                    processed_metrics.append(metric)  # Use original

                            except json.JSONDecodeError as e:
                                logging.error(f"Error decoding executable output: {e}")
                                processed_metrics.append(metric)  # Use original on error
                        else:
                            # Empty output, assume metric was filtered out
                            pass
                    else:
                        error_msg = result.stderr.decode('utf-8').strip()
                        logging.error(f"External executable failed (exit {result.returncode}): {error_msg}")
                        processed_metrics.append(metric)  # Use original on error

                except subprocess.TimeoutExpired:
                    logging.error(f"External executable timeout after {self.timeout}s")
                    processed_metrics.append(metric)  # Use original on timeout

                except Exception as e:
                    logging.error(f"Error running external executable: {e}")
                    processed_metrics.append(metric)  # Use original on error

            except Exception as e:
                logging.error(f"Error in external executable processor: {e}")
                processed_metrics.append(metric)  # Use original on error

        return processed_metrics
