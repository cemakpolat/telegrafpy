from filter import Filter
from base import Metric, Processor
from typing import Optional, List, Dict, Any
import logging
import string
import copy


class TemplateProcessor(Processor):
    """
    Transform field values using template strings.

    Supports Go template style syntax with fallback to Python format strings.
    Allows conditional logic, loops, and string functions.
    """

    def __init__(self, transforms: Dict[str, str],
                 overwrite_existing: bool = False,
                 namepass: Optional[List[str]] = None,
                 namedrop: Optional[List[str]] = None,
                 namespace: Optional[str] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        """
        Initialize TemplateProcessor.

        Args:
            transforms: Dict mapping field names to template strings
                Example: {"message": "Host {{.host}}: {{.event}}"}
            overwrite_existing: if True, overwrite existing fields; if False, create new ones
            namepass: only process metrics with these names
            namedrop: skip metrics with these names
            namespace: optional namespace for organization
            fielddrop: fields to drop from metrics
            fieldpass: only keep these fields
        """
        self.transforms = transforms or {}
        self.overwrite_existing = overwrite_existing
        self.namepass = namepass or []
        self.namedrop = namedrop or []
        self.namespace = namespace
        self.fielddrop = fielddrop or []
        self.fieldpass = fieldpass or []

    def _apply_filter(self, metric: Metric) -> bool:
        """Check if metric matches namepass/namedrop filters."""
        # Glob patterns, same as the agent's own namepass/namedrop handling
        return Filter(self.namepass, self.namedrop).filter_metric(metric)

    def _try_go_template(self, template: str, context: Dict[str, Any]) -> Optional[str]:
        """
        Try to render a Go-style template.

        Supports:
            - {{.field}} - field access
            - {{.field | upper}} - piped functions
            - {{if .field}}...{{end}} - conditionals
            - Functions: upper, lower, trim, title, etc.
        """
        try:
            import re as regex_module

            # Simple Go template parser
            result = template

            # Replace {{.field}} with context values
            def replace_field(match):
                field_path = match.group(1).strip()
                parts = field_path.split('|')
                field_name = parts[0].strip()

                # Remove leading dot if present
                if field_name.startswith('.'):
                    field_name = field_name[1:]

                value = context.get(field_name, '')

                # Apply filters/functions
                for func in parts[1:]:
                    func_name = func.strip().lower()
                    if func_name == 'upper':
                        value = str(value).upper()
                    elif func_name == 'lower':
                        value = str(value).lower()
                    elif func_name == 'title':
                        value = str(value).title()
                    elif func_name == 'trim':
                        value = str(value).strip()
                    elif func_name == 'len':
                        value = len(str(value))

                return str(value)

            # Handle {{if .field}}...{{end}} blocks
            def replace_conditionals(text):
                pattern = r'\{\{if\s+(\.[^\}]+)\}\}(.*?)\{\{end\}\}'
                matches = regex_module.finditer(pattern, text, regex_module.DOTALL)
                offset = 0

                for match in matches:
                    field_name = match.group(1).strip().lstrip('.')
                    block_content = match.group(2)

                    if context.get(field_name):
                        replacement = block_content
                    else:
                        replacement = ''

                    start = match.start() + offset
                    end = match.end() + offset
                    text = text[:start] + replacement + text[end:]
                    offset += len(replacement) - (end - start)

                return text

            # Conditionals first: the field pattern below would otherwise swallow
            # {{if ...}} and {{end}} as (empty) field references
            result = replace_conditionals(result)

            # Replace field references
            result = regex_module.sub(r'\{\{([^}]+)\}\}', replace_field, result)
            return result

        except Exception as e:
            logging.debug(f"Go template rendering failed: {e}")
            return None

    def _try_python_format(self, template: str, context: Dict[str, Any]) -> Optional[str]:
        """Try to render using Python format string syntax."""
        try:
            # Convert context to format-friendly dict
            format_context = {}
            for key, value in context.items():
                format_context[key] = value

            # Try Python format string
            result = template.format(**format_context)
            return result
        except (KeyError, ValueError) as e:
            logging.debug(f"Python format string rendering failed: {e}")
            return None

    def _render_template(self, template: str, metric: Metric) -> Optional[str]:
        """
        Render a template string using metric data.

        Tries Go template syntax first, falls back to Python format strings.
        """
        # Build context from metric data. Metadata is set first so that user
        # tags/fields named 'name' or 'timestamp' take precedence over the
        # Metric object's own attributes.
        context = {}
        context['name'] = metric.name
        context['timestamp'] = metric.timestamp
        context.update(metric.tags)
        context.update(metric.fields)

        # Try Go template syntax
        result = self._try_go_template(template, context)
        if result is not None:
            return result

        # Fall back to Python format strings
        result = self._try_python_format(template, context)
        if result is not None:
            return result

        logging.warning(f"Could not render template: {template}")
        return None

    def process(self, metrics: List[Metric]) -> List[Metric]:
        """
        Process metrics and apply template transformations.

        Args:
            metrics: List of metrics to process

        Returns:
            List of processed metrics with transformed fields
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

                # Apply each transformation
                for field_name, template in self.transforms.items():
                    result = self._render_template(template, metric_copy)

                    if result is not None:
                        # Check if field exists
                        field_exists = field_name in metric_copy.fields

                        if field_exists and not self.overwrite_existing:
                            # Create new field with suffix
                            new_field_name = f"{field_name}_transformed"
                            metric_copy.fields[new_field_name] = result
                        else:
                            # Overwrite or create new field
                            metric_copy.fields[field_name] = result

                processed_metrics.append(metric_copy)

            except Exception as e:
                logging.error(f"Error processing metric with template: {e}")
                processed_metrics.append(metric)

        return processed_metrics
