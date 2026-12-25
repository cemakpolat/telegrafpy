# Processor Plugins Quick Start Guide

## Installation

All processors are located in `plugins/processors/`:
- `regex_processor.py` — Extract with regex
- `template_processor.py` — Transform with templates
- `conversion_processor.py` — Convert units
- `enrichment_processor.py` — Enrich with external data

No additional dependencies required beyond Python 3.7+. Optional:
- `geoip2` for MaxMind GeoIP (enrichment_processor uses free fallback)

## Quick Examples

### 1. RegexProcessor - Extract Version

Extract a version string from a log message:

```python
from base import Metric
from plugins.processors.regex_processor import RegexProcessor

# Setup
processor = RegexProcessor(patterns=[{
    'source_field': 'log_message',
    'regex': r'release v(\d+\.\d+\.\d+)',
    'dest_field': 'version'
}])

# Input metric
metric = Metric(
    name='app_log',
    tags={'service': 'api'},
    fields={'log_message': 'Deployment: release v2.1.0 complete'}
)

# Process
result = processor.process([metric])
print(result[0].fields['version'])  # Output: "2.1.0"
```

### 2. TemplateProcessor - Format Message

Create formatted messages from metric data:

```python
from plugins.processors.template_processor import TemplateProcessor

processor = TemplateProcessor(transforms={
    'alert_message': 'Alert on {{.host}}: {{.error | upper}}',
    'service_lower': '{{.service | lower}}'
})

metric = Metric(
    name='alert',
    tags={'host': 'prod-server-1'},
    fields={'error': 'Database Connection Failed', 'service': 'API-Gateway'}
)

result = processor.process([metric])
print(result[0].fields['alert_message'])
# Output: "Alert on prod-server-1: DATABASE CONNECTION FAILED"
```

### 3. ConversionProcessor - Unit Conversion

Convert temperature and storage units:

```python
from plugins.processors.conversion_processor import ConversionProcessor

processor = ConversionProcessor(conversions=[
    {'field': 'cpu_temperature', 'from_unit': 'c', 'to_unit': 'f'},
    {'field': 'disk_usage', 'from_unit': 'mb', 'to_unit': 'gb'}
])

metric = Metric(
    name='system_metrics',
    tags={},
    fields={'cpu_temperature': 45.0, 'disk_usage': 2048.0}
)

result = processor.process([metric])
print(f"Temp: {result[0].fields['cpu_temperature']}°F")  # 113.0°F
print(f"Disk: {result[0].fields['disk_usage']}GB")      # 2.0GB
```

### 4. EnrichmentProcessor - GeoIP Lookup

Enrich metrics with geographic information:

```python
from plugins.processors.enrichment_processor import EnrichmentProcessor

processor = EnrichmentProcessor(
    enrichment_source='geoip',
    lookup_field='client_ip',
    output_field='geo'
)

metric = Metric(
    name='api_request',
    tags={},
    fields={'client_ip': '8.8.8.8', 'method': 'GET'}
)

result = processor.process([metric])
# Adds fields:
# - geo_country, geo_city, geo_latitude, geo_longitude
print(result[0].fields)
# {
#   'client_ip': '8.8.8.8',
#   'method': 'GET',
#   'geo_country': 'US',
#   'geo_city': 'Mountain View',
#   ...
# }
```

## Common Use Cases

### Case 1: Parse Kubernetes Logs

Extract pod name and container from log messages:

```python
processor = RegexProcessor(patterns=[
    {
        'source_field': 'pod_log',
        'regex': r'pod=([a-z0-9-]+) container=([a-z0-9-]+)',
        'dest_fields': ['pod_name', 'container_name']
    }
])
```

### Case 2: Format Alerts

Create human-readable alert messages:

```python
processor = TemplateProcessor(transforms={
    'formatted_alert': '🚨 {{.severity | upper}} on {{.host}}: {{.message}}'
})
```

### Case 3: Normalize Metrics

Convert all temperatures to Celsius and sizes to MB:

```python
processor = ConversionProcessor(conversions=[
    {'field': 'temp', 'from_unit': 'f', 'to_unit': 'c'},
    {'field': 'memory', 'from_unit': 'gb', 'to_unit': 'mb'}
])
```

### Case 4: Enrich Network Traffic

Add geographic context to IP addresses:

```python
processor = EnrichmentProcessor(
    enrichment_source='geoip',
    lookup_field': 'source_ip',
    output_field': 'source_geo'
)
```

### Case 5: Lookup Service Info

Call an API to enrich metrics with service metadata:

```python
processor = EnrichmentProcessor(
    enrichment_source='api',
    lookup_field='service_id',
    output_field='service_info',
    api_url='https://internal-api.company.com/services/{{.service_id}}'
)
```

## Pipeline Chaining

Process metrics through multiple processors in sequence:

```python
from plugins.processors.regex_processor import RegexProcessor
from plugins.processors.template_processor import TemplateProcessor
from plugins.processors.conversion_processor import ConversionProcessor

# Create processors
regex_proc = RegexProcessor(patterns=[...])
template_proc = TemplateProcessor(transforms={...})
conversion_proc = ConversionProcessor(conversions=[...])

# Apply in sequence
metrics = [input_metric]
metrics = regex_proc.process(metrics)      # Extract fields
metrics = template_proc.process(metrics)   # Format messages
metrics = conversion_proc.process(metrics) # Convert units
# metrics now ready for output
```

## Configuration Reference

### RegexProcessor

```python
RegexProcessor(
    patterns=[
        {
            'source_field': 'field_name',      # Required: field to match
            'regex': r'pattern(\d+)',          # Required: regex pattern
            'dest_field': 'output',            # For single group
            'dest_fields': ['a', 'b', 'c'],   # For multiple groups
            'case_insensitive': True,          # Optional: default False
            'required': False                  # Optional: skip if no match
        }
    ],
    namepass=['metric_name'],      # Optional: only process these
    namedrop=['metric_name']       # Optional: skip these
)
```

### TemplateProcessor

```python
TemplateProcessor(
    transforms={
        'output_field': 'Template: {{.field1}} and {{.field2 | upper}}'
    },
    overwrite_existing=False,      # Optional: create _transformed suffix
    namepass=['metric_name'],      # Optional: only process these
    namedrop=['metric_name']       # Optional: skip these
)
```

Available template functions: `upper`, `lower`, `title`, `trim`, `len`

### ConversionProcessor

```python
ConversionProcessor(
    conversions=[
        {
            'field': 'field_name',
            'from_unit': 'c',      # Celsius, Fahrenheit, Kelvin
            'to_unit': 'f'         # or: b/kb/mb/gb/tb, m/s/km/h/mph, ms/s/m/h
        }
    ],
    namepass=['metric_name'],      # Optional: only process these
    namedrop=['metric_name']       # Optional: skip these
)
```

### EnrichmentProcessor

```python
EnrichmentProcessor(
    enrichment_source='geoip',     # 'geoip', 'dns', or 'api'
    lookup_field='field_name',     # Field containing lookup value
    output_field='result',         # Prefix for result fields
    api_url='https://...',         # Required for 'api' source
    namepass=['metric_name'],      # Optional: only process these
    namedrop=['metric_name']       # Optional: skip these
)
```

## Supported Units

### Temperature
- C (Celsius)
- F (Fahrenheit)
- K (Kelvin)

### Storage
- B (Bytes)
- KB, MB, GB, TB

### Speed
- m/s (meters per second)
- km/h (kilometers per hour)
- mph (miles per hour)

### Duration
- ms (milliseconds)
- s (seconds)
- m (minutes)
- h (hours)

## Performance Notes

- **Regex**: Patterns compiled once at initialization (not per metric)
- **Templates**: Simple string interpolation, very fast
- **Conversions**: Direct math operations, negligible overhead
- **Enrichment**: Results cached (1000 entries LRU) to avoid redundant lookups

## Error Handling

All processors gracefully handle errors:
- Missing fields: logged as debug, metric passed through
- Invalid configurations: logged at init, processor skipped
- Processing errors: logged as warning, original metric returned
- No metric is dropped unless explicitly configured (regex with `required=True`)

## Testing

Run the test suite:

```bash
python -m pytest tests/test_processors.py -v
```

All processors pass comprehensive tests for:
- Basic functionality
- Edge cases (missing fields, empty values)
- Type conversions
- Filter behavior
- Error conditions

## Next Steps

1. **Add to Configuration**: Include processors in your telegraf config
2. **Test with Real Data**: Run against actual metrics in your pipeline
3. **Monitor Performance**: Check processor timing in metrics output
4. **Iterate**: Adjust patterns, templates, and conversions as needed
