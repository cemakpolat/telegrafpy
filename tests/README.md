# TelegrafPy Testing Suite

This directory contains comprehensive tests and device simulators for TelegrafPy communication validation.

## Test Files

### `test_communication.py`
Complete test suite covering:
- **Input Plugin Communication**: MQTT, HTTP API, WebSocket, Kafka, AMQP, SNMP, CoAP, Syslog
- **Processor Safety**: Python code execution, external executable validation, tag processing
- **Output Plugin Reliability**: InfluxDB, Elasticsearch, Kafka, HTTP, MQTT outputs
- **Integration Testing**: End-to-end metric pipeline validation

### `simulate_devices.py`
Device simulators for real-world testing:
- **MQTT Devices**: IoT sensors (temperature, motion, air quality)
- **HTTP API Server**: REST endpoint with system metrics
- **Syslog Generator**: RFC3164 compliant log messages
- **CoAP Simulator**: Constrained Application Protocol endpoints

## Running Tests

### Unit Tests
```bash
# Run all tests
python -m pytest tests/test_communication.py -v

# Run specific test categories
python tests/test_communication.py inputs    # Input plugin tests
python tests/test_communication.py outputs   # Output plugin tests
python tests/test_communication.py processors # Processor tests
```

### Device Simulation
```bash
# MQTT device simulation (5 IoT devices)
python tests/simulate_devices.py mqtt

# HTTP API server simulation
python tests/simulate_devices.py http

# Syslog message simulation
python tests/simulate_devices.py syslog

# Run all simulators concurrently
python tests/simulate_devices.py all
```

## Test Coverage

### Communication Issues Validated

**Connection Management**:
- ✅ Reconnection logic on network failures
- ✅ Connection state monitoring
- ✅ Timeout handling
- ✅ Authentication support

**Data Handling**:
- ✅ JSON/text/binary payload parsing
- ✅ Error resilience and fallback
- ✅ Thread safety (locks, queues)
- ✅ Async context management

**Protocol Compliance**:
- ✅ MQTT QoS levels and keepalive
- ✅ HTTP status codes and retries
- ✅ Kafka partitioning and acknowledgment
- ✅ SNMP timeout and retry logic
- ✅ Syslog RFC3164 parsing

**Security & Safety**:
- ✅ Python code sandboxing
- ✅ External executable validation
- ✅ SSL/TLS certificate verification
- ✅ Input sanitization

## Integration Testing Workflow

1. **Start Device Simulators**:
   ```bash
   # Terminal 1: MQTT devices
   python tests/simulate_devices.py mqtt

   # Terminal 2: HTTP API
   python tests/simulate_devices.py http

   # Terminal 3: Syslog
   python tests/simulate_devices.py syslog
   ```

2. **Run TelegrafPy**:
   ```bash
   # Terminal 4: TelegrafPy with test config
   python main.py --config config/all_protocols_test.toml
   ```

3. **Validate Communication**:
   ```bash
   # Terminal 5: Run communication tests
   python -m pytest tests/test_communication.py -v
   ```

## Expected Test Results

All tests should pass, demonstrating:
- **Robust error handling** for network failures
- **Data integrity** through all pipeline stages
- **Protocol compliance** with industry standards
- **Security** against code injection and malformed data
- **Performance** under concurrent load

## Troubleshooting

**Common Issues**:
- Missing dependencies: Install with `pip install -r requirements.txt`
- Port conflicts: Modify ports in simulator configurations
- Network access: Ensure external MQTT broker accessibility
- Permissions: Some tests may require elevated privileges for socket binding

**Debug Mode**:
```bash
# Enable debug logging
export PYTHONPATH=. && python -c "
import logging
logging.basicConfig(level=logging.DEBUG)
" && python tests/test_communication.py
```