# TelegrafPy Input Plugins Implementation - Section 5.1

## Overview

Implemented 7 high-priority input plugins for TelegrafPy as specified in TODO.md Section 5.1. All plugins follow SOLID principles, include comprehensive error handling, and support thread-safe concurrent access.

## Implemented Plugins

### 1. GPU Metrics Input (`gpu_input.py`)

**Class:** `GPUInput(InputPlugin)`

**Features:**
- Automatic detection of NVIDIA and AMD GPUs
- NVIDIA metrics via `nvidia-smi` (temperature, power, memory, utilization)
- AMD metrics via `rocm-smi` (temperature, power, memory)
- Per-GPU metrics with index-based filtering
- Graceful degradation if GPU tools unavailable

**Metric Output:**
```
name: gpu_metrics
tags: {gpu_index, gpu_type, gpu_name}
fields: {temperature_c, power_usage_w, memory_used_mb, memory_total_mb, utilization_percent, compute_apps}
```

**Configuration:**
```python
GPUInput(
    gpu_type=None,              # "nvidia", "amd", or auto-detect
    gpu_indices=[0, 1],         # Monitor specific GPU indices
)
```

**Error Handling:**
- Missing nvidia-smi/rocm-smi: Returns empty metrics, logs warning
- Parse errors: Gracefully skips malformed lines, logs debug info
- Timeouts: Catches subprocess timeouts, logs error

### 2. System Logs Input (`logs_input.py`)

**Class:** `LogsInput(InputPlugin)`

**Features:**
- Systemd journal monitoring (via `journalctl`)
- Syslog file monitoring with cursor-based reading
- Severity level detection (ERROR, WARN, INFO)
- Application name extraction
- Event counting and aggregation
- Thread-safe stateful tracking

**Metric Output:**
```
name: log_events
tags: {source, unit/file}
fields: {error_count, warning_count, info_count, total_events}
```

**Configuration:**
```python
LogsInput(
    log_source="journald",      # "journald" or "syslog"
    syslog_path="/var/log/syslog",
    journald_unit=None,         # Optional specific unit
)
```

**Error Handling:**
- Missing syslog file: Logs warning, returns empty metrics
- Journalctl unavailable: Logs warning, returns empty metrics
- Parse failures: Gracefully continues with next line

### 3. Process Monitoring Input (`process_input.py`)

**Class:** `ProcessInput(InputPlugin)`

**Features:**
- Monitor specific processes by name
- CPU and memory usage tracking
- Thread count and process state monitoring
- Uses psutil when available, falls back to /proc parsing on Linux
- Optional child process inclusion
- Thread-safe operation

**Metric Output:**
```
name: process_metrics
tags: {process_name, pid, status}
fields: {cpu_percent, memory_mb, memory_percent, num_threads, [children_count], [children_memory_mb]}
```

**Configuration:**
```python
ProcessInput(
    processes=["python", "redis-server"],
    include_children=False,     # Include child processes
)
```

**Error Handling:**
- psutil not available: Falls back to /proc parsing
- Process not found: Skips gracefully
- Permission denied: Catches AccessDenied, continues with other processes
- /proc parse errors: Logs debug info, continues

### 4. Advanced Network Interface Monitoring (`network_input_advanced.py`)

**Class:** `NetworkInput(InputPlugin)`, for use from Python. `[inputs.network]` in a configuration is the simpler `network_input.py`, without `monitor_all` and `compute_rates`.

**Features:**
- Per-interface network statistics
- Optional bandwidth rate calculation (bytes/sec, packets/sec)
- Monitor all interfaces or specific ones
- Delta-based rate computation
- Uses psutil or /proc/net/dev fallback
- Thread-safe operation

**Metric Output:**
```
name: network_interface
tags: {interface}
fields: {bytes_sent, bytes_recv, packets_sent, packets_recv, errors_in, errors_out, dropped_in, dropped_out, [*_per_sec fields if compute_rates=True]}
```

**Configuration:**
```python
NetworkInput(
    interfaces=["eth0", "wlan0"],
    monitor_all=False,          # Monitor all interfaces
    compute_rates=True,         # Calculate bytes/sec and packets/sec
)
```

**Error Handling:**
- No interfaces found: Logs warning, returns empty metrics
- /proc/net/dev not found: Falls back to psutil
- Parse errors: Logs debug info, skips malformed lines

### 5. AWS CloudWatch Metrics Input (`cloudwatch_input.py`)

**Class:** `CloudWatchInput(InputPlugin)`

**Features:**
- Support for 20+ AWS service namespaces (EC2, RDS, Lambda, ECS, etc.)
- Authentication via boto3 (IAM roles, environment variables, AWS profiles)
- Pagination support for large metric sets
- Dimension filtering and mapping to tags
- Configurable statistics (Average, Sum, Maximum, Minimum, SampleCount)
- Metrics caching with TTL to reduce API calls

**Metric Output:**
```
name: cloudwatch_metrics
tags: {namespace, metric_name, <dimension_keys>}
fields: {average, sum, maximum, minimum, samplecount}
```

**Configuration:**
```python
CloudWatchInput(
    aws_region="us-east-1",
    aws_profile=None,           # AWS profile name
    namespaces=["AWS/EC2"],     # CloudWatch namespaces
    dimensions={},              # Filter dimensions
    period=300,                 # Statistics period (seconds)
    stat_names=["Average", "Sum"],
    cache_ttl=300,              # Metrics cache TTL
)
```

**Error Handling:**
- boto3 not installed: Raises ImportError with helpful message
- AWS authentication failure: Logs error, raises exception
- Invalid namespace: Logs warning, skips unsupported namespace
- API errors: Catches ClientError, uses cached metrics as fallback

### 6. Database Metrics Input (`database_input.py`)

**Class:** `DatabaseInput(InputPlugin)`

**Features:**
- PostgreSQL and MySQL support
- Custom SQL query execution
- Connection pooling (prevents connection exhaustion)
- Query timeout protection
- Dynamic field extraction from results
- Metric aggregation from result sets
- Thread-safe operation with error recovery

**Metric Output:**
```
name: <metric_name from query>
tags: <string columns from query result>
fields: <numeric columns from query result>
```

**Configuration:**
```python
DatabaseInput(
    connection_string="postgresql://user:pass@localhost/db",
    db_type="postgresql",       # "postgresql" or "mysql"
    queries=[
        {
            "name": "db_connections",
            "query": "SELECT count(*) as connections FROM pg_stat_activity"
        }
    ],
    pool_size=5,
    query_timeout=10,
)
```

**Error Handling:**
- Driver not installed: Logs error with installation instructions
- Connection failure: Logs error, raises exception during init
- Invalid connection string: Logs error for MySQL parsing
- Query execution error: Logs error per query, continues with others
- Connection pool exhausted: Returns connection gracefully in finally block
- Timeout: Query execution times out, error logged per query

### 7. Application Performance Monitoring (APM) Listener (`apm_input.py`)

**Class:** `APMInput(InputPlugin)`

**Features:**
- HTTP POST listener for incoming metrics
- JSON payload format: `{metric_name, value, tags}`
- Rate limiting per client to prevent abuse
- Token bucket algorithm for rate limiting
- Batch metric support (arrays of metrics)
- Queue-based metric storage (up to 100k metrics)
- Thread-safe operation
- Configurable payload size limits

**Metric Output:**
```
name: <metric_name from request>
tags: <tags from request>
fields: {value, <additional numeric fields>}
```

**Configuration:**
```python
APMInput(
    listen_addr="0.0.0.0",
    listen_port=8888,
    max_requests_per_second=1000,
    max_burst_size=10000,
    max_payload_size=1024*1024,  # 1MB
)
```

**HTTP API:**
```bash
# Single metric
curl -X POST http://localhost:8888/metrics \
  -H "Content-Type: application/json" \
  -d '{"metric_name": "cpu_usage", "value": 45.2, "tags": {"host": "server1"}}'

# Batch metrics
curl -X POST http://localhost:8888/metrics \
  -H "Content-Type: application/json" \
  -d '[
    {"metric_name": "cpu_usage", "value": 45.2},
    {"metric_name": "memory_usage", "value": 60.5}
  ]'
```

**Rate Limiting:**
- Token bucket algorithm with configurable rate
- Per-client tracking (by source IP)
- Burst capacity for handling traffic spikes
- Returns 429 (too many requests) when rate exceeded

**Error Handling:**
- Malformed JSON: Returns 400 Bad Request
- Payload too large: Returns 413 Payload Too Large
- Rate limit exceeded: Returns 429 Too Many Requests
- Invalid metrics: Validated and logged, request returns 400
- Server start failure: Logs error, returns False from start_server()

## Architecture & Design

### Common Design Patterns

1. **Thread-Safe Operations:**
   - All plugins use `threading.RLock()` for thread safety
   - State stored in instance variables protected by lock

2. **Graceful Degradation:**
   - Missing dependencies (psutil, drivers) → log warning, return empty metrics
   - Connection failures → log error, return empty or cached metrics
   - Parse errors → skip item, log debug info, continue

3. **Error Handling Hierarchy:**
   - Specific exceptions caught first (ImportError, ConnectionError)
   - Generic Exception caught as fallback
   - All errors logged appropriately (debug/warning/error)

4. **Configuration Validation:**
   - Validate on initialization in `__init__()`
   - Raise ValueError for invalid configurations
   - Log warnings for unsupported/missing features

5. **Metrics Structure:**
   - All metrics follow InfluxDB line protocol semantics:
     - `name`: Metric type identifier
     - `tags`: Dimensional metadata (strings)
     - `fields`: Numeric measurements
     - `timestamp`: Unix epoch seconds

### Dependencies

**Required (bundled):**
- Python 3.8+
- threading (stdlib)
- subprocess (stdlib)
- logging (stdlib)

**Optional (with graceful fallback):**
- `psutil`: Process and system metrics (fallback to /proc)
- `boto3`: AWS CloudWatch access
- `psycopg2-binary`: PostgreSQL connections
- `mysql-connector-python`: MySQL connections

## Testing

Comprehensive unit tests provided in `tests/test_new_input_plugins.py`:

- **GPU Plugin Tests:** Parse utilities, detection, initialization
- **Logs Plugin Tests:** Severity detection, app name extraction, source validation
- **Process Plugin Tests:** Process filtering, empty list handling
- **Network Plugin Tests:** Interface filtering, rate computation, monitoring modes
- **CloudWatch Tests:** Namespace validation, initialization
- **Database Tests:** Connection string parsing, type validation
- **APM Tests:** Metric validation, rate limiting, enqueueing

Test coverage includes:
- Unit tests for each plugin
- Metric structure validation
- Error handling paths
- Configuration validation
- Utility function testing

## Configuration Examples

### GPU Monitoring
```python
from plugins.inputs.gpu_input import GPUInput

gpu = GPUInput(gpu_type="nvidia", gpu_indices=[0, 1])
metrics = gpu.gather()
```

### Process Monitoring
```python
from plugins.inputs.process_input import ProcessInput

proc = ProcessInput(processes=["python", "redis-server"], include_children=True)
metrics = proc.gather()
```

### Database Monitoring
```python
from plugins.inputs.database_input import DatabaseInput

db = DatabaseInput(
    connection_string="postgresql://localhost/metrics",
    db_type="postgresql",
    queries=[
        {
            "name": "pg_connections",
            "query": "SELECT count(*) as count FROM pg_stat_activity"
        },
        {
            "name": "pg_cache_hit_ratio",
            "query": "SELECT sum(heap_blks_hit) / (sum(heap_blks_hit) + sum(heap_blks_read)) as ratio FROM pg_statio_user_tables"
        }
    ]
)
metrics = db.gather()
```

### CloudWatch Monitoring
```python
from plugins.inputs.cloudwatch_input import CloudWatchInput

cw = CloudWatchInput(
    aws_region="us-east-1",
    namespaces=["AWS/EC2", "AWS/RDS"],
    dimensions={"InstanceId": "i-1234567890abcdef0"},
    stat_names=["Average", "Maximum"]
)
metrics = cw.gather()
```

### APM Listener
```python
from plugins.inputs.apm_input import APMInput

apm = APMInput(listen_addr="0.0.0.0", listen_port=8888)
apm.start_server()

# ... application sends metrics to http://localhost:8888/metrics ...

metrics = apm.gather()
apm.stop_server()
```

## Files Modified/Created

### Created:
1. `/plugins/inputs/gpu_input.py` (307 lines)
2. `/plugins/inputs/logs_input.py` (285 lines)
3. `/plugins/inputs/process_input.py` (329 lines)
4. `/plugins/inputs/network_input_advanced.py` (344 lines)
5. `/plugins/inputs/cloudwatch_input.py` (285 lines)
6. `/plugins/inputs/database_input.py` (298 lines)
7. `/plugins/inputs/apm_input.py` (362 lines)
8. `/tests/test_new_input_plugins.py` (502 lines)

### Modified:
1. `/plugins/inputs/__init__.py` - Added exports for new plugins

**Total New Code:** ~2,610 lines (excluding tests)

## Integration Steps

1. Import plugins in your configuration:
```python
from plugins.inputs.gpu_input import GPUInput
from plugins.inputs.logs_input import LogsInput
from plugins.inputs.process_input import ProcessInput
from plugins.inputs.network_input_advanced import NetworkInput
from plugins.inputs.cloudwatch_input import CloudWatchInput
from plugins.inputs.database_input import DatabaseInput
from plugins.inputs.apm_input import APMInput
```

2. Configure in TOML:
```toml
[[inputs.gpu]]
  gpu_type = "nvidia"
  gpu_indices = [0, 1]

[[inputs.logs]]
  log_source = "journald"

[[inputs.process]]
  processes = ["python", "redis-server"]

[[inputs.network]]
  interfaces = ["eth0"]   # for rates, add [aggregators.rate]

[[inputs.cloudwatch]]
  aws_region = "us-east-1"
  namespaces = ["AWS/EC2"]

[[inputs.database]]
  connection_string = "postgresql://localhost/metrics"
  db_type = "postgresql"
  [[inputs.database.queries]]
    name = "connections"
    query = "SELECT count(*) as count FROM pg_stat_activity"

[[inputs.apm]]
  listen_port = 8888
```

3. Register with PluginManager:
```python
plugin_manager.register_plugin("gpu", GPUInput())
plugin_manager.register_plugin("logs", LogsInput())
# ... etc
```

## Next Steps

- [ ] Implement remaining plugins from TODO 5.1 (filesystem events, temperature sensors, additional cloud providers)
- [ ] Add Prometheus exporter for plugin metrics
- [ ] Performance testing and benchmarking
- [ ] Integration tests with mock external services
- [ ] Documentation with real-world configuration examples

## Compliance

All plugins follow:
- ✓ Single Responsibility Principle (each plugin handles one data source)
- ✓ Open/Closed Principle (extensible base class)
- ✓ Liskov Substitution Principle (consistent return types)
- ✓ Interface Segregation Principle (minimal required methods)
- ✓ Dependency Inversion (depends on abstract InputPlugin)
- ✓ Type hints throughout
- ✓ Thread-safe concurrent access
- ✓ Graceful error handling
- ✓ Comprehensive logging
