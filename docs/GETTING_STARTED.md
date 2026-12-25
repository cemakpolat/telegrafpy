# TelegrafPy Getting Started Guide

This guide will help you get TelegrafPy up and running quickly, from basic system monitoring to advanced cloud integrations.

## 📋 Table of Contents

1. [System Requirements](#system-requirements)
2. [Installation Methods](#installation-methods)
3. [Configuration Basics](#configuration-basics)
4. [Usage Examples](#usage-examples)
5. [Extension Setup](#extension-setup)
6. [Docker Deployment](#docker-deployment)
7. [Running as a Linux Service](#running-as-a-linux-service)
8. [Troubleshooting](#troubleshooting)

## System Requirements

### Minimum Requirements
- **Python**: 3.10 or higher
- **Memory**: 512MB RAM
- **Disk**: 100MB free space
- **OS**: Linux, macOS, Windows (Linux recommended)

### Extension Requirements
- **ML Extension**: numpy, scikit-learn (500MB+ memory recommended)
- **Web API**: fastapi, uvicorn
- **Cloud Extension**: boto3 (AWS only; Azure and GCP are not implemented)
- **Streaming**: Built-in (uses Python asyncio)

## Installation Methods

### Method 1: Python Virtual Environment (Recommended)

```bash
# 1. Create virtual environment
python3 -m venv telegrafpy-env
source telegrafpy-env/bin/activate  # On Windows: telegrafpy-env\Scripts\activate

# 2. Clone repository
git clone <repository-url>
cd telegrafpy

# 3. Install dependencies
pip install -r requirements.txt

# 4. Test installation
python agent.py --help
```

### Method 2: Docker (Production Ready)

```bash
# 1. Clone repository
git clone <repository-url>
cd telegrafpy

# 2. Start with Docker Compose
docker-compose up -d telegrafpy

# 3. Check status
docker-compose ps
docker-compose logs telegrafpy
```

### Method 3: System-wide Installation

```bash
# 1. Clone repository
git clone <repository-url>
cd telegrafpy

# 2. Install system-wide (requires sudo)
sudo pip3 install -r requirements.txt

# 3. Run directly
python3 agent.py --config config/system_basic.toml
```

## Configuration Basics

### Understanding Configuration Structure

TelegrafPy uses TOML configuration files with this structure:

```toml
# Global settings (always present)
[global]
debug = false
log_level = "INFO"

# Phase 2 Extensions (optional - default: all disabled)
[extensions]
ml_enabled = false
streaming_enabled = false
web_enabled = false
cloud_enabled = false

# Core components (Phase 1)
[buffer]
max_size = 10000
batch_size = 100

[inputs.cpu]
interval = 30

[outputs.console]
format = "json"
```

### Configuration Templates

Choose the right starting template:

| Template | Use Case | Extensions | Complexity |
|----------|----------|------------|------------|
| `system_basic.toml` | System monitoring | None | Beginner |
| `ml.toml` | Anomaly detection | ML | Intermediate |
| `streaming.toml` | Real-time analytics | Streaming | Intermediate |
| `web_api.toml` | Status over HTTP | Web API | Intermediate |
| `cloud.toml` | AWS monitoring | Cloud | Advanced |
| `more_plugins_example.toml` | Settings to copy for services, databases and cloud monitoring | None | Intermediate |

## Usage Examples

### Example 1: Basic System Monitoring

**Goal**: Monitor CPU, memory, and network on local system

```bash
# 1. Use basic configuration
cp config/system_basic.toml config/my_basic.toml

# 2. Edit if needed (optional)
nano config/my_basic.toml

# 3. Run
python agent.py --config config/my_basic.toml
```

The network input reads `eth0` and `wlan0`; change `interfaces` if yours have other names.

**Expected Output** (shortened):
```json
{"name": "cpu", "tags": {"host": "my-host", "cpu": "cpu-total", "environment": "development"}, "fields": {"usage_percent": 15.2, "cpu_count": 12, "user_time": 343415.4, "system_time": 162130.8, "idle_time": 862689.5}, "timestamp": 1703123400}
{"name": "ram", "tags": {"host": "my-host", "environment": "development"}, "fields": {"total": 25769803776, "available": 6058311680, "used": 9085960192, "percent": 76.5}, "timestamp": 1703123400}
```

### Example 2: Machine Learning Anomaly Detection

**Goal**: Detect anomalies in CPU and memory usage

```bash
# 1. Install ML dependencies
pip install numpy scikit-learn

# 2. Use ML configuration
python agent.py --config config/ml.toml
```

**What happens**:
- Collects CPU/RAM metrics every 10 seconds
- Learns the normal range of every series from its first 100 samples (about 17 minutes)
- Adds an anomaly score to each metric, tags its severity and names the unusual field
- Saves what it learned, so a restart does not start over
- Updates the normal range every minute

**Expected Output**:
```json
{"name": "cpu", "fields": {"usage_percent": 97.0, "anomaly_detected": 1, "anomaly_score": -0.12, "anomaly_threshold": -0.3, "anomaly_field": "usage_percent"}, "tags": {"anomaly_severity": "warning", "anomaly_type": "statistical"}, "timestamp": 1703123400}
```

### Example 3: Real-time Stream Analytics

**Goal**: Real-time windowed aggregations

```bash
# 1. Use streaming configuration
python agent.py --config config/streaming.toml
```

**What happens**:
- Collects metrics at high frequency (5-second intervals)
- Creates 30-second tumbling windows
- Outputs real-time aggregations (mean, count, max)
- Provides 5-minute sliding window trends

**Expected Output** (shortened):
```json
{"name": "realtime_cpu", "tags": {"host": "my-host", "window_type": "tumbling"}, "fields": {"usage_percent_count": 65, "usage_percent_mean": 23.4, "usage_percent_max": 45.1}, "timestamp": 1703123400}
```

### Example 4: Web API Management

**Goal**: Monitor TelegrafPy via REST API

```bash
# 1. Install web dependencies
pip install fastapi uvicorn

# 2. Set the API key and start with web API
export TELEGRAFPY_API_KEY=choose-a-secret
python agent.py --config config/web_api.toml

# 3. Test API (in another terminal)
curl http://localhost:8080/health
curl -H "X-API-Key: $TELEGRAFPY_API_KEY" http://localhost:8080/status
curl -H "X-API-Key: $TELEGRAFPY_API_KEY" http://localhost:8080/plugins
```

**Available Endpoints**:
- `GET /health`, `GET /health/detailed` - Health checks (no key needed)
- `GET /status` - Agent status
- `GET /plugins` - Configured plugins and their state
- `GET /metrics` - The agent's own counters, in Prometheus text format
- `GET /api/extensions/status` - Extension status
- `GET /api/config/summary` - Configuration sections and plugin names

The API only reads, unless you [allow changes](#changing-the-agent-over-http). The usual way to change the configuration is to edit the file: the agent reloads it when it is saved.

### Example 5: AWS Cloud Monitoring

**Goal**: Monitor AWS EC2, RDS, Lambda via CloudWatch

```bash
# 1. Setup AWS credentials
export AWS_PROFILE=default
# Or: aws configure

# 2. Install AWS dependencies
pip install boto3 botocore

# 3. Test AWS connection
aws sts get-caller-identity

# 4. Run cloud monitoring
python agent.py --config config/cloud.toml
```

**What happens**:
- Auto-discovers EC2, RDS, Lambda resources
- Collects CloudWatch metrics with 5-minute intervals
- Tags metrics with resource IDs and regions
- Handles AWS API rate limits automatically

## Extension Setup

### Machine Learning Extension

```mermaid
graph TD
    A[Raw Metrics] --> B[Feature Extraction]
    B --> C{100 samples<br/>seen?}
    C -->|No| D[Collect samples]
    C -->|Yes| E[Compare with<br/>normal range]

    D --> F[Learn normal range]
    F --> E

    E --> G[Calculate Anomaly Score]
    G --> H{Score < 0?}
    H -->|No| I[Normal Metric]
    H -->|Yes| J[Anomaly Detected]

    J --> K[Enhanced Metric<br/>+ Anomaly Info]
    I --> L[Metric + Score]

    K --> M[Output Pipeline]
    L --> M

    N[Timer: Update Interval] --> O[Learn normal range again]
    O --> E

    style D fill:#fff3e0
    style J fill:#ffebee
    style F fill:#e8f5e8
```

**Dependencies**:
```bash
pip install numpy scikit-learn
```

**Configuration**:
```toml
[extensions]
ml_enabled = true

[extensions.ml.processors.anomaly_detection]
contamination = 0.05        # Up to 5% of the learned samples may be unusual
sensitivity = 0.8           # 0.0 to 1.0, higher finds smaller deviations
training_enabled = true     # Enable online learning
update_interval = 60        # Seconds between updates of the normal range
```

Settings for all ML processors go in `[extensions.ml]`; a processor's own table wins:

| Setting | Meaning | Per processor |
|---------|---------|---------------|
| `models_path` | Folder for what was learned, one file per processor | `model_path` (a file) |
| `auto_training` | Learn from incoming metrics | `training_enabled` |
| `training_window` | Most recent samples kept per series | `training_window` |

Every combination of metric name and tags has its own normal range. Values that only grow, such as bytes sent, are judged by how fast they grow. A lasting change is reported until it makes up a good part of the last samples; after that it is normal. Each field is judged by itself: values that are normal alone but do not fit together are not noticed.

**Use Cases**:
- Server performance anomaly detection
- IoT sensor outlier identification
- Network traffic anomaly detection
- Application performance monitoring

### Streaming Extension

```mermaid
graph LR
    A[Incoming Metrics] --> B[Stream Buffer]

    B --> C[Window Assignment]
    C --> D[Tumbling Window<br/>30s non-overlapping]
    C --> E[Sliding Window<br/>5min with 1min slides]

    D --> F[Window Complete?]
    E --> G[Window Complete?]

    F -->|Yes| H[Aggregate Functions<br/>mean, count, max, etc.]
    G -->|Yes| I[Trend Analysis<br/>stddev, min, max]

    H --> J[Realtime Metrics]
    I --> K[Trending Metrics]

    J --> L[Output Pipeline]
    K --> L

    style D fill:#e3f2fd
    style E fill:#e8f5e8
    style H fill:#fff3e0
    style I fill:#ffebee
```

**Dependencies**: Built-in (no additional packages needed)

**Configuration**:
```toml
[extensions]
streaming_enabled = true

[extensions.streaming.processors.realtime_aggregator]
window_size = 30.0              # 30-second windows
aggregation_functions = ["mean", "count", "max"]
group_by_tags = ["host", "service"]
```

Settings for all streaming processors go in `[extensions.streaming]`; a processor's own table wins:

| Setting | Meaning | Per processor |
|---------|---------|---------------|
| `default_window_size` | Window length in seconds | `window_size` |
| `default_processing_interval` | Seconds between checks for finished windows | `processing_interval` |
| `max_active_windows` | Most windows kept open; beyond it the oldest is sent early | `max_active_windows` |

**Use Cases**:
- Real-time dashboard feeds
- Alerting based on windowed metrics
- Trend analysis with sliding windows
- High-frequency data reduction

### Web API Extension

**Dependencies**:
```bash
pip install fastapi uvicorn
```

**Configuration**:
```toml
[extensions]
web_enabled = true

[extensions.web]
port = 8080
host = "127.0.0.1"              # "0.0.0.0" to serve other machines
api_key = "${secret:env:TELEGRAFPY_API_KEY}"  # read from the environment
enable_cors = true              # For web dashboard
request_timeout = 30.0          # answer 504 after this many seconds
```

If the variable is not set, the web API does not start. Send the key as `X-API-Key: <key>` or `Authorization: Bearer <key>`.

#### Changing the agent over HTTP

This is off by default. It needs a second key, which must have at least 16 characters and differ from `api_key`:

```toml
[extensions.web]
admin_key = "${secret:env:TELEGRAFPY_ADMIN_KEY}"
allow_config_changes = true   # only for the last command below
```

```bash
curl -X POST -H "X-API-Key: $TELEGRAFPY_ADMIN_KEY" http://localhost:8080/api/plugins/input_cpu/restart  # or pause, resume
curl -X PUT -H "X-API-Key: $TELEGRAFPY_ADMIN_KEY" -H "Content-Type: application/toml" \
     --data-binary @new.toml http://localhost:8080/api/config
```

- `GET /plugins` lists the plugin names. A paused plugin runs again after a restart of the agent.
- A new configuration replaces the whole file. The agent must be able to write to it and to its folder. The old one is kept as `<name>.bak`, and stays active if the agent rejects the new one.
- **Whoever has the admin key and may change the configuration can run any program** with the rights of the agent, because a configuration can name programs to run. Leave `allow_config_changes` off if you do not need it.
- The API has no encryption of its own. Put a reverse proxy with HTTPS in front before you send the key over a network.

**Use Cases**:
- Remote monitoring
- Integration with custom dashboards
- Automated health checking

### Cloud Extension

```mermaid
graph TB
    A[AWS Account] --> B[Resource Discovery]

    B --> C[EC2 Instances]
    B --> D[RDS Instances]
    B --> E[Lambda Functions]
    B --> F[S3 Buckets]

    C --> G[CloudWatch Metrics]
    D --> G
    E --> G
    F --> G

    G --> H[Metric Collection<br/>5min intervals]
    H --> I[Tag Enhancement<br/>region, resource_id, etc.]
    I --> J[Rate Limit Handling]
    J --> K[TelegrafPy Pipeline]

    L[Auto-Discovery<br/>Cache: 1 hour] --> B

    style A fill:#fff8e1
    style B fill:#e8f5e8
    style G fill:#e3f2fd
    style K fill:#f3e5f5
```

**Dependencies**:
```bash
# AWS
pip install boto3 botocore
```

**AWS Configuration**:
```toml
[extensions]
cloud_enabled = true

[extensions.cloud.aws]
region = "us-east-1"
auto_discover_resources = true
resource_types = ["ec2", "rds", "lambda"]
```

`[extensions.cloud.aws]` holds the region and credentials for the CloudWatch input. `[extensions.cloud]` takes `default_collection_interval`, `default_period`, `default_delay`, `auto_discover_resources` and `resource_discovery_ttl` (all in seconds, except `auto_discover_resources`). Settings in `[extensions.cloud.inputs.cloudwatch]` win over both.

## Docker Deployment

### Single Container (Simple)

```bash
# 1. Build and run
docker-compose up -d telegrafpy

# 2. View logs
docker-compose logs -f telegrafpy

# 3. Stop
docker-compose down
```

### Full Stack (Production)

```bash
# 1. Start full monitoring stack
docker-compose --profile monitoring up -d

# 2. Access services
# - TelegrafPy: http://localhost:8080 (if web extension enabled)
# - Grafana: http://localhost:3000
# - InfluxDB: http://localhost:8086

# 3. Check all services
docker-compose ps
```

### Custom Configuration

```bash
# 1. Create custom config
cp config/ml.toml config/my_config.toml

# 2. Edit docker-compose.yml to use your config
nano docker-compose.yml
# Change: ./config/docker.toml:/app/config/telegrafpy.toml:ro
# To:     ./config/my_config.toml:/app/config/telegrafpy.toml:ro

# 3. Run with custom config
docker-compose up -d
```

## Running as a Linux Service

### With a package

For systems with systemd and glibc 2.35 or newer, such as Ubuntu 22.04, Debian 12 and Fedora. Releases after 1.0.1 have a `.deb` and an `.rpm` for Intel/AMD and ARM processors. Download the one for your system from the [releases](https://github.com/cemakpolat/telegrafpy/releases), then:

```bash
sudo apt install ./telegrafpy_*.deb     # Ubuntu, Debian
sudo dnf install ./telegrafpy-*.rpm     # Fedora

sudo nano /etc/telegrafpy/telegrafpy.toml
sudo systemctl enable --now telegrafpy
```

- To update, install the newer package the same way. It keeps your configuration and restarts the service if it is running.
- `apt remove` and `dnf remove` keep the data and a changed configuration (`dnf` renames it to `telegrafpy.toml.rpmsave`). `apt purge` deletes both, and the logs.
- To build the packages yourself: `packaging/linux/build.sh`. To test them in containers: `packaging/linux/try.sh`.

The notes on folders, logs and secrets below apply here too.

### From the source code

`systemd/telegrafpy.service` starts the agent at boot, restarts it after a crash and gives it only the rights it needs. It expects the code in `/opt/telegrafpy`:

```bash
sudo git clone https://github.com/cemakpolat/telegrafpy /opt/telegrafpy
sudo python3 -m venv /opt/telegrafpy/.venv
sudo /opt/telegrafpy/.venv/bin/pip install -r /opt/telegrafpy/requirements.txt
sudo useradd --system --home-dir /var/lib/telegrafpy --shell /usr/sbin/nologin telegrafpy

sudo mkdir -p /etc/telegrafpy
sudo cp /opt/telegrafpy/config/system_basic.toml /etc/telegrafpy/telegrafpy.toml
sudo cp /opt/telegrafpy/systemd/telegrafpy.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now telegrafpy

systemctl status telegrafpy
journalctl -u telegrafpy -f
```

- The service can only write to `/var/lib/telegrafpy` and `/var/log/telegrafpy`. Relative paths, such as those of file outputs, start in `/var/lib/telegrafpy`.
- The agent's log is in the journal and in `/var/log/telegrafpy/telegrafpy.log`.
- Put secrets as `NAME=value` lines into `/etc/telegrafpy/environment`, make it readable for root only, and use them as `${secret:env:NAME}`.

## Running Without Python

Each [release](https://github.com/cemakpolat/telegrafpy/releases) has a single program for Linux, macOS and Windows with everything in it.

You can also build it yourself with PyInstaller. Build it on the kind of system it will run on, such as Windows for Windows:

```bash
pip install -r requirements.txt pyinstaller
pyinstaller packaging/telegrafpy.spec
./dist/telegrafpy --config config/system_basic.toml
```

It contains the client libraries that are installed when you build it, so first install those you need, for example `boto3`. On Linux it runs on systems with the same or a newer glibc.

## Running as a Windows Service

[WinSW](https://github.com/winsw/winsw/releases) runs the program as a service.

1. Download or build the program as described above and copy it as `telegrafpy.exe` to `C:\Program Files\TelegrafPy`.
2. Copy WinSW into the same folder as `telegrafpy-service.exe`, together with `packaging/telegrafpy-service.xml`.
3. Put your configuration into `C:\ProgramData\TelegrafPy\telegrafpy.toml`. The log is written to the same folder.
4. In a terminal opened as administrator, run:

```bat
cd "C:\Program Files\TelegrafPy"
telegrafpy-service.exe install
telegrafpy-service.exe start
```

The service runs as the system account. Let only administrators change the folder in `C:\ProgramData`, because the configuration can name programs to run.

## Troubleshooting

### Common Issues and Solutions

#### 1. Import Errors

**Problem**: `ModuleNotFoundError: No module named 'numpy'`

**Solution**:
```bash
# Check which extensions are enabled
grep "_enabled.*true" config/your_config.toml

# Install required dependencies
pip install numpy scikit-learn  # for ML
pip install fastapi uvicorn     # for Web API
pip install boto3 botocore      # for AWS
```

#### 2. AWS Authentication Issues

**Problem**: `Unable to locate credentials`

**Solutions**:
```bash
# Option 1: AWS CLI
aws configure
aws sts get-caller-identity

# Option 2: Environment variables
export AWS_ACCESS_KEY_ID=your-key
export AWS_SECRET_ACCESS_KEY=your-secret

# Option 3: IAM roles (on EC2)
# Use instance profile - no configuration needed

# Option 4: Configuration file
# Add to your config:
# [extensions.cloud.aws]
# access_key_id = "your-key"
# secret_access_key = "your-secret"
```

#### 3. High Memory Usage

**Problem**: Python process using too much memory

**Solutions**:
```toml
# Reduce buffer sizes
[buffer]
max_size = 5000      # Reduce from default 10000
batch_size = 50      # Reduce from default 100

# Disable unused extensions
[extensions]
ml_enabled = false
streaming_enabled = false

# Reduce collection frequency
[inputs.cpu]
interval = 60        # Increase from 30
```

#### 4. Plugin Failures

**Problem**: Plugins showing as failed or unhealthy

```mermaid
flowchart TD
    A[Plugin Failure] --> B{Check Logs}
    B --> C[Enable Debug Mode<br/>--debug flag]
    C --> D{Extension Issue?}

    D -->|Yes| E[Check Dependencies<br/>pip list]
    D -->|No| F[Check Core Plugin]

    E --> G{Dependencies OK?}
    G -->|No| H[Install Missing<br/>pip install xyz]
    G -->|Yes| I[Check Config]

    F --> J{Config Valid?}
    J -->|No| K[Fix Config<br/>Check examples]
    J -->|Yes| L[Test Individual Plugin]

    H --> M[Restart TelegrafPy]
    I --> M
    K --> M
    L --> N{Plugin Works?}

    N -->|Yes| O[Check Integration]
    N -->|No| P[Check Permissions<br/>Network Access]

    style A fill:#ffebee
    style M fill:#e8f5e8
    style P fill:#fff3e0
```

**Debug Steps**:
```bash
# 1. Enable debug logging
python agent.py --config your_config.toml --debug

# 2. Check specific plugin logs
grep "ERROR\|WARN" telegrafpy.log | grep plugin_name

# 3. Test individual components
python -c "from plugins.inputs.cpu_input import CPUInputPlugin; print('CPU plugin OK')"

# 4. Validate configuration
python agent.py --config your_config.toml --validate-config
```

#### 5. Docker Issues

**Problem**: Container won't start or crashes

**Debug Steps**:
```bash
# 1. Check container logs
docker-compose logs telegrafpy

# 2. Interactive debugging
docker-compose run --rm telegrafpy bash
python agent.py --config /app/config/telegrafpy.toml --debug

# 3. Check file permissions
ls -la config/

# 4. Rebuild if needed
docker-compose build --no-cache telegrafpy
```

### Performance Optimization

#### For High-Throughput Environments

```toml
[buffer]
max_size = 50000
batch_size = 500
num_partitions = 8
flush_interval = 2.0

[output_manager]
timeout = 60.0
```

#### For Low-Resource Environments

```toml
[buffer]
max_size = 1000
batch_size = 50
num_partitions = 2
flush_interval = 5.0

# Reduce collection frequency
[inputs.cpu]
interval = 120

[inputs.ram]
interval = 120
```

### Getting Help

1. **Check logs**: Always start with log files
2. **Validate config**: Use the `--validate-config` flag, and `--debug` for more log output
3. **Test components**: Import and test individual plugins
4. **Check dependencies**: Verify all required packages are installed
5. **Review examples**: Compare your config with working templates

### Next Steps

Once you have TelegrafPy running:

1. **Customize inputs**: Add/remove input plugins for your needs
2. **Configure outputs**: Set up your preferred data destinations
3. **Enable extensions**: Try ML, streaming, or cloud extensions
4. **Set up monitoring**: Use Grafana or similar for visualization
5. **Automate deployment**: Set up systemd services or Kubernetes deployments

For more advanced topics, see the main [README.md](../README.md) and configuration examples in the `config/` directory.