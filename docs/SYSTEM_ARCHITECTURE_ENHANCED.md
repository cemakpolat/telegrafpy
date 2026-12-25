# TelegrafPy — Complete System Architecture

A comprehensive guide to how TelegrafPy collects, processes, and intelligently manages metrics at scale.

**Audience:** Platform engineers, SREs, operators deploying TelegrafPy, contributors extending it.

---

## 1. Three-Layer Architecture

TelegrafPy is built in three independent layers. Each layer can be used alone; they compose elegantly when enabled together.

```mermaid
graph TB
    subgraph "Layer 1: Core Pipeline"
        I["🔌 INPUTS<br/>cpu, mqtt, http_api<br/>cloudwatch, database"]
        P["⚙️ PROCESSORS<br/>regex, template<br/>conversion, enrichment"]
        A["📊 AGGREGATORS<br/>percentile, rate<br/>moving_average, window"]
        O["📤 OUTPUTS<br/>influxdb, timescale<br/>victoriametrics, file"]
        B["📦 BUFFER<br/>MetricBuffer<br/>backpressure & batching"]
        
        I -->|gather()| B
        B -->|batch| P
        P -->|process()| B
        B -->|aggregate()| A
        A -->|aggregate()| B
        B -->|write()| O
    end
    
    subgraph "Layer 2: Extensions (optional)"
        ML["🧠 ML Framework<br/>Anomaly detection<br/>Isolation Forest, ARIMA"]
        ST["🌊 Streaming<br/>Windows & operators<br/>tumble, slide, session"]
    end
    
    subgraph "Layer 3: Agentic Layer (optional)"
        OBS["👁️ Observer<br/>snapshots pipeline<br/>detects anomalies"]
        MON["📋 Monitoring Agent<br/>dedup incidents<br/>severity filtering"]
        ORK["🎯 Orchestrator<br/>priority queue<br/>playbook matching"]
        DIA["🔍 Diagnosis Agent<br/>LLM ReAct loop<br/>root cause"]
        REM["⚡ Remediation Agent<br/>propose fixes<br/>human gate"]
        REP["📝 Reporting Agent<br/>post-mortems<br/>NL queries"]
    end
    
    B -->|read-only snapshot| OBS
    OBS -->|incident.detected| MON
    MON -->|queued incident| ORK
    ORK -->|diagnose| DIA
    DIA -->|remediate| REM
    REM -->|report| REP
    
    ML -.->|feed ML detector| OBS
    ST -.->|windowed stream| P
    
    style I fill:#e3f2fd
    style P fill:#e3f2fd
    style A fill:#e3f2fd
    style O fill:#e3f2fd
    style B fill:#f3e5f5
    style ML fill:#f1f8e9
    style ST fill:#f1f8e9
    style OBS fill:#fff3e0
    style MON fill:#fff3e0
    style ORK fill:#fff3e0
    style DIA fill:#fff3e0
    style REM fill:#fff3e0
    style REP fill:#fff3e0
```

### Design Principles

1. **Graceful degradation** — missing optional deps (sklearn, boto3, anthropic) disable one feature, not the whole system
2. **Loose coupling** — layers don't depend on each other; you can use Layer 1 standalone
3. **Single responsibility** — each component does one thing well
4. **Observable** — every layer emits metrics, logs, and traces
5. **Human-in-the-loop** — agents propose fixes, humans approve them

---

## 2. Layer 1: The Metrics Pipeline

The core pipeline is a classic **ETL** (extract-transform-load) system:

```mermaid
graph LR
    subgraph "Extraction"
        CPU["CPU Metrics"]
        MQTT["MQTT Broker"]
        API["HTTP API"]
        DBS["Databases"]
    end
    
    subgraph "Collection"
        I["Input Plugins<br/><small>gather() → Metric[]</small>"]
    end
    
    subgraph "Buffering"
        BUF["MetricBuffer<br/><small>in-mem queue<br/>backpressure policy<br/>max_size=10k</small>"]
    end
    
    subgraph "Transformation"
        P1["Processor 1<br/><small>regex extract</small>"]
        P2["Processor 2<br/><small>add region tag</small>"]
        P3["Processor N<br/><small>GeoIP enrichment</small>"]
    end
    
    subgraph "Aggregation"
        A["Aggregators<br/><small>aggregate(metrics, window)<br/>per time window</small>"]
    end
    
    subgraph "Loading"
        OUT["Output Plugins<br/><small>write() → sink<br/>batch + retry + circuit-breaker</small>"]
    end
    
    subgraph "Storage"
        IDB["InfluxDB"]
        TSDB["TimescaleDB"]
        S3["S3 / Cloud"]
        TERM["Console / File"]
    end
    
    CPU --> I
    MQTT --> I
    API --> I
    DBS --> I
    
    I -->|~10k metrics/sec| BUF
    
    BUF --> P1
    P1 --> P2
    P2 --> P3
    P3 -->|deduplicated, enriched| BUF
    
    BUF -->|every 60s window| A
    A -->|rollups, statistics| BUF
    
    BUF -->|batch write| OUT
    
    OUT --> IDB
    OUT --> TSDB
    OUT --> S3
    OUT --> TERM
    
    style CPU fill:#bbdefb
    style MQTT fill:#bbdefb
    style API fill:#bbdefb
    style DBS fill:#bbdefb
    style I fill:#90caf9
    style BUF fill:#f3e5f5
    style P1 fill:#c5e1a5
    style P2 fill:#c5e1a5
    style P3 fill:#c5e1a5
    style A fill:#b2dfdb
    style OUT fill:#ffccbc
    style IDB fill:#ffb74d
    style TSDB fill:#ffb74d
    style S3 fill:#ffb74d
    style TERM fill:#ffb74d
```

### Plugin Contract

Every plugin is just a Python class implementing one method:

| Stage | Base class | Method signature | Returns |
|-------|-----------|---|---|
| **Input** | `InputPlugin` | `gather() -> List[Metric]` | Metrics from a data source |
| **Processor** | `Processor` | `process(metrics) -> List[Metric]` | Transformed metrics (1:1 or 1:N) |
| **Aggregator** | `AggregatorPlugin` | `aggregate(metrics, window) -> List[Metric]` | Aggregated metrics over window |
| **Output** | `OutputPlugin` | `write(metrics) -> None` | Raises on failure; circuit-breaker retries |

The **Metric** object:
```python
class Metric:
    name: str                  # "cpu_usage", "latency_ms"
    tags: Dict[str, str]       # {"host": "web-01", "region": "us-east"}
    fields: Dict[str, float]   # {"percent": 72.5, "status": "ok"}
    timestamp: int             # Unix epoch seconds
```

### Plugin Discovery (Automatic)

No registration boilerplate. The framework auto-discovers plugins:

```mermaid
graph TD
    FS["Filesystem<br/><small>plugins/inputs/gpu_input.py</small>"]
    GLOB["Glob *.py files<br/><small>for each category</small>"]
    IMPORT["importlib.import_module<br/><small>load Python file</small>"]
    INSPECT["inspect.getmembers<br/><small>find all classes</small>"]
    FILTER["Filter subclasses<br/><small>of InputPlugin</small>"]
    REGISTER["Register by name<br/><small>GPUInput → 'gpu'</small>"]
    CONFIG["[inputs.gpu]<br/><small>in TOML</small>"]
    
    FS --> GLOB
    GLOB --> IMPORT
    IMPORT --> INSPECT
    INSPECT --> FILTER
    FILTER --> REGISTER
    CONFIG -.->|instantiate| REGISTER
    
    style FS fill:#e1f5fe
    style GLOB fill:#b3e5fc
    style IMPORT fill:#81d4fa
    style INSPECT fill:#4fc3f7
    style FILTER fill:#29b6f6
    style REGISTER fill:#039be5
    style CONFIG fill:#0288d1
```

**Key insight:** You just write a class. No `__init__.py` registration, no factory wiring. The name of your class drives the config key:

```
class GPUInput(InputPlugin)        → [inputs.gpu]
class RegexProcessor(Processor)    → [processors.regex]
class RateAggregator(AggregatorPlugin) → [aggregators.rate]
```

---

## 3. Layer 2: ML & Streaming (Optional)

These extensions integrate cleanly if you want them, or are skipped silently if you don't.

### ML Framework

```mermaid
graph LR
    H["Historical<br/>throughput/errors"]
    D["Data Window<br/>last 100 samples"]
    
    T["Train<br/>fit() on history"]
    M1["Statistical<br/>3-sigma rule"]
    M2["Isolation Forest<br/>sklearn"]
    M3["ARIMA<br/>statsmodels"]
    E["Ensemble Vote<br/>majority rules"]
    
    P["Predict<br/>on current sample"]
    S["Anomaly Score<br/>0.0 - 1.0"]
    
    H --> T
    D --> P
    
    T -->|baseline| M1
    T -->|model| M2
    T -->|model| M3
    
    M1 --> E
    M2 --> E
    M3 --> E
    
    E --> P
    P --> S
    
    S -->|≥ threshold| ALERT["🚨 Incident<br/>anomaly_detected"]
    
    style H fill:#fff9c4
    style D fill:#fff9c4
    style T fill:#f8bbd0
    style M1 fill:#f8bbd0
    style M2 fill:#f8bbd0
    style M3 fill:#f8bbd0
    style E fill:#f48fb1
    style P fill:#ec407a
    style S fill:#d81b60
    style ALERT fill:#c2185b
```

**Optional:** If sklearn/statsmodels are missing, the system still works — just skips ML detectors. Statistical (3-sigma) always works.

### Streaming Operators

Compose windowed stream transformations:

```mermaid
graph LR
    IN["Metric Stream"]
    
    W1["TumblingWindow<br/>60s buckets"]
    W2["SlidingWindow<br/>60s slide every 10s"]
    W3["SessionWindow<br/>30s idle timeout"]
    
    OP1["MapOperator<br/>transform values"]
    OP2["FilterOperator<br/>predicate"]
    OP3["AggregateOperator<br/>sum/mean/max/min"]
    OP4["RateOfChangeOperator<br/>delta/rate-per-sec"]
    
    PIPE["Pipeline<br/>chain operators"]
    
    OUT["Output<br/>to aggregators"]
    
    IN --> W1
    IN --> W2
    IN --> W3
    
    W1 --> OP1
    W1 --> OP2
    W1 --> OP3
    W1 --> OP4
    
    OP1 --> PIPE
    OP2 --> PIPE
    OP3 --> PIPE
    OP4 --> PIPE
    
    PIPE --> OUT
    
    style IN fill:#c8e6c9
    style W1 fill:#a5d6a7
    style W2 fill:#a5d6a7
    style W3 fill:#a5d6a7
    style OP1 fill:#81c784
    style OP2 fill:#81c784
    style OP3 fill:#81c784
    style OP4 fill:#81c784
    style PIPE fill:#66bb6a
    style OUT fill:#4caf50
```

---

## 4. Layer 3: The Agentic Layer (LLM Control Plane)

The agentic layer adds **autonomous monitoring, diagnosis, and remediation**.

### Incident Workflow

```mermaid
graph TD
    OBS["Observer<br/><small>every 30s</small>"]
    SNAP["Snapshot<br/>throughput, errors<br/>queue depth, plugin health"]
    DETECT["Detect Anomalies<br/>rule + ML checks"]
    
    MON["MonitoringAgent<br/><small>cheap LLM</small>"]
    DEDUP["Dedup & Filter<br/>silence check<br/>severity threshold"]
    MEM["→ Episodic Memory<br/>SQLite incidents.db"]
    
    ORK["Orchestrator<br/>priority queue"]
    PLAY["Playbook Lookup<br/>fast-path templates"]
    
    DIA["DiagnosisAgent<br/><small>ReAct + LLM</small>"]
    TOOLS_READ["READ-ONLY Tools<br/>get_pipeline_stats<br/>query_metrics<br/>list_plugins"]
    
    REM["RemediationAgent<br/><small>ReAct + LLM</small>"]
    GATE["Human Gate<br/>risk ≥ HIGH<br/>timeout 5m"]
    TOOLS_ACT["ACTION Tools<br/>restart_plugin<br/>disable_output<br/>reconfigure_plugin"]
    
    REP["ReportingAgent<br/><small>NL interface</small>"]
    POST["Post-mortem<br/>NL queries<br/>dashboard"]
    
    OBS --> SNAP
    SNAP --> DETECT
    DETECT -->|incident| MON
    MON --> DEDUP
    DEDUP --> MEM
    DEDUP -->|queued| ORK
    
    ORK --> PLAY
    PLAY -->|no playbook| DIA
    PLAY -->|playbook match| REM
    
    DIA --> TOOLS_READ
    TOOLS_READ -->|diagnosis| REM
    
    REM --> GATE
    GATE -->|approved| TOOLS_ACT
    TOOLS_ACT -->|effect| REP
    REP --> POST
    
    GATE -->|rejected/timeout| REP
    
    style OBS fill:#ffe0b2
    style SNAP fill:#ffcc80
    style DETECT fill:#ffb74d
    style MON fill:#ffa726
    style DEDUP fill:#ff9800
    style MEM fill:#f57c00
    style ORK fill:#e65100
    style PLAY fill:#ff6e40
    style DIA fill:#ff5722
    style TOOLS_READ fill:#ff7043
    style REM fill:#ff6e40
    style GATE fill:#ff5252
    style TOOLS_ACT fill:#f44336
    style REP fill:#e53935
    style POST fill:#d32f2f
```

### How a Diagnosis Works (ReAct Loop)

When an incident reaches the DiagnosisAgent:

```mermaid
sequenceDiagram
    participant LLM as Claude LLM
    participant Agent as DiagnosisAgent
    participant Tools as Tool Registry
    participant Pipeline as Pipeline (read-only)
    
    Agent->>LLM: "Diagnose: throughput dropped 50%"
    Note over LLM: Reason about the problem
    LLM->>Agent: I'll check pipeline stats
    Agent->>Tools: get_pipeline_stats()
    Tools->>Pipeline: snapshot state
    Pipeline-->>Tools: {throughput: 5000, errors: 0.02}
    Tools-->>Agent: stats
    Agent->>LLM: Here are the stats: ...
    
    Note over LLM: Hypothesis: input plugin slow
    LLM->>Agent: Let me check plugin health
    Agent->>Tools: get_plugin_health(mqtt_input)
    Tools->>Pipeline: get plugin state
    Pipeline-->>Tools: {status: RUNNING, last_error: timeout}
    Tools-->>Agent: mqtt_input is unhealthy
    Agent->>LLM: mqtt_input timed out
    
    Note over LLM: Root cause found!
    LLM->>Agent: Root cause: mqtt broker unreachable
    Note over Agent: Confidence: 0.85
    Agent-->>Agent: Return diagnosis
```

### Tool Risk Levels

Every tool has a risk level that determines whether it needs human approval:

```mermaid
graph LR
    READ["READ<br/>get_pipeline_stats<br/>query_metrics<br/>list_plugins"]
    
    LOW["LOW<br/>silence_alert<br/>pause_plugin"]
    
    MED["MEDIUM<br/>resume_plugin<br/>restart_plugin<br/>reset_circuit_breaker"]
    
    HIGH["HIGH<br/>reconfigure_plugin<br/>disable_output"]
    
    READ -->|no gate| EXEC["Execute<br/>immediately"]
    LOW -->|config:<br/>gate_risk_level| CHECK{Risk<br/>≥ gate?}
    MED -->|default:<br/>HIGH| CHECK
    HIGH --> CHECK
    
    CHECK -->|yes| GATE["Human Gate<br/>POST /api/gate<br/>timeout 5m"]
    CHECK -->|no| EXEC
    
    GATE -->|approved| EXEC
    GATE -->|rejected| REJECT["Discard<br/>Log rejection"]
    GATE -->|timeout| REJECT
    
    style READ fill:#c8e6c9
    style LOW fill:#fff9c4
    style MED fill:#ffe0b2
    style HIGH fill:#ffccbc
    style EXEC fill:#a5d6a7
    style GATE fill:#ffb74d
    style REJECT fill:#ef9a9a
```

---

## 5. Storage & Persistence

Three tiers of memory in the agentic layer:

```mermaid
graph TD
    subgraph "Episodic Memory"
        DB["SQLite<br/>incidents.db<br/><small>persistent</small>"]
        SCHEMA["Incidents table<br/>id, anomaly_type<br/>root_cause, resolution<br/>timestamp"]
        QUERY["find_similar()<br/>recall patterns<br/>faster diagnosis"]
        DB --> SCHEMA
        SCHEMA --> QUERY
    end
    
    subgraph "Working Memory"
        WORK["In-process dict<br/>current investigation<br/><small>tool results</small>"]
        CONTEXT["Tool outputs<br/>hypotheses<br/>intermediate findings"]
        FEED["Feed to LLM<br/>full context<br/>every turn"]
        WORK --> CONTEXT
        CONTEXT --> FEED
    end
    
    subgraph "Playbooks"
        YAML["YAML files<br/>fast-path templates<br/>anomaly type → actions"]
        MATCH["Match incident type<br/>no LLM token cost"]
        YAML --> MATCH
    end
    
    QUERY -->|recall similar<br/>to current incident| FEED
    MATCH -->|playbook found<br/>skip diagnosis| FEED
    
    style DB fill:#e1f5fe
    style SCHEMA fill:#b3e5fc
    style QUERY fill:#81d4fa
    style WORK fill:#fff9c4
    style CONTEXT fill:#ffe082
    style FEED fill:#ffd54f
    style YAML fill:#f1f8e9
    style MATCH fill:#dcedc8
```

---

## 6. API & Communication

The agentic layer exposes a REST API + WebSocket interface:

```mermaid
graph TB
    subgraph "Client"
        WEB["Web Dashboard<br/>/"]
        NL["NL WebSocket<br/>ws://localhost:8765"]
        API_CLI["API CLI<br/>curl /api/..."]
    end
    
    subgraph "Server"
        FASTAPI["FastAPI<br/>port 8080"]
        MIDDLEWARE["Middleware<br/>CORS, rate-limit<br/>security headers<br/>auth (optional)"]
        ROUTER["Routers<br/>status, incidents<br/>tools, gate, traces"]
    end
    
    subgraph "Core"
        AGENT["Agent engines<br/>orchestrator<br/>monitoring<br/>diagnosis<br/>remediation"]
        MEM["Memory<br/>episodic<br/>working<br/>playbooks"]
        EVENT["Event bus<br/>pub/sub"]
        METRICS["Metrics<br/>prometheus"]
    end
    
    WEB -->|GET /| FASTAPI
    NL -->|messages| FASTAPI
    API_CLI -->|GET/POST /api/| FASTAPI
    
    FASTAPI --> MIDDLEWARE
    MIDDLEWARE --> ROUTER
    
    ROUTER -->|query/control| AGENT
    AGENT -->|read/write| MEM
    AGENT -->|publish| EVENT
    AGENT -->|record| METRICS
    
    EVENT -->|subscribe| ROUTER
    
    style WEB fill:#e3f2fd
    style NL fill:#e3f2fd
    style API_CLI fill:#e3f2fd
    style FASTAPI fill:#bbdefb
    style MIDDLEWARE fill:#90caf9
    style ROUTER fill:#64b5f6
    style AGENT fill:#42a5f5
    style MEM fill:#2196f3
    style EVENT fill:#1e88e5
    style METRICS fill:#1565c0
```

### REST Endpoints

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `GET /health` | GET | Agentic layer status (healthy/degraded/unhealthy) |
| `GET /api/status` | GET | Incidents, metrics, tools count |
| `GET /api/incidents` | GET | List all incidents (paginated) |
| `GET /api/traces/{trace_id}` | GET | Retrieve a span trace |
| `POST /api/gate` | POST | Approve/reject a pending human gate request |
| `GET /api/tools` | GET | List available tools + risk levels |
| `GET /metrics` | GET | Prometheus text format metrics |
| `GET /` | GET | Embedded HTML dashboard |
| `ws://localhost:8765` | WebSocket | NL interface (send queries, receive live events) |

---

## 7. Deployment Topologies

### Single-Agent (Recommended for most)

```mermaid
graph LR
    DS["Data Sources<br/>cpu, mqtt, api<br/>cloudwatch, db"]
    TMP["TelegrafPy<br/>agent<br/>all inputs"]
    SINK["Sinks<br/>influxdb<br/>s3<br/>datadog"]
    
    DS -->|10k-50k msgs/sec| TMP
    TMP -->|batch write| SINK
    
    style DS fill:#e3f2fd
    style TMP fill:#fff9c4
    style SINK fill:#c8e6c9
```

### Multi-Agent (Scale-out)

```mermaid
graph TB
    subgraph "Per-Host Collection (Lightweight)"
        HOST1["Host 1"]
        HOST2["Host 2"]
        HOSTN["Host N"]
        
        T1["TelegrafPy<br/>per-host"]
        T2["TelegrafPy<br/>per-host"]
        TN["TelegrafPy<br/>per-host"]
        
        HOST1 --> T1
        HOST2 --> T2
        HOSTN --> TN
    end
    
    subgraph "Message Bus"
        KAFKA["Kafka Cluster<br/>topic: metrics"]
    end
    
    subgraph "Central Aggregation + Intelligence"
        HUB["TelegrafPy Hub<br/>+ Agentic Layer<br/>diagnose, remediate"]
    end
    
    subgraph "Long-term Storage"
        STORE["InfluxDB<br/>S3<br/>Datadog"]
    end
    
    T1 -->|produce| KAFKA
    T2 -->|produce| KAFKA
    TN -->|produce| KAFKA
    
    KAFKA -->|consume| HUB
    HUB -->|insights| STORE
    
    style HOST1 fill:#e3f2fd
    style HOST2 fill:#e3f2fd
    style HOSTN fill:#e3f2fd
    style T1 fill:#bbdefb
    style T2 fill:#bbdefb
    style TN fill:#bbdefb
    style KAFKA fill:#fff9c4
    style HUB fill:#ffe0b2
    style STORE fill:#c8e6c9
```

---

## 8. Data Flow (One Complete Journey)

A single metric from source to output:

```mermaid
sequenceDiagram
    participant Src as CPU Sensor
    participant Input as InputPlugin<br/>gather()
    participant Buf as MetricBuffer
    participant Proc as Processor<br/>process()
    participant Agg as Aggregator<br/>aggregate()
    participant Out as OutputPlugin<br/>write()
    participant Sink as InfluxDB
    
    Src->>Input: ~10 samples/sec
    Input->>Buf: Metric{name, tags, fields, ts}
    
    Note over Buf: Accumulate 100<br/>or timeout 10s
    
    Buf->>Proc: [Metric]
    Proc->>Buf: process() → [Metric]
    
    Buf->>Agg: aggregate(metrics, window)
    Agg->>Buf: [Metric] (rollups)
    
    Note over Buf: Batch ready<br/>(size or timer)
    
    Buf->>Out: write([Metric])
    Out->>Out: Convert to<br/>line protocol
    Out->>Sink: HTTP POST
    Sink-->>Out: 204 No Content
    Out->>Out: Emit metric:<br/>write_latency_ms
    
    Note over Out: CircuitBreaker<br/>retries 3×<br/>on failure
```

---

## 9. SOLID Architecture at Core

The refactored PluginManager follows SOLID principles by delegating to focused components:

```mermaid
graph TB
    PM["PluginManager<br/><small>facade/coordinator</small>"]
    
    REG["PluginRegistry<br/>(Single Responsibility)<br/>store/lookup<br/>plugin instances"]
    
    LC["PluginLifecycle<br/>(Single Responsibility)<br/>state machine<br/>UNINIT→INIT→<br/>RUNNING→STOP/ERR"]
    
    HM["PluginHealthMonitor<br/>(Single Responsibility)<br/>periodic checks<br/>10-entry history<br/>healthy/degraded/unhealthy"]
    
    DI["DIContainer<br/>(Single Responsibility)<br/>dependency injection<br/>factories + singletons<br/>circular-dep detect"]
    
    PM -->|register/get| REG
    PM -->|init/start/stop| LC
    PM -->|monitor| HM
    PM -->|resolve deps| DI
    
    REG -.->|notify| HM
    DI -.->|inject| REG
    
    style PM fill:#ffebee
    style REG fill:#f8bbd0
    style LC fill:#f48fb1
    style HM fill:#ec407a
    style DI fill:#d81b60
```

**Each component is testable in isolation**, and changes to one don't ripple through the others.

---

## 10. Observability & Monitoring

TelegrafPy monitors itself:

```mermaid
graph LR
    subgraph "Metrics"
        PROM["Prometheus<br/>/metrics"]
        COUNTERS["Counters<br/>incidents_total<br/>tool_calls_total"]
        GAUGES["Gauges<br/>incidents_open<br/>uptime_seconds"]
        HISTS["Histograms<br/>tool_duration"]
    end
    
    subgraph "Logs"
        JSONLOG["Structured JSON<br/>correlation_id<br/>trace_id<br/>agent name"]
        ROLL["Log Rotation<br/>10 MB → rotate<br/>keep 5 old files"]
    end
    
    subgraph "Traces"
        TRACE["Per-Agent Spans<br/>diagnosis run<br/>remediation run"]
        QUERY_TRACE["GET /api/traces/{id}"]
    end
    
    subgraph "Health"
        HC["Health Check<br/>GET /health"]
        COMP["Components<br/>memory usage<br/>agent freshness<br/>observer latency"]
    end
    
    PROM --> COUNTERS
    PROM --> GAUGES
    PROM --> HISTS
    
    JSONLOG --> ROLL
    
    TRACE --> QUERY_TRACE
    
    HC --> COMP
    
    style PROM fill:#e0f2f1
    style COUNTERS fill:#b2dfdb
    style GAUGES fill:#80cbc4
    style HISTS fill:#4db6ac
    style JSONLOG fill:#fff9c4
    style ROLL fill:#ffe082
    style TRACE fill:#f1f8e9
    style QUERY_TRACE fill:#dcedc8
    style HC fill:#e1f5fe
    style COMP fill:#b3e5fc
```

---

## Quick Reference

| Component | Purpose | Technology |
|-----------|---------|------------|
| **PluginManager** | Coordinate plugins | SOLID + factory pattern |
| **MetricBuffer** | Decouple I/O | Thread-safe queue |
| **InputPlugin** | Collect metrics | Async gather |
| **Processor** | Transform 1:1 | Pure functions |
| **Aggregator** | Roll up over windows | Stateful (reservoir sampling, EWMA) |
| **OutputPlugin** | Ship to sinks | Circuit breaker + retry |
| **ML Framework** | Anomaly detection | sklearn / statsmodels (optional) |
| **Streaming** | Windowed ops | Pure Python (no Spark) |
| **Observer** | Snapshot pipeline | Read-only adapter |
| **MonitoringAgent** | Detect & dedup | Rule engine + LLM |
| **DiagnosisAgent** | Root cause | ReAct + tool use |
| **RemediationAgent** | Fix issues | ReAct + human gate |
| **ReportingAgent** | NL queries | LLM + post-mortems |
| **Episodic Memory** | Incident history | SQLite |
| **Playbooks** | Fast paths | YAML templates |
| **REST API** | External access | FastAPI + Pydantic |

---

## Next Steps

- **Deploying?** See [docs/GETTING_STARTED.md](GETTING_STARTED.md) and [test-harness/README.md](../test-harness/README.md)
- **Extending?** See [docs/PLUGIN_DEVELOPMENT.md](PLUGIN_DEVELOPMENT.md)
- **Scaling?** See [SCALABILITY_VS_TELEGRAF.md](reports/SCALABILITY_VS_TELEGRAF.md)
- **Production checklist?** See [TIER1_PRODUCTION_READINESS.md](reports/TIER1_PRODUCTION_READINESS.md) and [TIER2_PRODUCTION_READINESS.md](reports/TIER2_PRODUCTION_READINESS.md)
