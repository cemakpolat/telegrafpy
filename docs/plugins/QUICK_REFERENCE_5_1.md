# Section 5.1 Plugins - Quick Reference Card

## Plugin Overview Matrix

```
┌──────────────┬─────────────────┬──────────────┬─────────────┬──────────┐
│ Plugin       │ Data Source     │ Metric Name  │ Key Tags    │ Metrics  │
├──────────────┼─────────────────┼──────────────┼─────────────┼──────────┤
│ GPU          │ nvidia/rocm-smi │ gpu_metrics  │ gpu_index   │ 8-9      │
│ Logs         │ journald/syslog │ log_events   │ source,unit │ 4        │
│ Process      │ /proc/psutil    │ process_metrics│ process_name│ 4-6     │
│ Network      │ /proc/net/psutil│ network_interface│interface │ 8-12    │
│ CloudWatch   │ AWS API         │ cloudwatch_metrics│namespace│ varies   │
│ Database     │ SQL query       │ <query_name> │ metric_name │ varies   │
│ APM          │ HTTP listener   │ <metric_name>│ custom      │ varies   │
└──────────────┴─────────────────┴──────────────┴─────────────┴──────────┘
```

## Usage Patterns

### Pattern 1: Simple Instantiation
```python
# No config needed
logs = LogsInput()
metrics = logs.gather()
```

### Pattern 2: With Configuration
```python
# Configure on creation
proc = ProcessInput(processes=["python", "redis"])
metrics = proc.gather()
```

### Pattern 3: Registration with Manager
```python
pm.register_plugin("gpu", GPUInput(gpu_type="nvidia"), "input")
metrics = pm.gather("gpu")
```

### Pattern 4: In Pipeline
```python
for plugin in plugins:
    metrics.extend(plugin.gather())
buffer.append(metrics)
```

## Plugin Capabilities Checklist

### GPU Input
- [x] NVIDIA support (nvidia-smi)
- [x] AMD support (rocm-smi)
- [x] Auto-detection
- [x] Per-GPU metrics (8 fields)
- [x] Error recovery

### Logs Input
- [x] Journald support
- [x] Syslog support
- [x] Severity tracking
- [x] App name extraction
- [x] Cursor-based reading

### Process Input
- [x] Process filtering by name
- [x] CPU/Memory tracking
- [x] Thread counting
- [x] Status monitoring
- [x] Child process tracking

### Network Input
- [x] Per-interface stats
- [x] Rate calculation
- [x] All interfaces monitoring
- [x] Fallback support
- [x] Error/drop counting

### CloudWatch Input
- [x] 20+ AWS namespaces
- [x] boto3 authentication
- [x] Pagination
- [x] Caching (TTL)
- [x] Dimension mapping

### Database Input
- [x] PostgreSQL support
- [x] MySQL support
- [x] Custom queries
- [x] Connection pooling
- [x] Query timeouts

### APM Input
- [x] HTTP listener
- [x] Rate limiting
- [x] Batch support
- [x] Metric validation
- [x] Queue management

## Configuration Snippets

### GPU (NVIDIA, 2 GPUs)
```python
GPUInput(gpu_type="nvidia", gpu_indices=[0, 1])
```

### Process (Multiple Processes)
```python
ProcessInput(processes=["python", "redis-server", "nginx"])
```

### Network (Specific Interfaces)
```python
NetworkInput(interfaces=["eth0", "wlan0"], compute_rates=True)
```

### CloudWatch (EC2 + RDS)
```python
CloudWatchInput(
    aws_region="us-east-1",
    namespaces=["AWS/EC2", "AWS/RDS"]
)
```

### Database (PostgreSQL with Queries)
```python
DatabaseInput(
    connection_string="postgresql://user:pass@localhost/db",
    db_type="postgresql",
    queries=[{"name": "connections", "query": "SELECT ..."}]
)
```

### APM (Default Settings)
```python
APMInput(listen_port=8888)
apm.start_server()
```

## Metric Field Reference

| Plugin | Fields | Example Values |
|--------|--------|-----------------|
| GPU | temperature_c, power_usage_w, memory_used_mb, memory_total_mb, utilization_percent, compute_apps | 45.2, 120.5, 2048, 16384, 75.0, 2 |
| Logs | error_count, warning_count, info_count, total_events | 5, 10, 100, 115 |
| Process | cpu_percent, memory_mb, memory_percent, num_threads | 5.2, 128.5, 0.5, 4 |
| Network | bytes_sent, bytes_recv, packets_sent, packets_recv, errors_in, errors_out, dropped_in, dropped_out | 1000000, 2000000, 10000, 20000, 0, 0, 1, 0 |
| CloudWatch | average, sum, maximum, minimum, samplecount | 45.2, 453.0, 80.5, 10.2, 10 |
| Database | <custom> | Depends on query |
| APM | value + custom | 125.5 + any numeric fields |

## Error Recovery

| Scenario | GPU | Logs | Process | Network | CloudWatch | Database | APM |
|----------|-----|------|---------|---------|-----------|----------|-----|
| Missing driver | Empty | Warn | Fallback | Fallback | - | - | - |
| Timeout | Log | Log | Skip | Skip | Use cache | Skip | N/A |
| Connection failure | - | - | - | - | Use cache | Raise | N/A |
| Parse error | Skip | Skip | Skip | Skip | Log | Log | Validate |
| Rate limit | - | - | - | - | - | - | Reject |

## Testing Commands

```bash
# Run all tests
pytest tests/test_new_input_plugins.py -v

# Run specific plugin tests
pytest tests/test_new_input_plugins.py::TestGPUInput -v

# Run with coverage
pytest tests/test_new_input_plugins.py --cov=plugins/inputs

# Check specific test
pytest tests/test_new_input_plugins.py::TestDatabaseInput::test_mysql_connection_string_parsing -v
```

## Common Issues & Solutions

| Issue | Cause | Solution |
|-------|-------|----------|
| No GPU metrics | nvidia-smi missing | Install NVIDIA driver |
| Process metrics empty | Wrong process name | Use `ps aux` to verify name |
| Empty logs metrics | Logs file not found | Check syslog path or journald |
| Network interface not found | Interface name wrong | Use `ip link show` |
| CloudWatch connection error | Missing boto3 | `pip install boto3` |
| Database connection fails | Invalid connection string | Verify format and credentials |
| APM metrics not received | Port unreachable | Check firewall and port |

## Import All Plugins

```python
from plugins.inputs import (
    GPUInput,
    LogsInput,
    ProcessInput,
    NetworkInput,
    CloudWatchInput,
    DatabaseInput,
    APMInput
)

# Or individual imports
from plugins.inputs.gpu_input import GPUInput
from plugins.inputs.logs_input import LogsInput
# ... etc
```

## Performance Profiles

### High Throughput (APM)
```
Latency: ~0.01s
Memory: 50-200 MB
Throughput: 1000+ metrics/sec
Use: Real-time application metrics
```

### High Frequency (Network)
```
Latency: 0.05-0.2s
Memory: 5-10 MB
Throughput: ~200 metrics/sec
Use: Network monitoring every 5-10s
```

### High Latency (CloudWatch)
```
Latency: 1-5s
Memory: 10-50 MB
Throughput: Limited by API
Use: AWS metrics every 60-300s
```

### Medium Frequency (Logs, Process)
```
Latency: 0.1-0.5s
Memory: 5-20 MB
Throughput: ~100 metrics/sec
Use: Monitoring every 10-30s
```

## Dependency Matrix

```
GPU Input:        subprocess, logging, re, threading
Logs Input:       subprocess (journalctl), logging, re, threading
Process Input:    psutil [OR /proc parsing], logging, threading
Network Input:    psutil [OR /proc/net parsing], logging, threading
CloudWatch Input: boto3, logging, threading, time, json
Database Input:   psycopg2/mysql-connector, logging, threading
APM Input:        http.server, json, logging, threading, time
```

## Metric Examples

**curl to APM Input:**
```bash
curl -X POST http://localhost:8888/metrics \
  -H "Content-Type: application/json" \
  -d '{"metric_name":"cpu","value":45.2,"tags":{"host":"server1"}}'
```

**Batch send to APM:**
```bash
curl -X POST http://localhost:8888/metrics \
  -H "Content-Type: application/json" \
  -d '[
    {"metric_name":"cpu","value":45.2},
    {"metric_name":"memory","value":60.5}
  ]'
```

## File Locations

```
/plugins/inputs/gpu_input.py              (307 lines)
/plugins/inputs/logs_input.py             (285 lines)
/plugins/inputs/process_input.py          (329 lines)
/plugins/inputs/network_input_advanced.py (344 lines)
/plugins/inputs/cloudwatch_input.py       (285 lines)
/plugins/inputs/database_input.py         (298 lines)
/plugins/inputs/apm_input.py              (362 lines)
/tests/test_new_input_plugins.py          (502 lines)
```

## Documentation Files

```
README_SECTION_5_1.md              (Quick start guide)
PLUGIN_IMPLEMENTATION_5_1.md       (Detailed implementation)
IMPLEMENTATION_CHECKLIST_5_1.md    (Requirements verification)
IMPLEMENTATION_SUMMARY_5_1.txt     (Executive summary)
QUICK_REFERENCE_5_1.md             (This file)
```

---

**Last Updated:** 2026-06-21  
**Status:** Complete  
**Coverage:** All 7 plugins from TODO.md 5.1
