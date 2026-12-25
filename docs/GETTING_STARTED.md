# TelegrafPy Getting Started Guide

This guide will help you get TelegrafPy up and running quickly, from basic system monitoring to advanced cloud integrations.

## 📋 Table of Contents

1. [System Requirements](#system-requirements)
2. [Installation Methods](#installation-methods)
3. [Configuration Basics](#configuration-basics)
4. [Usage Examples](#usage-examples)
5. [Extension Setup](#extension-setup)
6. [Docker Deployment](#docker-deployment)
7. [Troubleshooting](#troubleshooting)

## System Requirements

### Minimum Requirements
- **Python**: 3.8 or higher
- **Memory**: 512MB RAM
- **Disk**: 100MB free space
- **OS**: Linux, macOS, Windows (Linux recommended)

### Extension Requirements
- **ML Extension**: numpy, scikit-learn (500MB+ memory recommended)
- **Web API**: fastapi, uvicorn
- **Cloud Extension**: boto3 (AWS), azure-* (Azure), google-* (GCP)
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
python main_v2.py --help
```

### Method 2: Docker (Production Ready)

```bash
# 1. Clone repository
git clone <repository-url>
cd telegrafpy

# 2. Start with Docker Compose
docker-compose up -d telegrafpy-core

# 3. Check status
docker-compose ps
docker-compose logs telegrafpy-core
```

### Method 3: System-wide Installation

```bash
# 1. Clone repository
git clone <repository-url>
cd telegrafpy

# 2. Install system-wide (requires sudo)
sudo pip3 install -r requirements.txt

# 3. Run directly
python3 main_v2.py --config config/telegraf_basic.toml
```

## Configuration Basics

### Understanding Configuration Structure

TelegrafPy uses TOML configuration files with this structure:

```toml
# Global settings (always present)
[global]
debug = false
log_level = "INFO"
data_format = "json"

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
| `telegraf_basic.toml` | System monitoring | None | Beginner |
| `phase2_ml_config.toml` | Anomaly detection | ML | Intermediate |
| `phase2_streaming_config.toml` | Real-time analytics | Streaming | Intermediate |
| `phase2_web_config.toml` | REST API management | Web API | Intermediate |
| `phase2_cloud_config.toml` | AWS monitoring | Cloud | Advanced |

## Usage Examples

### Example 1: Basic System Monitoring

**Goal**: Monitor CPU, memory, and network on local system

```bash
# 1. Use basic configuration
cp config/telegraf_basic.toml config/my_basic.toml

# 2. Edit if needed (optional)
nano config/my_basic.toml

# 3. Run
python main_v2.py --config config/my_basic.toml
```

**Expected Output**:
```json
{"name": "cpu", "fields": {"usage_user": 15.2, "usage_system": 3.1}, "timestamp": 1703123400}
{"name": "ram", "fields": {"used_percent": 67.8, "available": 2147483648}, "timestamp": 1703123400}
{"name": "network", "fields": {"bytes_sent": 1024, "bytes_recv": 2048}, "timestamp": 1703123400}
```

### Example 2: Machine Learning Anomaly Detection

**Goal**: Detect anomalies in CPU and memory usage

```bash
# 1. Install ML dependencies
pip install numpy scikit-learn

# 2. Use ML configuration
python main_v2.py --config config/phase2_ml_config.toml
```

**What happens**:
- Collects CPU/RAM metrics every 10 seconds
- Trains Isolation Forest model on first 100 data points
- Outputs anomalies with confidence scores
- Updates model every hour

**Expected Output**:
```json
{"name": "cpu_anomaly", "fields": {"anomaly_score": -0.45, "is_anomaly": true, "confidence": 0.89}, "timestamp": 1703123400}
```

### Example 3: Real-time Stream Analytics

**Goal**: Real-time windowed aggregations

```bash
# 1. Use streaming configuration
python main_v2.py --config config/phase2_streaming_config.toml
```

**What happens**:
- Collects metrics at high frequency (5-second intervals)
- Creates 30-second tumbling windows
- Outputs real-time aggregations (mean, count, max)
- Provides 5-minute sliding window trends

**Expected Output**:
```json
{"name": "realtime_cpu", "fields": {"usage_mean": 23.4, "usage_count": 6, "usage_max": 45.1}, "tags": {"window_type": "tumbling"}}
```

### Example 4: Web API Management

**Goal**: Monitor TelegrafPy via REST API

```bash
# 1. Install web dependencies
pip install fastapi uvicorn

# 2. Start with web API
python main_v2.py --config config/phase2_web_config.toml

# 3. Test API (in another terminal)
curl http://localhost:8080/health
curl http://localhost:8080/api/metrics/status
curl http://localhost:8080/api/plugins/status
```

**Available Endpoints**:
- `GET /health` - Basic health check
- `GET /health/detailed` - Detailed system status
- `GET /api/metrics/status` - Metrics processing status
- `GET /api/plugins/status` - All plugin status
- `POST /api/config/reload` - Reload configuration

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
python main_v2.py --config config/phase2_cloud_config.toml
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
    B --> C{Model Trained?}
    C -->|No| D[Training Mode<br/>Collect 100+ samples]
    C -->|Yes| E[Prediction Mode]

    D --> F[Train Isolation Forest]
    F --> E

    E --> G[Calculate Anomaly Score]
    G --> H{Score < Threshold?}
    H -->|Yes| I[Normal Metric]
    H -->|No| J[Anomaly Detected]

    J --> K[Enhanced Metric<br/>+ Anomaly Info]
    I --> L[Original Metric]

    K --> M[Output Pipeline]
    L --> M

    N[Timer: Update Interval] --> O[Retrain Model]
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
contamination = 0.05        # Expect 5% anomalies
sensitivity = 0.8           # High sensitivity
training_enabled = true     # Enable online learning
update_interval = 3600      # Update model hourly
```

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
api_key = "your-secure-key"     # Optional authentication
enable_cors = true              # For web dashboard
```

**Use Cases**:
- Remote monitoring and management
- Integration with custom dashboards
- Automated health checking
- Configuration management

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

# Azure (optional)
pip install azure-identity azure-monitor-query

# GCP (optional)
pip install google-cloud-monitoring google-auth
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

## Docker Deployment

### Single Container (Simple)

```bash
# 1. Build and run
docker-compose up -d telegrafpy-core

# 2. View logs
docker-compose logs -f telegrafpy-core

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
cp config/phase2_ml_config.toml docker/config/my_config.toml

# 2. Edit docker-compose.yml to use your config
nano docker-compose.yml
# Change: ./config/telegraf_basic.toml:/app/config/telegraf_basic.toml:ro
# To:     ./docker/config/my_config.toml:/app/config/telegraf_basic.toml:ro

# 3. Run with custom config
docker-compose up -d
```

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
python main_v2.py --config your_config.toml --debug

# 2. Check specific plugin logs
grep "ERROR\|WARN" logs/telegrafpy.log | grep plugin_name

# 3. Test individual components
python -c "from plugins.inputs.cpu import CPUInput; print('CPU plugin OK')"

# 4. Validate configuration
python main_v2.py --config your_config.toml --validate-config
```

#### 5. Docker Issues

**Problem**: Container won't start or crashes

**Debug Steps**:
```bash
# 1. Check container logs
docker-compose logs telegrafpy-core

# 2. Interactive debugging
docker-compose run --rm telegrafpy-core bash
python main_v2.py --config /app/config/telegraf_basic.toml --debug

# 3. Check file permissions
ls -la config/
ls -la docker/

# 4. Rebuild if needed
docker-compose build --no-cache telegrafpy-core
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
max_concurrent = 20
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
2. **Validate config**: Use `--debug` and `--dry-run` flags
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

For more advanced topics, see the main [README.md](README.md) and configuration examples in the `config/` directory.