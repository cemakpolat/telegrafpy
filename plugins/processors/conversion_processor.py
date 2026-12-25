from base import Metric, Processor
from typing import Optional, List, Dict, Any
import logging
import copy


class ConversionProcessor(Processor):
    """
    Convert metric field values between different units.

    Supports temperature, storage, speed, and duration conversions.
    """

    # Conversion factor definitions
    TEMPERATURE_UNITS = {
        'c': {'to_f': lambda x: x * 9/5 + 32, 'to_k': lambda x: x + 273.15},
        'f': {'to_c': lambda x: (x - 32) * 5/9, 'to_k': lambda x: (x - 32) * 5/9 + 273.15},
        'k': {'to_c': lambda x: x - 273.15, 'to_f': lambda x: (x - 273.15) * 9/5 + 32},
    }

    STORAGE_UNITS = {
        'b': {'to_kb': lambda x: x / 1024, 'to_mb': lambda x: x / (1024 ** 2),
              'to_gb': lambda x: x / (1024 ** 3), 'to_tb': lambda x: x / (1024 ** 4)},
        'kb': {'to_b': lambda x: x * 1024, 'to_mb': lambda x: x / 1024,
               'to_gb': lambda x: x / (1024 ** 2), 'to_tb': lambda x: x / (1024 ** 3)},
        'mb': {'to_b': lambda x: x * (1024 ** 2), 'to_kb': lambda x: x * 1024,
               'to_gb': lambda x: x / 1024, 'to_tb': lambda x: x / (1024 ** 2)},
        'gb': {'to_b': lambda x: x * (1024 ** 3), 'to_kb': lambda x: x * (1024 ** 2),
               'to_mb': lambda x: x * 1024, 'to_tb': lambda x: x / 1024},
        'tb': {'to_b': lambda x: x * (1024 ** 4), 'to_kb': lambda x: x * (1024 ** 3),
               'to_mb': lambda x: x * (1024 ** 2), 'to_gb': lambda x: x * 1024},
    }

    SPEED_UNITS = {
        'm/s': {'to_km/h': lambda x: x * 3.6, 'to_mph': lambda x: x * 2.237},
        'km/h': {'to_m/s': lambda x: x / 3.6, 'to_mph': lambda x: x / 1.609},
        'mph': {'to_m/s': lambda x: x / 2.237, 'to_km/h': lambda x: x * 1.609},
    }

    DURATION_UNITS = {
        'ms': {'to_s': lambda x: x / 1000, 'to_m': lambda x: x / 60000, 'to_h': lambda x: x / 3600000},
        's': {'to_ms': lambda x: x * 1000, 'to_m': lambda x: x / 60, 'to_h': lambda x: x / 3600},
        'm': {'to_ms': lambda x: x * 60000, 'to_s': lambda x: x * 60, 'to_h': lambda x: x / 60},
        'h': {'to_ms': lambda x: x * 3600000, 'to_s': lambda x: x * 3600, 'to_m': lambda x: x * 60},
    }

    def __init__(self, conversions: List[Dict[str, Any]],
                 namepass: Optional[List[str]] = None,
                 namedrop: Optional[List[str]] = None,
                 namespace: Optional[str] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        """
        Initialize ConversionProcessor.

        Args:
            conversions: List of conversion configs, each with:
                - field: field name to convert
                - from_unit: source unit
                - to_unit: target unit
                Example: {'field': 'cpu_temp', 'from_unit': 'c', 'to_unit': 'f'}
            namepass: only process metrics with these names
            namedrop: skip metrics with these names
            namespace: optional namespace for organization
            fielddrop: fields to drop from metrics
            fieldpass: only keep these fields
        """
        self.conversions = conversions or []
        self.namepass = namepass or []
        self.namedrop = namedrop or []
        self.namespace = namespace
        self.fielddrop = fielddrop or []
        self.fieldpass = fieldpass or []

    def _apply_filter(self, metric: Metric) -> bool:
        """Check if metric matches namepass/namedrop filters."""
        if self.namepass and metric.name not in self.namepass:
            return False
        if self.namedrop and metric.name in self.namedrop:
            return False
        return True

    def _get_unit_type(self, unit: str) -> Optional[str]:
        """Determine which unit category a unit belongs to."""
        unit_lower = unit.lower()

        if unit_lower in self.TEMPERATURE_UNITS:
            return 'temperature'
        elif unit_lower in self.STORAGE_UNITS:
            return 'storage'
        elif unit_lower in self.SPEED_UNITS:
            return 'speed'
        elif unit_lower in self.DURATION_UNITS:
            return 'duration'
        else:
            return None

    def _convert_value(self, value: float, from_unit: str, to_unit: str) -> Optional[float]:
        """
        Convert a value from one unit to another.

        Returns the converted value or None if conversion is not supported.
        """
        from_unit_lower = from_unit.lower()
        to_unit_lower = to_unit.lower()

        # Same unit, no conversion needed
        if from_unit_lower == to_unit_lower:
            return value

        unit_type = self._get_unit_type(from_unit_lower)

        if unit_type is None:
            logging.warning(f"Unknown unit: {from_unit}")
            return None

        # Verify target unit is in same category
        if self._get_unit_type(to_unit_lower) != unit_type:
            logging.warning(f"Cannot convert between {from_unit} and {to_unit}")
            return None

        try:
            if unit_type == 'temperature':
                units_dict = self.TEMPERATURE_UNITS[from_unit_lower]
                converter_key = f'to_{to_unit_lower}'
                if converter_key not in units_dict:
                    logging.warning(f"No conversion from {from_unit} to {to_unit}")
                    return None
                return units_dict[converter_key](value)

            elif unit_type == 'storage':
                units_dict = self.STORAGE_UNITS[from_unit_lower]
                converter_key = f'to_{to_unit_lower}'
                if converter_key not in units_dict:
                    logging.warning(f"No conversion from {from_unit} to {to_unit}")
                    return None
                return units_dict[converter_key](value)

            elif unit_type == 'speed':
                units_dict = self.SPEED_UNITS[from_unit_lower]
                converter_key = f'to_{to_unit_lower}'
                if converter_key not in units_dict:
                    logging.warning(f"No conversion from {from_unit} to {to_unit}")
                    return None
                return units_dict[converter_key](value)

            elif unit_type == 'duration':
                units_dict = self.DURATION_UNITS[from_unit_lower]
                converter_key = f'to_{to_unit_lower}'
                if converter_key not in units_dict:
                    logging.warning(f"No conversion from {from_unit} to {to_unit}")
                    return None
                return units_dict[converter_key](value)

        except Exception as e:
            logging.error(f"Error during unit conversion: {e}")
            return None

        return None

    def process(self, metrics: List[Metric]) -> List[Metric]:
        """
        Process metrics and convert field units.

        Args:
            metrics: List of metrics to process

        Returns:
            List of processed metrics with converted field values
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

                # Apply each conversion
                for conversion in self.conversions:
                    field_name = conversion.get('field')
                    from_unit = conversion.get('from_unit')
                    to_unit = conversion.get('to_unit')

                    if not all([field_name, from_unit, to_unit]):
                        logging.warning(f"Incomplete conversion config: {conversion}")
                        continue

                    # Skip if field doesn't exist
                    if field_name not in metric_copy.fields:
                        logging.debug(f"Field {field_name} not found in metric")
                        continue

                    try:
                        value = float(metric_copy.fields[field_name])
                        converted = self._convert_value(value, from_unit, to_unit)

                        if converted is not None:
                            metric_copy.fields[field_name] = converted
                        else:
                            logging.warning(
                                f"Could not convert {field_name} from {from_unit} to {to_unit}"
                            )

                    except ValueError:
                        logging.warning(
                            f"Field {field_name} value cannot be converted to float: "
                            f"{metric_copy.fields[field_name]}"
                        )

                processed_metrics.append(metric_copy)

            except Exception as e:
                logging.error(f"Error processing metric with conversion: {e}")
                processed_metrics.append(metric)

        return processed_metrics
