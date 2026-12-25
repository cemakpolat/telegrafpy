# TelegrafPy System Architecture

This document provides detailed architectural diagrams and technical specifications for TelegrafPy.

## 🏗️ Complete System Overview

```mermaid
graph TB
    subgraph "Data Sources"
        SYS[System Metrics<br/>CPU, RAM, Network]
        K8S[Kubernetes<br/>Pods, Services, Nodes]
        DOCKER[Docker<br/>Container Stats]
        MQTT_SRC[MQTT Brokers<br/>IoT Sensors]
        HTTP_SRC[HTTP APIs<br/>Custom Endpoints]
        AWS_SRC[AWS CloudWatch<br/>EC2, RDS, Lambda]
    end

    subgraph "TelegrafPy Core Engine"
        subgraph "Phase 1 - Core Pipeline"
            INPUT[Input Plugins]
            PROC[Processors]
            AGG[Aggregators]
            OUTPUT[Output Plugins]

            INPUT --> PROC
            PROC --> AGG
            AGG --> OUTPUT
        end

        subgraph "Phase 2 - Extensions"
            ML[ML Extension<br/>Anomaly Detection]
            STREAM[Streaming<br/>Windowed Analytics]
            WEB[Web API<br/>REST Management]
            CLOUD[Cloud Integration<br/>AWS, Azure, GCP]
        end

        BUFFER[Multi-Partition Buffer<br/>Backpressure Management]
        PLUGIN_MGR[Plugin Manager<br/>Health & Lifecycle]
        CONFIG[Configuration<br/>Hot Reload & Secrets]

        INPUT --> BUFFER
        BUFFER --> OUTPUT
        PLUGIN_MGR -.-> INPUT
        PLUGIN_MGR -.-> OUTPUT
    end

    subgraph "Data Destinations"
        CONSOLE[Console Output]
        INFLUX[InfluxDB<br/>Time Series]
        PROM[Prometheus<br/>Metrics Export]
        ELASTIC[Elasticsearch<br/>Log Analytics]
        FILE_OUT[File Storage<br/>JSON/CSV]
        REDIS_OUT[Redis<br/>Real-time Cache]
    end

    subgraph "Management & Monitoring"
        GRAFANA[Grafana<br/>Dashboards]
        API_USERS[API Clients<br/>Management Apps]
        ALERTS[Alert Systems<br/>PagerDuty, Slack]
    end

    SYS --> INPUT
    K8S --> INPUT
    DOCKER --> INPUT
    MQTT_SRC --> INPUT
    HTTP_SRC --> INPUT
    AWS_SRC --> CLOUD

    ML -.-> PROC
    STREAM -.-> AGG
    WEB -.-> API_USERS
    CLOUD -.-> INPUT

    OUTPUT --> CONSOLE
    OUTPUT --> INFLUX
    OUTPUT --> PROM
    OUTPUT --> ELASTIC
    OUTPUT --> FILE_OUT
    OUTPUT --> REDIS_OUT

    INFLUX --> GRAFANA
    PROM --> GRAFANA
    ELASTIC --> ALERTS

    style INPUT fill:#e1f5fe
    style OUTPUT fill:#e8f5e8
    style ML fill:#ffebee
    style STREAM fill:#e3f2fd
    style WEB fill:#f3e5f5
    style CLOUD fill:#fff8e1
    style BUFFER fill:#fff3e0
```

## 🔄 Data Flow Architecture

```mermaid
sequenceDiagram
    participant SRC as Data Sources
    participant INP as Input Plugins
    participant BUF as Buffer Manager
    participant PROC as Processors
    participant AGG as Aggregators
    participant EXT as Extensions
    participant OUT as Output Plugins
    participant DEST as Destinations

    Note over SRC,DEST: Data Collection Cycle (Every 30s)

    SRC->>INP: Raw metrics
    INP->>BUF: Structured metrics

    Note over BUF: Multi-partition buffering<br/>Backpressure handling

    BUF->>PROC: Batched metrics
    PROC->>PROC: Add tags, transform
    PROC->>AGG: Processed metrics
    AGG->>AGG: Statistics, histograms

    par Extension Processing
        AGG->>EXT: ML anomaly detection
        EXT-->>AGG: Enhanced metrics
    and
        AGG->>EXT: Streaming windows
        EXT-->>AGG: Aggregated streams
    end

    AGG->>OUT: Final metrics
    OUT->>DEST: Formatted output

    Note over DEST: InfluxDB, Prometheus,<br/>Files, APIs, etc.
```

## 🧩 Extension Architecture

```mermaid
graph TB
    subgraph "Extension Manager"
        DISCOVERY[Dependency Discovery<br/>Check available packages]
        LOADER[Dynamic Loading<br/>Import extensions]
        REGISTRY[Extension Registry<br/>Available processors]
    end

    subgraph "ML Extension Detail"
        ML_BASE[MLProcessor Base]
        ML_MODEL[MLModel Interface]
        ISOLATION[Isolation Forest<br/>Anomaly Detection]
        TRAINING[Online Learning<br/>Model Updates]

        ML_BASE --> ML_MODEL
        ML_MODEL --> ISOLATION
        ISOLATION --> TRAINING
    end

    subgraph "Streaming Extension Detail"
        STREAM_BASE[StreamProcessor Base]
        WINDOW[Stream Windows<br/>Tumbling, Sliding]
        AGG_FUNCS[Aggregation Functions<br/>mean, sum, count, etc.]
        ASYNC_PROC[Async Processing<br/>Background loops]

        STREAM_BASE --> WINDOW
        WINDOW --> AGG_FUNCS
        AGG_FUNCS --> ASYNC_PROC
    end

    subgraph "Cloud Extension Detail"
        CLOUD_BASE[CloudProvider Base]
        AWS_IMPL[AWS Implementation<br/>CloudWatch, Auto-discovery]
        AZURE_IMPL[Azure Implementation<br/>Future]
        GCP_IMPL[GCP Implementation<br/>Future]

        CLOUD_BASE --> AWS_IMPL
        CLOUD_BASE --> AZURE_IMPL
        CLOUD_BASE --> GCP_IMPL
    end

    DISCOVERY --> LOADER
    LOADER --> REGISTRY

    REGISTRY --> ML_BASE
    REGISTRY --> STREAM_BASE
    REGISTRY --> CLOUD_BASE

    style DISCOVERY fill:#e8f5e8
    style ML_BASE fill:#ffebee
    style STREAM_BASE fill:#e3f2fd
    style CLOUD_BASE fill:#fff8e1
```

## 📈 Performance Characteristics

### Throughput Specifications

| Component | Metrics/Second | Memory Usage | CPU Usage |
|-----------|---------------|--------------|-----------|
| Core Pipeline | 10,000+ | 100-500 MB | 5-15% |
| ML Extension | 1,000+ | 200-1000 MB | 10-25% |
| Streaming Extension | 5,000+ | 150-300 MB | 8-20% |
| Cloud Extension | 500+ | 100-200 MB | 5-10% |

This architecture documentation provides comprehensive technical details for understanding, deploying, and extending TelegrafPy in production environments.