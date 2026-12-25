# TelegrafPy — System Architecture

How the whole system fits together: the metrics pipeline, the plugin model, the
optional extensions (ML, streaming), and the agentic layer that monitors,
diagnoses, and remediates the pipeline autonomously.

> Scope: this is the "how it works" map. For the REST/WebSocket API contract see
> [AGENTIC_API.md](AGENTIC_API.md); for plugin authoring see
> [PLUGIN_DEVELOPMENT.md](PLUGIN_DEVELOPMENT.md).

---

## 1. The big picture

```
                          ┌──────────────────────────────────────────────┐
                          │                 TelegrafPy                     │
                          │                                                │
   data sources           │   INPUTS ─► PROCESSORS ─► AGGREGATORS ─► OUTPUTS│        sinks
  (cpu, mqtt, gpu,        │     ▲           │              │           │   │   (influx, s3,
   cloudwatch, db…) ──────┼─────┘           ▼              ▼           └───┼──► datadog,
                          │              (buffer / MetricBuffer)            │    timescale…)
                          │                                                │
                          │   ┌────────────────────────────────────────┐  │
                          │   │  CORE: PluginManager + SOLID components  │  │
                          │   │  registry · lifecycle · health · DI      │  │
                          │   └────────────────────────────────────────┘  │
                          └───────────────────┬────────────────────────────┘
                                              │ observes (read-only adapter)
                                              ▼
                          ┌──────────────────────────────────────────────┐
                          │            AGENTIC LAYER (optional)            │
                          │  Observer → MonitoringAgent → Orchestrator     │
                          │    → Diagnosis → Remediation → Reporting       │
                          │  Tools · Memory · Event bus · REST/WS · ML     │
                          └──────────────────────────────────────────────┘
```

The system has three layers, each independent:

1. **Core pipeline** — collects, transforms, and ships metrics. Works standalone.
2. **Optional extensions** — ML anomaly detection, stream windowing. Loaded only
   if enabled and their dependencies are present.
3. **Agentic layer** — an LLM-driven control plane that watches the pipeline and
   acts on problems. Entirely optional; the pipeline never depends on it.

A guiding rule throughout: **graceful degradation**. A missing optional
dependency (sklearn, psutil, anthropic, …) disables one feature, never the
whole system.

---

## 2. The metrics pipeline

A metric flows through four plugin stages:

| Stage | Base class | Contract | Example plugins |
|-------|-----------|----------|-----------------|
| **Input** | `InputPlugin` | `gather() -> List[Metric]` | cpu, gpu, cloudwatch, database, apm |
| **Processor** | `Processor` | `process(metrics) -> List[Metric]` | regex, template, conversion, enrichment |
| **Aggregator** | `AggregatorPlugin` | `aggregate(metrics, window) -> List[Metric]` | percentile, moving_average, rate, windowing |
| **Output** | `OutputPlugin` | `write(metrics) -> int` | influxdb, timescaledb, victoriametrics, observability |

The `Metric` object (`base.py`) is the common currency: `name`, `tags` (dict),
`fields` (dict), and `timestamp`.

- **Inputs** produce metrics from a data source.
- **Processors** transform one metric at a time (rename fields, convert units,
  enrich with GeoIP/DNS, extract via regex).
- **Aggregators** roll up many metrics over a **time window** (p95 latency,
  60-second moving average, per-minute rate).
- **Outputs** serialize and ship batches to a sink, with batching + retry.

Between stages sits a **buffer** (`core/buffer.py` / `MetricBuffer` in the v2
async path) that decouples fast inputs from slow outputs and applies
backpressure.

---

## 3. Core: plugin management (SOLID)

`core/plugin_manager.py` is the coordinator. After the Phase 1 refactor it
delegates to four single-responsibility components instead of doing everything
itself:

```
PluginManager
 ├─ PluginRegistry      (core/plugin_registry.py)        — stores/looks up plugin instances
 ├─ PluginLifecycle     (core/plugin_lifecycle.py)       — state machine: UNINIT→INIT→RUNNING→STOPPED/ERROR
 ├─ PluginHealthMonitor (core/plugin_health_monitor.py)  — periodic health checks + 10-entry history
 └─ DIContainer         (core/di_container.py)            — dependency injection (factories + singletons)
```

> Note on naming: the new `PluginRegistry` (instance store) is imported into
> `plugin_manager.py` as `InstanceRegistry` so it doesn't collide with the
> legacy class-discovery `PluginRegistry` that already lived there. Both coexist;
> the legacy one handles *discovery*, the new one handles *instances*.

### How a plugin gets loaded — discovery

Plugins are **auto-discovered from the filesystem**, not hard-wired:

```
core/plugin_manager.py :: PluginRegistry._discover_plugin_type()
  for each *.py in plugins/<type>s/:
     importlib.import_module("plugins.<type>s.<file>")
     for each class in module:
        if issubclass(base) and has the stage method:   # e.g. subclass InputPlugin and has gather()
           register it under name = ClassName.lower() - "plugin" - "<type>"
```

So dropping `plugins/inputs/gpu_input.py` with a `class GPUInput(InputPlugin)`
makes a `gpu` input available — no registration code required. The config then
references it by that derived name (`[[inputs.gpu]]`).

### Resilient package imports

`plugins/<type>s/__init__.py` imports each plugin in a guarded loop:

```python
for module_name, class_name in _EXPORTS:
    try:
        m = importlib.import_module(f".{module_name}", __name__)
        globals()[class_name] = getattr(m, class_name)
        __all__.append(class_name)
    except Exception as e:
        logger.debug("Skipping %s.%s: %s", module_name, class_name, e)
```

This matters because importing any submodule triggers the package `__init__.py`
first. Before this fix, one plugin with a missing dependency (e.g. `mqtt_output`
needs `paho`) would raise and **block discovery of every other plugin in that
category**. Now a missing optional dependency only removes that one plugin.

---

## 4. Optional extensions

Both live under `extensions/` and are import-safe even when their heavy deps are
absent (they export an `*_AVAILABLE` flag).

### 4.1 ML framework (`extensions/ml/`)

| File | What it provides |
|------|------------------|
| `models.py` | `StatisticalDetector` (3-sigma, no deps), `IsolationForestDetector` (sklearn), `EnsembleDetector` (voting) |
| `forecasting.py` | `ExponentialSmoothingForecaster` (no deps), `ARIMAForecaster` (statsmodels, optional) |
| `config.py` | `MLConfig` — model choice, thresholds, window size |

All detectors share one protocol: `fit(history)` then `predict(value) ->
(is_anomaly, score)`. The `SystemObserver` in the agentic layer optionally
instantiates a detector and feeds it throughput/error-rate samples, raising
ML-sourced incidents alongside the rule-based ones. If sklearn is missing,
`ML_AVAILABLE` is `False` and the zero-dependency detectors still work.

### 4.2 Streaming (`extensions/streaming/`)

Pure-Python windowed stream processing — no Kafka/Flink/Spark.

| File | What it provides |
|------|------------------|
| `window.py` | `TumblingWindow`, `SlidingWindow`, `SessionWindow` |
| `operators.py` | `Map`, `Filter`, `Aggregate`, `RateOfChange`, `Pipeline` operators |
| `stream.py` | `MetricStream` — feeds values through a window + an operator chain |
| `config.py` | `StreamingConfig` |

Compose a window with operators and push values in:

```python
stream = MetricStream(window=TumblingWindow(60.0),
                      operators=[FilterOperator(lambda x: x > 0),
                                 AggregateOperator("mean")])
result = stream.add_metric(ts, value)   # None until the window closes, then the mean
```

---

## 5. The agentic layer

This is the autonomous control plane (`extensions/agentic/`). It observes the
pipeline and runs an LLM-driven loop to detect → diagnose → remediate → report
incidents. It is optional and isolated: if the `anthropic` package or API key is
missing, `AGENTIC_AVAILABLE` is `False` and it simply doesn't start.

### 5.1 Components

```
extensions/agentic/
 ├─ observation/
 │   ├─ observer.py      SystemObserver — snapshots pipeline state, rule + ML anomaly detection
 │   └─ models.py        Severity, AnomalyType, Incident, PipelineSnapshot, AgentEvent
 ├─ agents/
 │   ├─ base_agent.py    ReAct loop (LLM ↔ tools), human-gate, tracing
 │   ├─ monitoring_agent.py    poll loop → raises incidents (no LLM, cheap path)
 │   ├─ diagnosis_agent.py     READ-only tools → root-cause hypothesis
 │   ├─ remediation_agent.py   dry-run-first actions, verify effect
 │   ├─ reporting_agent.py     answers NL queries, writes post-mortems
 │   └─ orchestrator_agent.py  priority queue: incident → diagnose → remediate → report
 ├─ tools/               registry + ~25 tools (pipeline, metric, plugin, config, output)
 ├─ memory/              episodic (SQLite), working (in-proc), playbooks (YAML)
 ├─ communication/       event_bus, audit_log, metrics (Prometheus), api (FastAPI), nl_interface (WS)
 ├─ security/            secret sanitizer, rate limiter
 ├─ observability/       structured JSON logging, tracing, health checks
 └─ main.py              AgenticExtension — assembles everything, start()/stop()
```

### 5.2 How an incident flows end-to-end

```
1. SystemObserver.snapshot()          — read pipeline stats via a read-only adapter
2. detect_anomalies(snap)             — rule detectors (throughput drop, error rate,
                                         queue pressure, drops, plugin health) + optional ML
3. MonitoringAgent (poll loop)        — dedup, threshold filter, silence check;
                                         retry with growing pauses; close when the problem is gone;
                                         persist to episodic memory; emit "incident.detected"
4. OrchestratorAgent (priority queue) — CRITICAL first; pull matching playbook if any
5. DiagnosisAgent.run(goal)           — ReAct loop with READ-only tools → root cause + confidence
6. RemediationAgent.run(goal)         — propose action; dry-run; HIGH-risk → human gate;
                                         execute; verify the effect
7. ReportingAgent                     — post-mortem once the problem is gone; answer NL queries
```

Every step is recorded: tool calls go to the **audit log** (secrets scrubbed),
counters/histograms to the **Prometheus `/metrics`** endpoint, and spans to the
**tracer** (queryable at `/api/traces/{id}`).

### 5.3 The ReAct loop (`base_agent.py`)

Each agent run is a bounded reason-act loop against the Anthropic tool-use API:

```
start span ─► loop up to max_react_steps:
   call LLM with system prompt + working memory + tool schemas
   ├─ stop_reason == "end_turn"  → done, return conclusion
   └─ stop_reason == "tool_use"  → for each requested tool:
         risk ≥ human_gate_risk_level?  → emit gate request, WAIT for approval
         execute tool → record (audit + metrics) → feed result back
finish span
```

### 5.4 Tool risk + the human gate

Tools are tagged `READ < LOW < MED < HIGH`. Anything at or above
`human_gate_risk_level` (default `HIGH`) pauses the loop and emits a
`human.gate.request` event. A human approves/rejects via `POST /api/gate` or the
WebSocket; on timeout the action is discarded. `dry_run_always` forces every
non-READ tool into simulation mode.

### 5.5 Memory

| Store | Backing | Purpose |
|-------|---------|---------|
| Episodic | SQLite | every incident + diagnosis + resolution; `find_similar()` for recall |
| Working | in-process | one investigation's context (tool results, hypotheses) fed to the LLM |
| Playbooks | YAML files | fast-path hints matched by anomaly type before spending LLM tokens |

### 5.6 Communication & interfaces

- **Event bus** — thread-safe pub/sub; how agents wake each other and how the UI
  receives gate requests / incident notifications.
- **REST API** (FastAPI, port 8080) — status, incidents, audit, query, gate,
  tools, playbooks, `/metrics`, `/health`, `/api/traces/{id}`. Wrapped with CORS,
  rate limiting, security headers, optional `X-API-Key` auth, and a
  request/response envelope with trace IDs.
- **NL WebSocket** (port 8765) — conversational queries and live event push.
- **Dashboard** — embedded HTML at `GET /`, auto-refreshing.

---

## 6. How the layers connect (and stay decoupled)

The agentic layer never imports pipeline internals directly. It talks through a
**read-only adapter** (`observation/v2_adapter.py`) that duck-types whatever the
running pipeline exposes (`MetricBuffer` + `AsyncOutputManager`). The observer only ever *reads*; the only way the agents
*change* anything is through the **tool registry**, where every action is
risk-tagged, gated, and audited.

This means:
- The pipeline runs fine with the agentic layer absent.
- The agentic layer can run against a **mock pipeline**
  (`simulation/mock_pipeline.py`) with injectable anomalies — no real
  infrastructure needed for demos or tests (`extensions/agentic/demo.py`,
  `scenarios/runner.py`).

---

## 7. Startup & configuration

`agent.py` builds the pipeline, then conditionally initializes extensions:

```
load config (TOML)
 ├─ build core pipeline (discover + instantiate plugins per config)
 ├─ if extensions.ml.enabled and ML_AVAILABLE        → attach ML detector
 ├─ if extensions.streaming.enabled                  → attach stream processors
 └─ if agentic.enabled and AGENTIC_AVAILABLE and key → AgenticExtension.start()
```

Config lives in TOML: pipeline plugins under `[[inputs.*]]` / `[[outputs.*]]` /
etc., and the agentic layer under `[agentic]` (model, `human_gate_risk_level`,
`poll_interval_secs`, memory paths, API/security settings — see
`config/agentic.toml`).

---

## 8. Observability of the system itself

| Signal | Where |
|--------|-------|
| Metrics | Prometheus text at `GET /metrics` (incidents, tool calls, react steps, gate verdicts, latencies) |
| Health | `GET /health` → healthy / degraded / unhealthy with per-component checks |
| Traces | per-agent-run spans, `GET /api/traces/{trace_id}` |
| Audit | append-only JSONL of every tool call, secrets redacted |
| Logs | structured JSON (correlation IDs) via `observability/structured_log.py` |

---

## 9. Testing

| Suite | Covers |
|-------|--------|
| `tests/agentic/` | metrics, event bus, episodic memory, working memory, tool registry, observer, playbooks (69 tests) |
| `tests/unit/test_aggregators.py` | percentile / moving-average / rate / windowing |
| `tests/test_processors.py` | regex / template / conversion / enrichment |
| `tests/integration/` | SOLID plugin pipeline end-to-end |

All agentic + new-plugin suites are green (108 tests). Input/output plugins that
require system drivers (psutil, paho, psycopg2, boto3) load when those deps are
installed and are skipped gracefully otherwise.
```
