from base import Metric, Processor
from typing import Optional, List
import logging
import copy

class Python_codeProcessor(Processor):
    def __init__(self, code: str, safe_mode: bool = True,
                 namespace: Optional[str] = None,
                 namedrop: Optional[List[str]] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.code = code
        self.safe_mode = safe_mode
        self.namespace = namespace
        self.namedrop = namedrop
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

        # Compile code once for performance
        try:
            self.compiled_code = compile(self.code, '<processor>', 'exec')
        except SyntaxError as e:
            logging.error(f"Python code processor syntax error: {e}")
            self.compiled_code = None

    def process(self, metrics: list[Metric]) -> list[Metric]:
        if not self.compiled_code:
            logging.warning("Python code processor has invalid code, skipping")
            return metrics

        processed_metrics = []

        for metric in metrics:
            try:
                # Create a safe copy to avoid modifying original
                metric_copy = copy.deepcopy(metric)

                # Create restricted globals for safety
                if self.safe_mode:
                    # Import commonly used modules safely
                    import time, math, json

                    safe_globals = {
                        '__builtins__': {
                            'len': len, 'str': str, 'int': int, 'float': float,
                            'bool': bool, 'list': list, 'dict': dict, 'tuple': tuple,
                            'min': min, 'max': max, 'sum': sum, 'abs': abs,
                            'round': round, 'sorted': sorted, 'reversed': reversed,
                            '__import__': __import__
                        },
                        'metric': metric_copy,
                        'time': time,
                        'math': math,
                        'json': json
                    }
                else:
                    safe_globals = globals().copy()
                    safe_globals['metric'] = metric_copy

                locals_dict = {"metric": metric_copy}

                # Execute the code
                exec(self.compiled_code, safe_globals, locals_dict)

                # Get the processed metric
                processed_metric = locals_dict.get("metric", metric_copy)

                # Validate the result is still a Metric object
                if isinstance(processed_metric, Metric):
                    processed_metrics.append(processed_metric)
                else:
                    logging.warning(f"Python processor returned non-Metric object: {type(processed_metric)}")
                    processed_metrics.append(metric)  # Use original on error

            except Exception as e:
                logging.error(f"Error in Python code processor: {e}")
                # On error, include original metric
                processed_metrics.append(metric)

        return processed_metrics