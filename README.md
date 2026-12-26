# TelegrafPy - Advanced Metrics Collection Platform

TelegrafPy is a comprehensive, modular metrics collection platform inspired by Telegraf. It features a solid **Phase 1 core** with optional **Phase 2 extensions** for machine learning, streaming, web APIs, and cloud integrations.

> **Status: beta.** The core pipeline (inputs → processors → aggregators → outputs) is tested and runs;
> the ML, streaming, web, cloud and agentic extensions are experimental. Cloud support is AWS only.

## 🚀 Quick Start

### Prerequisites
- Python 3.10+
- Docker & Docker Compose (optional)
- AWS credentials (for the cloud extension)

### Installation & First Run

```bash
# 1. Clone repository
git clone <repository-url>
cd telegrafpy

# 2. Install (creates the `telegrafpy` command)
pip install -e .

# 3. Quick start (recommended)
python quickstart.py

# 4. Or run manually
telegrafpy --config config/system_basic.toml          # or: python agent.py --config ...
telegrafpy --config config/system_basic.toml --validate-config   # check a config without starting

# 5. Or start with Docker
docker-compose up telegrafpy
```

## 🌟 System Architecture

### Phase 1 - Core Platform (Always Available)
The core pipeline, with 76 plugins (35 inputs, 13 processors, 7 aggregators, 21 outputs):

```mermaid
graph LR
    A[INPUTS] --> B[PROCESSORS]
    B --> C[AGGREGATORS]
    C --> D[OUTPUTS]

    A1[CPU Monitor] --> A
    A2[RAM Monitor] --> A
    A3[Network Monitor] --> A
    A4[Kubernetes] --> A
    A5[X509 Certs] --> A
    A6[Docker Stats] --> A

    B1[Add Tags] --> B
    B2[Python Code] --> B
    B3[External Exec] --> B

    C1[BasicStats] --> C
    C2[Histogram] --> C
    C3[Counter] --> C

    D --> D1[Console]
    D --> D2[File]
    D --> D3[InfluxDB]
    D --> D4[Prometheus]
    D --> D5[Elasticsearch]

    style A fill:#e1f5fe
    style B fill:#f3e5f5
    style C fill:#e8f5e8
    style D fill:#fff3e0
```

### Phase 2 - Optional Extensions (Modular & Independent)
Advanced capabilities that don't affect core stability:

```mermaid
graph TB
    subgraph ML[Machine Learning Extension]
        ML1[Anomaly Detection]
        ML2[Normal Range per Series]
        ML3[Online Learning]
        ML4[Context-aware Alerts]
    end

    subgraph STREAM[Streaming Extension]
        ST1[Windowed Aggregation]
        ST2[Real-time Processing]
        ST3[Sliding Windows]
        ST4[Stream Analytics]
    end

    subgraph WEB[Web API Extension]
        WEB1[REST API]
        WEB2[Health Checks]
        WEB3[Plugin Status]
        WEB4[Config Summary]
    end

    subgraph CLOUD[Cloud Extension]
        CL1[AWS CloudWatch]
        CL2[Auto-discovery]
        CL3[Multi-region]
        CL4[Cost Optimized]
    end

    CORE[Phase 1 Core] -.->|Optional| ML
    CORE -.->|Optional| STREAM
    CORE -.->|Optional| WEB
    CORE -.->|Optional| CLOUD

    style ML fill:#ffebee
    style STREAM fill:#e8f5e8
    style WEB fill:#e3f2fd
    style CLOUD fill:#fff8e1
    style CORE fill:#f5f5f5
```

**Key Design Principles:**
- ✅ **Modular**: Each extension is completely optional
- ✅ **Zero Impact**: Core works perfectly without any extensions
- ✅ **Graceful Degradation**: Missing dependencies don't break anything
- ✅ **Backward Compatible**: All Phase 1 configs continue working

## 🏗️ Architecture

TelegrafPy follows a modular, plugin-based architecture:

```
┌─────────────────────────────────────────────────────────────┐
│                    TelegrafPy Agent                        │
├─────────────────────────────────────────────────────────────┤
│  Input Plugins          │  Metric Buffer    │  Output Plugins │
│  ┌─────────────────┐   │  ┌─────────────┐  │  ┌─────────────┐ │
│  │ CPU Monitoring  │   │  │ Partition 1 │  │  │  InfluxDB   │ │
│  │ MQTT Listener   │──▶│  │ Partition 2 │──┼─▶│ Prometheus  │ │
│  │ HTTP API        │   │  │ Partition 3 │  │  │ File Output │ │
│  │ Docker Stats    │   │  │ Partition N │  │  │    Redis    │ │
│  └─────────────────┘   │  └─────────────┘  │  └─────────────┘ │
├─────────────────────────────────────────────────────────────┤
│                  Processor Plugins                          │
│  ┌─────────────┐ ┌─────────────┐ ┌─────────────────────────┐ │
│  │  Add Tags   │ │ Python Code │ │ External Executable    │ │
│  └─────────────┘ └─────────────┘ └─────────────────────────┘ │
├─────────────────────────────────────────────────────────────┤
│              Plugin Manager & Health Monitor               │
└─────────────────────────────────────────────────────────────┘
```

## 🚀 Quick Start

### Local Installation

1. **Clone and Setup**
```bash
git clone <repository-url>
cd telegrafpy
pip install -r requirements.txt
```

2. **Run with Configuration**
```bash
python agent.py --config config/production.toml
```

### Several instances of one plugin

Use an array of tables (double brackets). `alias` is optional and names the instance in logs, stats and `/plugins`:

```toml
[[outputs.file]]
alias = "cpu"
path = "cpu.jsonl"
namepass = ["cpu"]

[[outputs.file]]
alias = "everything"
path = "all.jsonl"
```

### Filters
Every plugin takes these settings:

| Setting | Effect |
|---------|--------|
| `namepass`, `namedrop` | keep or drop metrics by name; patterns such as `"kubernetes_*"` work |
| `tagpass`, `tagdrop` | keep or drop metrics by tag value |
| `namespace` | keep only metrics whose name starts with this text (for `inputs.kubernetes`: the cluster namespace to read) |
| `fieldpass`, `fielddrop` | keep or remove fields, by exact name; a metric without fields left is dropped |

```toml
[inputs.ram]
fieldpass = ["used", "available"]
```

A processor passes on metrics that do not match unchanged. Its `fieldpass` and `fielddrop` remove the fields for good, for all plugins after it. An aggregator only leaves them out of its calculation.

### Services, transformations and cloud monitoring
[`config/more_plugins_example.toml`](config/more_plugins_example.toml) shows the settings of these plugins:

- **Inputs:** `nginx`, `jenkins`, `postgresql`, `mysql`, `ping`, `dns`, and on Linux `kernel`, `interrupts`, `conntrack`
- **Processors:** `rename`, `defaults`, `enum`, `date`, `pivot`, `clone`
- **Outputs:** `questdb`, `cratedb`, `kinesis`, `azuremonitor`, `googlecloudmonitoring`

### Log files, your own programs and StatsD

```toml
[inputs.tail]
files = ["/var/log/nginx/*.log"]     # every new line becomes a metric with the field "message"
# from_beginning = true              # also send what is already in the files
# data_format = "json"               # or "influx"; the default is "line"
# position_file = "/var/lib/telegrafpy/tail.json"   # continue there after a restart
# pattern = '" (?P<status>\d+) (?P<bytes>\d+)'   # named groups become the fields, other lines are skipped

[inputs.exec]
commands = ["/usr/local/bin/temperature --room 1"]   # run at every interval, without a shell
data_format = "influx"               # line protocol; or "json", or "value" for a single value
timeout = 10

[inputs.statsd]
port = 8125                          # UDP, also with DogStatsD tags
# host = "0.0.0.0"                   # accept other computers too; StatsD has no login
```

`tail` follows rotated files. With `position_file` it also sends the lines that were written while the agent was not running; every `tail` input needs its own. `metric_name` changes the name of the metrics of `tail` and `exec`.

`statsd` sends counters as the sum since the last read, gauges when they were updated, and count, sum, mean, lower, upper, standard deviation and 90th percentile of timings.

### Secrets
Every setting can contain `${secret:env:NAME}`, `${secret:file:name}`, `${secret:vault:path/field}` or `${secret:aws:name:field}`, also inside a longer text such as a connection address. A plugin whose secret is not found does not start, and `--validate-config` reports it.

All secrets are read at the same time, for 5 seconds at most. If Vault or AWS is not available when the agent starts, the plugins that need it start as soon as it is; the agent asks again every `health_check_interval` (`[plugin_manager]`, default: 30 seconds). Secrets outside of plugins, such as the keys of the web API, are only read at the start and when the configuration file changes. Without its key, the web API does not start; the AI agents start only if all their secrets are found, except that the MCP server runs without `anthropic_api_key`. Restart the agent once the secret is there.

For `file`, write the secrets into a JSON file and encrypt it. The command takes the key from `TELEGRAFPY_SECRET_KEY`, or asks for it:

```bash
echo '{"db_password": "..."}' > secrets.json
python agent.py --encrypt-secrets secrets.json /etc/telegrafpy/secrets.enc
rm secrets.json
```

```toml
[secrets.file]
file_path = "/etc/telegrafpy/secrets.enc"
encryption_key = "${secret:env:TELEGRAFPY_SECRET_KEY}"
```

### Login and encryption
The AMQP, MQTT, Redis, TimescaleDB and VictoriaMetrics plugins take the same settings:

```toml
[outputs.mqtt]
broker = "broker.example.com"
port = 8883
topic = "metrics"
username = "agent"
password = "${secret:env:MQTT_PASSWORD}"
tls = true                    # trust the system's certificate authorities
# tls_ca_cert = "ca.pem"      # also trust your own; turns tls on
# tls_cert = "client.pem"     # client certificate
# tls_key = "client.key"
# tls_insecure = true         # do not check the server's certificate, for tests only
```

AMQP brokers usually expect encrypted connections on port 5671. TimescaleDB calls the login name `user`. VictoriaMetrics also takes `bearer_token`, and uses encryption when its `url` starts with `https://`.

The Kafka plugins take them as well. They log in with `sasl_mechanism = "PLAIN"` unless you set `"SCRAM-SHA-256"` or `"SCRAM-SHA-512"`. `PLAIN` sends the password in readable form, so use it together with `tls = true`.

The HTTP input and output and the Nginx, Jenkins, Prometheus and WebSocket inputs and the QuestDB, CrateDB, Elasticsearch, Datadog, New Relic and Splunk outputs take `tls_ca_cert`, `tls_cert`, `tls_key` and `tls_insecure`. An `https://` address turns encryption on, and `tls_ca_cert` replaces the system's certificate authorities. The PostgreSQL, MySQL and `database` inputs take them too, and Graphite and InfluxDB also take `tls = true`. `outputs.prometheus` and `inputs.apm` serve HTTPS with `tls_cert` and `tls_key`.

Splunk's certificate is only checked if you set `tls_ca_cert` or `tls_insecure = false`.

`inputs.http_api` and `outputs.http` can log in with OAuth2 (client credentials): set `token_url`, `client_id`, `client_secret` and, if needed, `scopes`. The token is renewed automatically.

They, `inputs.prometheus` and `outputs.victoriametrics` also take a table with more settings:

```toml
[outputs.http.oauth2]
token_url = "https://login.example.com/token"
client_id = "agent"
client_secret = "${secret:env:CLIENT_SECRET}"  # or client_key = "key.pem" (RSA), or assertion_file = "token.jwt"
# basic = true                      # send id and secret in a header
# scopes = ["metrics"]
# params = {audience = "metrics"}   # more fields that the server expects
```

`inputs.snmp`, `inputs.syslog` and `inputs.coap` can encrypt too: [`config/more_plugins_example.toml`](config/more_plugins_example.toml) shows how.

### Time limit for a processor

Processors run one after another, so one that hangs stops the pipeline. Set `process_timeout` (seconds, off by default) on any processor, including extension processors, to skip it when it takes too long:

```toml
[processors.external_executable]
command = "./enrich.sh"
process_timeout = 5
```

A skipped batch continues **without** that processor's changes, and an error is logged. Do not set it on a processor that removes sensitive data. Set it well above the normal processing time.

### Changing the configuration while running

Save the config file and the agent applies it, usually within a second:

- Plugins are added, removed or restarted as needed. Unchanged plugins keep running, and metrics wait while a plugin is swapped.
- An invalid configuration is rejected as a whole and the running one stays active. If a plugin does not start with its new settings, it goes back to the old ones. Both are logged as errors.
- `[output_manager]`, `[plugin_manager]`, `log_level` and the `batch_size`, `flush_interval` and `backpressure_policy` of `[buffer]` are applied too.
- Changes to `[buffer]` `max_size` and `num_partitions`, `[output_manager]` `undelivered_path` and `crash_safe`, `[logging]`, `[agentic]`, `[extensions.web]` and switching an extension on or off need a restart of the agent. A warning says so.

To restart failing plugins automatically, including those that could not start because a server was down:

```toml
[plugin_manager]
auto_restart_failed = true     # default: false
health_check_interval = 30.0   # seconds between checks
max_restart_attempts = 3       # until the plugin works again
```

A plugin counts as failing after three errors in a row, or after three failed health checks if it has its own (`is_healthy()`). Outputs report failed deliveries and inputs report failed reads. If only a part of a read fails, such as one of several database queries, the rest is still delivered; this counts as an error, but does not cause a restart.

### Servers that do not answer

One unavailable server does not hold up the other plugins:

- **Start:** the agent waits 5 seconds for its inputs and outputs, then starts without those that are not ready. They join as soon as they are. Until then, metrics for such an output wait in memory, like those of an output that is down. `/health` reports `degraded` meanwhile. Processors and aggregators are always waited for, because without them wrong data would be sent.
- **Stop:** outputs have 8 seconds in total to send the last metrics, which fits into the 10 seconds that Docker allows. What remains is lost unless `undelivered_path` is set. If your outputs are slow and your system waits longer (systemd and Kubernetes do with the files in this repository), allow more:

```toml
[global]
shutdown_timeout = 25          # seconds, default: 8
```

### Docker Deployment

1. **Basic Setup**
```bash
# Build and run with default configuration
docker-compose up -d telegrafpy

# Run with monitoring stack
docker-compose --profile monitoring up -d

# Run with full ecosystem (Kafka, MQTT, etc.); MQTT needs a password, see "MQTT Broker"
docker-compose --profile kafka --profile mqtt --profile monitoring up -d
```

2. **Custom Configuration**
```bash
# Use your own config file
cp config/production.toml config/my_config.toml
# Edit config/my_config.toml
docker-compose up -d
```

## 📊 Configuration

TelegrafPy uses TOML configuration files. Choose the right template for your needs:

```mermaid
graph TD
    CONFIG[Configuration Templates]

    CONFIG --> BASIC[system_basic.toml<br/>Core Only]
    CONFIG --> ML[ml.toml<br/>+ Machine Learning]
    CONFIG --> STREAM[streaming.toml<br/>+ Real-time Processing]
    CONFIG --> WEB[web_api.toml<br/>+ Read-only REST API]
    CONFIG --> CLOUD[cloud.toml<br/>+ AWS Integration]

    BASIC --> USE1[System Monitoring<br/>Beginner]
    ML --> USE2[Anomaly Detection<br/>Intermediate]
    STREAM --> USE3[Real-time Analytics<br/>Intermediate]
    WEB --> USE4[Remote Monitoring<br/>Intermediate]
    CLOUD --> USE5[Cloud Monitoring<br/>Advanced]

    style BASIC fill:#e8f5e8
    style ML fill:#ffebee
    style STREAM fill:#e3f2fd
    style WEB fill:#f3e5f5
    style CLOUD fill:#fff8e1
```

### Configuration Flow

```mermaid
flowchart LR
    A[Load Config] --> B{Extensions<br/>Enabled?}
    B -->|No| C[Phase 1 Only<br/>Core Plugins]
    B -->|Yes| D[Check Dependencies]

    D --> E{ML Available?}
    E -->|Yes| F[Load ML Extension]
    E -->|No| G[Skip ML]

    D --> H{Streaming<br/>Available?}
    H -->|Yes| I[Load Streaming]
    H -->|No| J[Skip Streaming]

    D --> K{Web API<br/>Available?}
    K -->|Yes| L[Load Web API]
    K -->|No| M[Skip Web]

    D --> N{Cloud<br/>Available?}
    N -->|Yes| O[Load Cloud]
    N -->|No| P[Skip Cloud]

    C --> Q[Start TelegrafPy]
    F --> Q
    G --> Q
    I --> Q
    J --> Q
    L --> Q
    M --> Q
    O --> Q
    P --> Q

    style A fill:#e1f5fe
    style Q fill:#e8f5e8
```

### Configuration Structure

### Buffer Configuration
```toml
[buffer]
max_size = 100000
batch_size = 1000
flush_interval = 0.5
num_partitions = 8
backpressure_policy = "drop_oldest"  # drop_oldest, drop_newest, block, sample
```

### Input Plugin Example
```toml
[inputs.cpu]
interval = 10
percpu = true
totalcpu = true

[inputs.mqtt]
broker = "broker.emqx.io"
port = 1883
topic = "sensors/+/data"
qos = 1
```

### Output Plugin Example
```toml
[outputs.influxdb]
host = "influxdb.example.com"
port = 8086
database = "telemetry"
username = "telegrafpy"
password = "secure_password"

[outputs.prometheus]
port = 9090
path = "/metrics"
```

## 🤖 Connect Claude or Another AI Agent (MCP)

A running TelegrafPy can serve its collected metrics and health to any MCP client, read-only:

```bash
pip install "mcp>=2,<3"
# in the [agentic] section of your config: enabled = true, mcp_enabled = true
claude mcp add --transport http telegrafpy http://127.0.0.1:8081/mcp
```

Describe your sensors and machines in `[[devices]]` and the agent also gets their units and normal ranges: see [Describe devices](docs/AGENTIC_API.md#describe-devices).

No Anthropic API key is needed. See [MCP Server](docs/AGENTIC_API.md#mcp-server) for the tools and access control.

## 🔌 Plugin Development

Put the file into the folder named in its first line. The agent finds it by the class name: `MyServerInput` becomes `[inputs.myserver]`. Settings of that section are passed to `__init__`.

### Creating an Input Plugin
```python
# plugins/inputs/my_server_input.py
from urllib.request import urlopen

from base import InputPlugin, Metric

class MyServerInput(InputPlugin):
    def __init__(self, url, timeout=5):
        self.url = url
        self.timeout = timeout

    def gather(self):
        # An error raised here is logged and counted by the agent
        with urlopen(self.url, timeout=self.timeout) as response:
            size = len(response.read())
        return [Metric(name="my_server", tags={"url": self.url}, fields={"bytes": size})]
```

### Creating an Output Plugin
```python
# plugins/outputs/my_server_output.py
import json
from urllib.request import Request, urlopen

from base import OutputPlugin

class MyServerOutput(OutputPlugin):
    def __init__(self, url, timeout=5):
        self.url = url
        self.timeout = timeout

    def write(self, metrics):
        # If this raises, the agent keeps the metrics and sends them again later
        data = [{"name": m.name, "tags": m.tags, "fields": m.fields, "time": m.timestamp} for m in metrics]
        request = Request(self.url, json.dumps(data).encode(), {"Content-Type": "application/json"})
        urlopen(request, timeout=self.timeout).close()
```

```toml
[inputs.myserver]
url = "http://localhost:8000/"
interval = 10              # handled by the agent, like the filters

[outputs.myserver]
url = "http://localhost:9000/metrics"
```

See the [Plugin Development Guide](docs/PLUGIN_DEVELOPMENT.md) for processors, aggregators and tests.

## 🐳 Docker Deployment

### Docker Architecture

```mermaid
graph TB
    subgraph "Docker Compose Stack"
        TELE[TelegrafPy Container<br/>:8080, :9090]
        INFLUX[InfluxDB<br/>:8086]
        REDIS[Redis<br/>:6379]
        GRAFANA[Grafana<br/>:3000]
        ELASTIC[Elasticsearch<br/>:9200]
        MQTT[MQTT Broker<br/>:1883]
        KAFKA[Kafka<br/>:9092]
    end

    TELE --> INFLUX
    TELE --> REDIS
    GRAFANA --> INFLUX
    TELE --> ELASTIC
    MQTT --> TELE
    KAFKA --> TELE

    EXT[External Systems] --> MQTT
    EXT --> KAFKA
    GRAFANA --> USER[Users/Dashboards]

    style TELE fill:#e1f5fe
    style INFLUX fill:#e8f5e8
    style GRAFANA fill:#fff3e0
```

### Deployment Profiles

```mermaid
graph LR
    BASE[Base: telegrafpy]

    BASE --> MON[+ monitoring<br/>Grafana]
    BASE --> ELASTIC[+ elastic<br/>Elasticsearch]
    BASE --> MQTTPROF[+ mqtt<br/>MQTT Broker]
    BASE --> KAFKAPROF[+ kafka<br/>Kafka + Zookeeper]

    MON --> FULL[Full Stack<br/>All Services]
    ELASTIC --> FULL
    MQTTPROF --> FULL
    KAFKAPROF --> FULL

    style BASE fill:#e8f5e8
    style FULL fill:#ffebee
```

### Available Services

| Service | Port | Purpose | Profile |
|---------|------|---------|---------|
| TelegrafPy | 8080, 9090 | Main agent with API and metrics | default |
| InfluxDB | 8086 | Time-series database | default |
| Redis | 6379 | Caching and real-time data | default |
| Grafana | 3000 | Visualization dashboard | monitoring |
| Elasticsearch | 9200 | Log-style metrics | elastic |
| MQTT Broker | 1883 | IoT data ingestion | mqtt |
| Kafka | 9092 | Message streaming | kafka |

### MQTT Broker
The broker only accepts clients with a login, and does not start without a password. Put it
into a file `.env` next to `docker-compose.yml` (git ignores it):

```bash
MQTT_PASSWORD=choose-a-long-password
# MQTT_BIND=0.0.0.0     # also accept sensors on other devices, not only this machine
```

Then enable `[inputs.mqtt]` in `config/docker.toml` and run `docker-compose --profile mqtt up -d`.
The agent logs in as `telegrafpy`. Give each sensor its own login:

```bash
docker-compose exec mosquitto mosquitto_passwd -b /mosquitto/data/passwd sensor1 its-password
docker-compose restart mosquitto
```

The connection is not encrypted, so passwords are readable on the way: open the port only in
a network that you trust. Every login may read and write all topics.

## 📈 Monitoring & Health

### Built-in Metrics
- Input/output rates per second
- Buffer utilization and health
- Plugin status and error counts
- Processing latency statistics
- Circuit breaker status

### Health Endpoints
With the web extension:
- `/health`: `"status"` is `degraded` when a plugin failed three times in a row or could not start. It always answers with HTTP 200, so that a server that is down does not make Docker or Kubernetes restart the agent
- `/plugins`: state, error count and last error of each plugin
- `/metrics`: the agent's counters for Prometheus, including errors per plugin and undelivered metrics per output

With the agentic extension, which the Kubernetes setup uses, `/health` is `degraded` for the same reasons, and `checks.plugins.failing` says how many plugins fail. The log names them.

### Grafana Dashboard
`docker-compose --profile monitoring up -d` starts Grafana on http://localhost:3000
(user `admin`) with the InfluxDB data source and a system dashboard: CPU, memory, disk and
network for each host. It is the start page, and its file is
`grafana/provisioning/dashboards/system.json`. Put your own dashboards next to it, or save
them in Grafana.

An agent in a container reports the CPU and memory of the Docker host, but the network and
disks of its container. Docker gives a new container a new host name; set `hostname:` in
`docker-compose.yml` to keep one name.

## ⚡ Performance Tuning

### Buffer Optimization
```toml
[buffer]
max_size = 100000      # Increase for high-throughput
batch_size = 1000      # Larger batches = better performance
num_partitions = 8     # More partitions = better concurrency
flush_interval = 0.5   # Lower = more real-time, higher = better efficiency
```

### Output Optimization
```toml
[output_manager]
timeout = 30.0         # Adjust based on output latency
circuit_breaker = true # Enable fault tolerance
retry_attempts = 3     # Retry failed operations
metric_buffer_limit = 10000 # Undelivered metrics kept per output (default)
# undelivered_path = "/var/lib/telegrafpy/data/undelivered" # Also keep them on disk
# crash_safe = true     # Write every metric to that folder as soon as it arrives
```

When a server is down, its output keeps the metrics in memory and sends them, oldest first, once the server is back. Beyond `metric_buffer_limit` the oldest are dropped. Data that the server refuses as invalid is logged and skipped.

When the agent stops, it tries once more to send what is waiting. The rest is lost unless you set `undelivered_path`: then it is saved there, one readable file per output, and sent first after the next start. During an outage the file is also updated at most every 10 seconds.

- Give every agent its own folder. In Docker and Kubernetes it must be on a volume.
- A crash loses what came in since the last save, and what the S3, cloud storage and Slack outputs were collecting for their next upload. With `crash_safe = true` it loses neither, at the price of more writing to the disk.
- Without `crash_safe`, a crash also loses metrics still in the `[buffer]` and in the open windows of aggregators and streaming processors. With it, they are restored at the next start.
- A power failure can still lose the last seconds, because the files are not forced onto the disk.
- After a crash the metrics of up to 10 seconds can be sent twice.

## 🔧 Troubleshooting

### Quick Diagnostics

```bash
# Check dependencies and configuration
python quickstart.py --check-deps
python quickstart.py --validate-only -c config/your_config.toml

# Validate any configuration file; also finds misspelled sections and settings
python validate_config.py config/your_config.toml

# List available configurations
python quickstart.py --list-configs
```

### Common Issues

1. **Configuration Errors**
   ```bash
   # Error: "Key name found without value"
   # Fix: TOML inline table syntax issue
   # Wrong: headers = {"key" = "value"}
   # Right: headers.key = "value"
   ```

2. **Missing Dependencies**
   ```bash
   # Error: "ModuleNotFoundError: No module named 'toml'"
   pip install toml psutil

   # For extensions:
   pip install numpy scikit-learn  # ML extension
   pip install fastapi uvicorn     # Web API extension
   pip install boto3 botocore      # AWS cloud extension
   ```

3. **High Memory Usage**
   - Reduce `buffer.max_size`
   - Increase `buffer.flush_interval`
   - Check for failing output plugins

4. **Plugin Failures**
   - Check plugin logs
   - Verify configuration parameters
   - Test connectivity to external services

### Debug Mode
```bash
python agent.py --config config.toml --debug
python quickstart.py --dry-run -c config.toml  # Safe testing
```

Permanently: `log_level` in `[global]`, or `level`, `log_file`, `max_bytes` and `backup_count` in `[logging]`. The environment variables `TELEGRAFPY_LOG_LEVEL` and `TELEGRAFPY_LOG_FILE` win over the file.

### Log Analysis
```bash
# View container logs
docker logs telegrafpy-agent -f

# Check specific plugin logs
grep "ERROR" /var/log/telegrafpy/telegrafpy.log
```

## 🚧 Current Limitations vs Telegraf

While TelegrafPy provides robust functionality, here are areas where it differs from full Telegraf:

| Feature | TelegrafPy | Telegraf |
|---------|------------|----------|
| Total Plugins | 76 | 300+ |
| Binary Distribution | A single program, for tagged releases | A single program and packages |
| Windows Support | Limited | Full |

## 🎯 Enhancement Opportunities

### Short-term Improvements
1. **Windows Support**: Improve Windows-specific plugins
2. **Web UI**: Add configuration and monitoring interface

See [TODO.md](TODO.md) for what is still open, and [Missing Features](docs/MISSING_FEATURES.md) for the comparison with Telegraf.

### Long-term Roadmap
1. **Multi-tenant Support**: Support multiple isolated configurations
2. **Custom Metrics**: Build-in custom metric collection framework
3. **Edge Computing**: Lightweight deployment for IoT gateways
4. **Cloud Native**: Kubernetes operator and Helm charts

## 📚 Documentation

- [Plugin Development Guide](docs/PLUGIN_DEVELOPMENT.md)
- [Getting Started and Configuration](docs/GETTING_STARTED.md)
- [Docker Deployment Guide](docs/GETTING_STARTED.md#docker-deployment)
- [System Architecture](docs/SYSTEM_ARCHITECTURE.md)

## 🤝 Contributing

1. Fork the repository
2. Create feature branch: `git checkout -b feature/amazing-feature`
3. Add your plugin to the appropriate directory
4. Write tests for your plugin
5. Update documentation
6. Submit pull request

## 📄 License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## 🙏 Acknowledgments

- Inspired by [InfluxData Telegraf](https://github.com/influxdata/telegraf)
- Built with Python asyncio for high performance
- Community-driven plugin ecosystem

---

**Made with ❤️ by Cem Akpolat**

*Bringing the power of Telegraf to the Python ecosystem*