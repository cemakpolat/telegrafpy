from base import Metric, Processor
from typing import Optional, List, Dict, Any
import logging
import re
import copy


class RegexProcessor(Processor):
    """
    Extract fields using regex patterns.

    Matches regex patterns against source fields and extracts captured groups
    into new destination fields.
    """

    def __init__(self, patterns: List[Dict[str, Any]],
                 namepass: Optional[List[str]] = None,
                 namedrop: Optional[List[str]] = None,
                 namespace: Optional[str] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        """
        Initialize RegexProcessor.

        Args:
            patterns: List of pattern configs, each with:
                - source_field: field name to match against
                - regex: regex pattern with capture groups
                - dest_field(s): destination field name(s) for captured groups
                - case_insensitive: optional boolean flag
                - required: skip metric if no match (default: False)
            namepass: only process metrics with these names
            namedrop: skip metrics with these names
            namespace: optional namespace for organization
            fielddrop: fields to drop from metrics
            fieldpass: only keep these fields
        """
        self.patterns = patterns or []
        self.namepass = namepass or []
        self.namedrop = namedrop or []
        self.namespace = namespace
        self.fielddrop = fielddrop or []
        self.fieldpass = fieldpass or []

        # Validate and compile patterns
        self.compiled_patterns = []
        for i, pattern_config in enumerate(self.patterns):
            try:
                regex_str = pattern_config.get('regex')
                if not regex_str:
                    logging.warning(f"Pattern {i} missing 'regex' field")
                    continue

                case_insensitive = pattern_config.get('case_insensitive', False)
                flags = re.IGNORECASE if case_insensitive else 0
                compiled_regex = re.compile(regex_str, flags)

                self.compiled_patterns.append({
                    'source_field': pattern_config.get('source_field'),
                    'regex': compiled_regex,
                    'dest_field': pattern_config.get('dest_field'),
                    'dest_fields': pattern_config.get('dest_fields'),
                    'required': pattern_config.get('required', False),
                    'original_config': pattern_config
                })
            except re.error as e:
                logging.error(f"Invalid regex in pattern {i}: {e}")

    def _apply_filter(self, metric: Metric) -> bool:
        """Check if metric matches namepass/namedrop filters."""
        if self.namepass and metric.name not in self.namepass:
            return False
        if self.namedrop and metric.name in self.namedrop:
            return False
        return True

    def process(self, metrics: List[Metric]) -> List[Metric]:
        """
        Process metrics and extract fields using regex patterns.

        Args:
            metrics: List of metrics to process

        Returns:
            List of processed metrics (may exclude metrics where required=True and no match)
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
                matched = False

                # Apply each regex pattern
                for pattern in self.compiled_patterns:
                    source_field = pattern['source_field']

                    # Skip if source field doesn't exist
                    if source_field not in metric_copy.fields:
                        continue

                    source_value = str(metric_copy.fields[source_field])

                    # Try to match the regex
                    match = pattern['regex'].search(source_value)
                    if match:
                        matched = True

                        # Extract groups
                        groups = match.groups()

                        # Handle single dest_field (single capture group)
                        if pattern.get('dest_field'):
                            if groups:
                                metric_copy.fields[pattern['dest_field']] = groups[0]

                        # Handle multiple dest_fields
                        if pattern.get('dest_fields'):
                            dest_fields = pattern['dest_fields']
                            for idx, dest_field in enumerate(dest_fields):
                                if idx < len(groups):
                                    metric_copy.fields[dest_field] = groups[idx]
                    elif pattern['required']:
                        # Skip metric if required pattern didn't match
                        logging.debug(f"Required pattern didn't match in metric {metric.name}")
                        matched = False
                        break

                # Only include metric if all required patterns matched
                if not any(p['required'] for p in self.compiled_patterns) or matched:
                    processed_metrics.append(metric_copy)

            except Exception as e:
                logging.error(f"Error processing metric with regex: {e}")
                processed_metrics.append(metric)

        return processed_metrics
