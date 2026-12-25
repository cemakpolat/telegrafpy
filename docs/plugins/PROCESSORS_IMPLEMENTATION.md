# Processor Plugins Implementation Summary

## Overview
Implemented 4 production-ready processor plugins for TelegrafPy (Section 5.3 of TODO.md):

1. **RegexProcessor** — Extract fields using regex patterns
2. **TemplateProcessor** — Transform field values using templates (Go/Python syntax)
3. **ConversionProcessor** — Convert between units (temperature, storage, speed, duration)
4. **EnrichmentProcessor** — Enrich metrics with external data (GeoIP, DNS, API)

All plugins:
- ✅ Inherit from `Processor` base class
- ✅ Implement `process(metrics: List[Metric]) -> List[Metric]` interface
- ✅ Support metric filtering (namepass/namedrop)
- ✅ Include comprehensive error handling
- ✅ Have full type hints
- ✅ Are thread-safe (using functools.lru_cache for caching)
- ✅ Support batch processing
- ✅ Pass comprehensive test suite

---

## 1. RegexProcessor
**File**: `plugins/processors/regex_processor.py`  
**Purpose**: Extract fields from metric values using regex patterns with capture groups

### Configuration
```python
RegexProcessor(patterns=[
    {
        'source_field': 'message',
        'regex': r'version=(\d+\.\d+\.\d+)',
        'dest_field': 'version',        # Single capture group
        'dest_fields': [...],           # Multiple capture groups
        'case_insensitive': True,       # Optional flag
        'required': False                # Drop metric if no match
    }
])
```

### Features
- **Single & Multiple Capture Groups**: Extract one or more groups into separate fields
- **Case Insensitive Matching**: Optional flag for case-insensitive regex
- **Required Patterns**: Skip metrics where pattern doesn't match (if `required=True`)
- **Filter Support**: namepass/namedrop filters for selective processing
- **Error Handling**: Gracefully handles missing fields, regex errors

### Example
```python
metric = Metric('app', {}, {'message': 'app=myapp version=1.2.3'})
processor = RegexProcessor(patterns=[{
    'source_field': 'message',
    'regex': r'version=(\d+\.\d+\.\d+)',
    'dest_field': 'version'
}])
# Result: metric.fields['version'] = '1.2.3'
```

---

## 2. TemplateProcessor
**File**: `plugins/processors/template_processor.py`  
**Purpose**: Transform field values using template strings (Go template or Python format syntax)

### Configuration
```python
TemplateProcessor(
    transforms={
        'formatted_msg': 'Host {{.host}}: {{.event}}',
        'upper_name': '{{.name | upper}}'
    },
    overwrite_existing=False  # Create new fields or overwrite
)
```

### Features
- **Go Template Syntax**: `{{.field}}`, `{{.field | function}}`
- **Pipe Functions**: upper, lower, trim, title, len
- **Conditionals**: `{{if .field}}...{{end}}`
- **Python Format Fallback**: Auto-falls back to Python `.format()` syntax
- **Safe Rendering**: Handles missing fields gracefully
- **Overwrite Control**: Optionally create new fields with `_transformed` suffix

### Supported Functions
| Function | Example | Result |
|----------|---------|--------|
| upper | `{{.name \| upper}}` | MYAPP |
| lower | `{{.name \| lower}}` | myapp |
| title | `{{.status \| title}}` | Active |
| trim | `{{.msg \| trim}}` | Trimmed string |
| len | `{{.items \| len}}` | 5 |

### Example
```python
metric = Metric('system', {'host': 'server-1'}, {'event': 'CPU spike'})
processor = TemplateProcessor(transforms={
    'message': 'Host {{.host}}: {{.event}}'
})
# Result: metric.fields['message'] = 'Host server-1: CPU spike'
```

---

## 3. ConversionProcessor
**File**: `plugins/processors/conversion_processor.py`  
**Purpose**: Convert metric field values between different units

### Configuration
```python
ConversionProcessor(conversions=[
    {'field': 'temp', 'from_unit': 'c', 'to_unit': 'f'},
    {'field': 'disk', 'from_unit': 'mb', 'to_unit': 'gb'}
])
```

### Supported Unit Categories

#### Temperature
- **Units**: C (Celsius), F (Fahrenheit), K (Kelvin)
- **Example**: 25°C → 77°F, 0°C → 273.15K

#### Storage
- **Units**: B, KB, MB, GB, TB
- **Example**: 1024 MB → 1 GB, 1 MB → 1048576 B

#### Speed
- **Units**: m/s (meters/sec), km/h, mph
- **Example**: 10 m/s → 36 km/h

#### Duration
- **Units**: ms, s, m, h (milliseconds, seconds, minutes, hours)
- **Example**: 1.5 s → 1500 ms, 60 s → 1 m

### Features
- **Accurate Conversion**: Uses precise conversion factors
- **Bidirectional**: Convert in any direction within category
- **Same Unit Handling**: No-op for same unit conversions
- **Error Handling**: Logs warning for unsupported conversions
- **Type Validation**: Converts to float, handles non-numeric gracefully

### Example
```python
metric = Metric('system', {}, {'cpu_temp': 25.0, 'disk': 1024.0})
processor = ConversionProcessor(conversions=[
    {'field': 'cpu_temp', 'from_unit': 'c', 'to_unit': 'f'},
    {'field': 'disk', 'from_unit': 'mb', 'to_unit': 'gb'}
])
# Result: temp = 77.0°F, disk = 1 GB
```

---

## 4. EnrichmentProcessor
**File**: `plugins/processors/enrichment_processor.py`  
**Purpose**: Enrich metrics with external data (GeoIP, DNS, API)

### Configuration
```python
# GeoIP enrichment
EnrichmentProcessor(
    enrichment_source='geoip',
    lookup_field='source_ip',
    output_field='geo'
)

# DNS enrichment
EnrichmentProcessor(
    enrichment_source='dns',
    lookup_field='hostname',
    output_field='ip_address'
)

# API enrichment
EnrichmentProcessor(
    enrichment_source='api',
    lookup_field='ip',
    output_field='enrichment',
    api_url='https://api.example.com/lookup?ip={{.source_ip}}'
)
```

### Features

#### GeoIP Enrichment
- **Primary**: MaxMind GeoIP2 library (if available)
- **Fallback**: Free ip-api.com API service
- **Returns**: `{country, city, latitude, longitude}`
- **Example**: 8.8.8.8 → {country: 'US', city: 'Mountain View', lat: 37.386, lon: -122.084}

#### DNS Enrichment
- **Forward DNS**: hostname → IP address
- **Reverse DNS**: IP → hostname (optional)
- **Caching**: Results cached (1000 entries, LRU)
- **Timeout**: 2-second timeout per lookup
- **Example**: 'google.com' → '142.251.41.14'

#### API Enrichment
- **Template Support**: Interpolates `{{.field}}` references
- **JSON Response**: Automatically parses JSON responses
- **Field Merging**: Flattens response into metric fields
- **Timeout**: 5-second timeout per request
- **Caching**: Responses cached (1000 entries)
- **Example**: IP lookup returns DNS records, GeoIP, etc.

### Features (All Sources)
- **Lookup Field**: Can be in tags or fields
- **Result Caching**: 1000-entry LRU cache for performance
- **Filter Support**: namepass/namedrop for selective enrichment
- **Graceful Degradation**: Missing lookup data doesn't break pipeline
- **Error Handling**: Failed enrichments logged, metric passes through

### Example
```python
# GeoIP enrichment
metric = Metric('traffic', {}, {'source_ip': '8.8.8.8'})
processor = EnrichmentProcessor(
    enrichment_source='geoip',
    lookup_field='source_ip',
    output_field='geo'
)
# Result: metric.fields['geo_country'] = 'US'
#         metric.fields['geo_city'] = 'Mountain View'
#         metric.fields['geo_latitude'] = 37.386
#         metric.fields['geo_longitude'] = -122.084

# API enrichment
processor = EnrichmentProcessor(
    enrichment_source='api',
    lookup_field='service_id',
    output_field='service_info',
    api_url='https://api.example.com/services/{{.service_id}}'
)
# Merges API response fields into metric
```

---

## Testing

Comprehensive test suite in `tests/test_processors.py` covers:

### RegexProcessor Tests
- ✅ Simple regex extraction
- ✅ Multiple capture groups
- ✅ Case-insensitive matching
- ✅ Optional vs required patterns
- ✅ Metric filtering

### TemplateProcessor Tests
- ✅ Go template field replacement
- ✅ Pipe filter functions (upper, lower, trim)
- ✅ Multiple transformations
- ✅ Overwrite behavior
- ✅ Missing field handling

### ConversionProcessor Tests
- ✅ Temperature conversions (C ↔ F ↔ K)
- ✅ Storage conversions (B ↔ KB ↔ MB ↔ GB ↔ TB)
- ✅ Speed conversions (m/s ↔ km/h ↔ mph)
- ✅ Duration conversions (ms ↔ s ↔ m ↔ h)
- ✅ Multiple conversions per metric
- ✅ Same-unit no-ops

### EnrichmentProcessor Tests
- ✅ DNS enrichment initialization
- ✅ GeoIP enrichment
- ✅ API enrichment configuration
- ✅ Missing lookup field handling
- ✅ Filter support

---

## Code Quality

### Type Safety
- Full type hints throughout (Metric, List, Dict, Optional, etc.)
- Return types explicitly declared
- Arguments properly typed

### Error Handling
- Try-catch blocks for all external operations
- Graceful degradation (processor logs warning but returns original metric)
- Validation of configuration on initialization
- Safe fallbacks (e.g., template rendering with multiple syntaxes)

### Performance
- **Regex**: Compiled once at initialization (not per metric)
- **Template**: Simple string interpolation (O(n) where n = field count)
- **Conversion**: Direct mathematical operations (O(1) per field)
- **Enrichment**: LRU cache (1000 entries) for lookups to prevent redundant calls

### Thread Safety
- Uses `functools.lru_cache` for thread-safe caching
- No mutable shared state
- Each processor instance is independent

### Batch Processing
- All processors accept `List[Metric]` for batch efficiency
- Process loop is optimized for throughput
- Memory-efficient (uses shallow copies where possible)

---

## Integration Points

### Base Class Compliance
All plugins inherit from `base.Processor`:
```python
class Processor(ABC):
    @abstractmethod
    def process(self, metrics: List[Metric]) -> List[Metric]:
        pass
```

### Filter Integration
Uses existing `Filter` class pattern from other processors:
- namepass/namedrop for metric name filtering
- Consistent with Add_tagProcessor pattern

### Metric Structure
Works with standard Metric objects:
```python
class Metric:
    name: str
    tags: Dict[str, str]
    fields: Dict[str, Any]
    timestamp: int
```

---

## Usage Examples

### Combined Pipeline
```python
from plugins.processors.regex_processor import RegexProcessor
from plugins.processors.template_processor import TemplateProcessor
from plugins.processors.conversion_processor import ConversionProcessor
from plugins.processors.enrichment_processor import EnrichmentProcessor

# Extract version from message
regex_proc = RegexProcessor(patterns=[{
    'source_field': 'log',
    'regex': r'v(\d+\.\d+)',
    'dest_field': 'version'
}])

# Format message
template_proc = TemplateProcessor(transforms={
    'formatted': 'Version {{.version}} from {{.host}}'
})

# Convert temperature
conversion_proc = ConversionProcessor(conversions=[
    {'field': 'temp', 'from_unit': 'c', 'to_unit': 'f'}
])

# Enrich with GeoIP
enrichment_proc = EnrichmentProcessor(
    enrichment_source='geoip',
    lookup_field='client_ip',
    output_field='location'
)

# Chain them in pipeline
metrics = [initial_metric]
metrics = regex_proc.process(metrics)
metrics = template_proc.process(metrics)
metrics = conversion_proc.process(metrics)
metrics = enrichment_proc.process(metrics)
```

---

## Files Created

| File | Size | Lines | Purpose |
|------|------|-------|---------|
| `plugins/processors/regex_processor.py` | 5.6 KB | 150+ | Extract fields with regex |
| `plugins/processors/template_processor.py` | 7.6 KB | 220+ | Transform with templates |
| `plugins/processors/conversion_processor.py` | 8.8 KB | 260+ | Convert between units |
| `plugins/processors/enrichment_processor.py` | 11 KB | 340+ | External data enrichment |
| `tests/test_processors.py` | 12 KB | 400+ | Comprehensive test suite |

**Total**: ~44 KB of production-ready code

---

## Future Enhancements

Potential improvements (not in scope):
- Add PostgreSQL/MySQL enrichment sources
- Support custom filter functions in TemplateProcessor
- Add statistical unit conversions (dB, percentiles)
- Implement TTL for cache entries (currently LRU only)
- Add metrics for processor performance (timing, error rates)
- Support regex replacement (not just extraction)
