# TelegrafPy Agentic Layer — API Reference

The agentic layer exposes a REST API (FastAPI, port **8080**) and a WebSocket
natural-language interface (port **8765**). Both are started by `AgenticExtension`
alongside the five AI agents.

---

## Table of Contents

1. [Base URL](#base-url)
2. [REST Endpoints](#rest-endpoints)
   - [GET /](#get-)
   - [GET /api/status](#get-apistatus)
   - [GET /api/incidents](#get-apiincidents)
   - [GET /api/audit](#get-apiaudit)
   - [POST /api/query](#post-apiquery)
   - [POST /api/gate](#post-apigate)
   - [GET /api/tools](#get-apitools)
   - [GET /api/playbooks](#get-apiplaybooks)
   - [GET /health](#get-health)
   - [GET /api/metrics/summary](#get-apimetricssummary)
   - [GET /api/traces/{trace_id}](#get-apitracestrace_id)
   - [GET /metrics](#get-metrics)
3. [WebSocket NL Interface](#websocket-nl-interface)
4. [Human Gate Flow](#human-gate-flow)
5. [Tool Risk Levels](#tool-risk-levels)
6. [Incident Lifecycle](#incident-lifecycle)
7. [Example Workflows](#example-workflows)
8. [MCP Server](#mcp-server)

---

## Base URL

| Service | Default URL |
|---------|-------------|
| REST API + Dashboard | `http://localhost:8080` |
| Prometheus metrics | `http://localhost:8080/metrics` |
| WebSocket NL | `ws://localhost:8765` |
| MCP (off by default) | `http://localhost:8081/mcp` |

Configure host/port in `config/agentic.toml` or the `[agentic]` section.

---

## REST Endpoints

All answers below `/api/` have the same outer form. The examples show only what is in `data`:

```json
{"success": true, "data": {}, "error": null, "trace_id": "e6fedcf8", "timestamp": 1719000000.0}
```

Errors have an HTTP status of 400 or more, usually with `{"detail": "..."}`.

### GET /

Returns the embedded HTML dashboard (auto-refreshes every 5 seconds).

**Response:** `text/html`

---

### GET /api/status

Current pipeline snapshot and agent memory stats.

**Response** `application/json`:

```json
{
  "pipeline": {
    "state": "running",
    "uptime_seconds": 3721.4,
    "metrics_collected": 7442880,
    "metrics_written": 7440000,
    "metrics_dropped": 0,
    "throughput_per_second": 2001.3,
    "queue_size": 124,
    "error_counts": {
      "total": 2880,
      "input": 2880,
      "processor": 0,
      "aggregator": 0,
      "output": 0
    },
    "plugin_states": {
      "input_cpu": "running",
      "input_memory": "running",
      "output_influxdb": "running"
    },
    "component_counts": {
      "inputs": 3,
      "processors": 1,
      "aggregators": 1,
      "outputs": 2
    }
  },
  "memory": {
    "total": 12,
    "open": 1,
    "resolved": 11,
    "playbooks": 7,
    "tools": 28
  },
  "agents": {
    "model": "claude-sonnet-4-6",
    "max_react_steps": 12
  }
}
```

---

### GET /api/incidents

List the open incidents, or those with the status you ask for, newest first.

**Query parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `limit` | int | 20 | Maximum incidents to return |
| `status` | string | `""` | Only this status, e.g. `resolved`; empty = all that are not over yet |

**Response** `application/json`:

```json
{
  "incidents": [
    {
      "id": "inc_1a2b3c4d",
      "anomaly_type": "throughput_drop",
      "severity": "high",
      "severity_score": 0.82,
      "plugin": "pipeline",
      "metric": "throughput_per_second",
      "description": "Throughput dropped 78% (441/s vs baseline 2003/s)",
      "status": "open",
      "timestamp": 1719000000.0,
      "tags": ["playbook:throughput_drop"]
    }
  ],
  "total": 1
}
```

**Severity values:** `low`, `medium`, `high`, `critical`

**Status values:** `open`, `investigating`, `remediating`, `escalated`, `resolved`, `suppressed` (see [Incident Lifecycle](#incident-lifecycle))

---

### GET /api/audit

Recent tool-call audit log entries.

**Query parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `limit` | int | 50 | Maximum entries to return |

**Response** `application/json`:

```json
{
  "entries": [
    {
      "ts": 1719000123.4,
      "agent": "RemediationAgent",
      "tool": "restart_plugin",
      "args": {"name": "input_cpu"},
      "result": {
        "success": true,
        "data": {"success": true, "plugin": "input_cpu", "action": "restarted"},
        "error": null,
        "duration_ms": 12
      },
      "duration_ms": 12,
      "incident_id": "inc_1a2b3c4d",
      "dry_run": false
    }
  ],
  "count": 1
}
```

---

### POST /api/query

Send a natural-language question to the OrchestratorAgent.  The agent runs a
full ReAct loop (using configured tools) and returns a plain-text answer.

**Request body** `application/json`:

```json
{
  "question": "What is the current pipeline throughput and are there any open incidents?",
  "context": ""
}
```

| Field | Required | Description |
|-------|----------|-------------|
| `question` | yes | Natural-language question |
| `context` | no | Optional extra context injected into the agent's working memory |

**Response** `application/json`:

```json
{
  "question": "What is the current pipeline throughput and are there any open incidents?",
  "answer": "Current throughput is 2,001 metrics/sec (baseline 2,000). There are no open incidents. Queue is at 1.2% capacity.",
  "context_provided": false
}
```

An answer can take minutes. Other requests are answered meanwhile.

**Error response** (HTTP 500), if the agent could not finish:

```json
{
  "detail": "LLM call failed: ..."
}
```

---

### POST /api/gate

Approve or reject a pending human gate request.  Call this when the dashboard
or WebSocket push notifies you that an agent is waiting for approval before
executing a high-risk tool.

**Request body** `application/json`:

```json
{
  "incident_id": "inc_1a2b3c4d",
  "tool": "disable_output",
  "approved": true
}
```

| Field | Required | Description |
|-------|----------|-------------|
| `incident_id` | yes | Incident ID from the gate request event |
| `tool` | yes | Tool name from the gate request event |
| `approved` | yes | `true` to allow, `false` to reject |

**Response** `application/json`:

```json
{
  "incident_id": "inc_1a2b3c4d",
  "tool": "disable_output",
  "verdict": "approved"
}
```

The answer is `404` if no agent is waiting for this decision: wrong incident or tool, already
decided, or the time was up. Nothing is executed then.

The agent waiting on this gate will unblock within milliseconds of this
response being received.  If no response arrives within `gate_timeout_secs`
(default: 300s), the agent discards the action and continues.

---

### GET /api/tools

List all registered tools with their risk levels and categories.

**Query parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `category` | string | `""` | Filter by category: `pipeline`, `metrics`, `device`, `plugins`, `config`, `outputs` |

**Response** `application/json`:

```json
{
  "tools": [
    {"name": "get_pipeline_status",   "risk": "READ", "category": "pipeline"},
    {"name": "get_latest_metrics",    "risk": "READ", "category": "metrics"},
    {"name": "reconfigure_plugin",    "risk": "HIGH", "category": "plugins"},
    {"name": "disable_output",        "risk": "HIGH", "category": "outputs"},
    {"name": "rollback_config",       "risk": "HIGH", "category": "config"}
  ],
  "count": 28
}
```

---

### GET /api/playbooks

List all loaded YAML playbooks.

**Response** `application/json`:

```json
{
  "playbooks": [
    {"name": "high_error_rate", "match": {"anomaly_type": "error_rate", "operator": ">=", "threshold": 0.05}},
    {"name": "plugin_down",     "match": {"anomaly_type": "plugin_down", "operator": ">=", "threshold": 0.5}}
  ],
  "count": 2
}
```

---

### GET /health

For liveness and readiness probes, without an API key. Status 503 if `status` is `unhealthy`, otherwise 200.
`degraded` means that the agent works, but something needs attention, for example a failing plugin.
Not wrapped in `data`:

```json
{
  "status": "healthy",
  "checks": {
    "plugins": {"status": "ok", "failing": 0},
    "episodic_memory": {"status": "ok"},
    "monitoring_agent": {"status": "ok"},
    "orchestrator": {"status": "ok"},
    "observer": {"status": "ok", "last_snapshot_age_secs": 12.3},
    "tool_registry": {"status": "ok", "count": 28}
  },
  "open_incidents": 0,
  "uptime_seconds": 3721.4,
  "version": "1.2.1"
}
```

---

### GET /api/metrics/summary

The most important figures of `/metrics` as JSON.

---

### GET /api/traces/{trace_id}

The recorded steps of one agent run; 404 if the trace is unknown.

---

### GET /metrics

Prometheus-compatible metrics export (text format 0.0.4).

**Response** `text/plain; version=0.0.4; charset=utf-8`:

```
# HELP agentic_uptime_seconds Seconds since AgenticExtension started
# TYPE agentic_uptime_seconds gauge
agentic_uptime_seconds 3721.45

# HELP agentic_incidents_total Total incidents detected by MonitoringAgent
# TYPE agentic_incidents_total counter
agentic_incidents_total{severity="high",anomaly_type="throughput_drop"} 3
agentic_incidents_total{severity="medium",anomaly_type="error_rate"} 1

# HELP agentic_incidents_open Currently open (unresolved) incidents
# TYPE agentic_incidents_open gauge
agentic_incidents_open 1

# HELP agentic_incidents_resolved_total Total incidents resolved
# TYPE agentic_incidents_resolved_total counter
agentic_incidents_resolved_total 3

# HELP agentic_tool_calls_total Total tool invocations by agent
# TYPE agentic_tool_calls_total counter
agentic_tool_calls_total{tool="get_pipeline_status",agent="DiagnosisAgent",success="true"} 12

# HELP agentic_tool_duration_seconds Tool execution latency
# TYPE agentic_tool_duration_seconds histogram
agentic_tool_duration_seconds_bucket{tool="restart_plugin",le="0.1"} 4
agentic_tool_duration_seconds_bucket{tool="restart_plugin",le="+Inf"} 4
agentic_tool_duration_seconds_sum{tool="restart_plugin"} 0.0421
agentic_tool_duration_seconds_count{tool="restart_plugin"} 4

# HELP agentic_react_steps_total Total ReAct loop steps taken per agent
# TYPE agentic_react_steps_total counter
agentic_react_steps_total{agent="DiagnosisAgent"} 24
agentic_react_steps_total{agent="RemediationAgent"} 8

# HELP agentic_gate_requests_total Human gate requests by verdict
# TYPE agentic_gate_requests_total counter
agentic_gate_requests_total{verdict="approved"} 2
agentic_gate_requests_total{verdict="rejected"} 0

# HELP agentic_observer_snapshots_total Total pipeline snapshots taken
# TYPE agentic_observer_snapshots_total counter
agentic_observer_snapshots_total 248
```

Add to your `prometheus.yml` scrape config:

```yaml
scrape_configs:
  - job_name: telegrafpy-agentic
    static_configs:
      - targets: ['telegrafpy-agent:8080']
```

---

## WebSocket NL Interface

Connect to `ws://localhost:8765` for a bidirectional natural-language channel.

With `api_key_required = true`, send the key as an `X-API-Key` header
(`wscat -H "X-API-Key: <key>" -c ws://localhost:8765`).  Web pages may connect
only from origins in `api_allowed_origins`.  On a non-loopback
`nl_interface_host` the server does not start without an API key.

### Client → Server messages

All messages are JSON objects with a `type` field.

#### query

Ask the agent a question.

```json
{
  "type": "query",
  "text": "Why is the error rate elevated?",
  "id": "req_abc123"
}
```

`id` is optional and comes back with the answer. An answer can take minutes; other messages, such as
a `gate_decision`, are handled meanwhile.

#### gate_decision

Respond to a human gate request (same semantics as `POST /api/gate`).

```json
{
  "type": "gate_decision",
  "incident_id": "inc_1a2b3c4d",
  "tool": "disable_output",
  "approved": true
}
```

Only `true` approves. The reply is a `gate_ack` message with `verdict` set to `approved`, `rejected`
or, if no agent is waiting for this decision, `not_waiting`:

```json
{"type": "gate_ack", "tool": "disable_output", "verdict": "approved"}
```

### Server → Client messages

#### welcome

Sent once after the connection is made: `{"type": "welcome", "text": "..."}`.

#### error

The message was not valid JSON or the question was empty: `{"type": "error", "text": "..."}`.

#### response

Response to a `query` message. If the agent could not finish, `success` is `false` and `text` says why.

```json
{
  "type": "response",
  "id": "req_abc123",
  "text": "The error rate is 8.3% — above the 5% threshold. Root cause appears to be output_influxdb timing out. I recommend restarting the output plugin.",
  "success": true
}
```

#### incident

Pushed when a new incident is detected. `playbook` is the matching playbook or `null`.

```json
{
  "type": "incident",
  "data": {
    "incident": {
      "id": "inc_1a2b3c4d",
      "anomaly_type": "throughput_drop",
      "severity": "high",
      "description": "Throughput dropped 78%"
    },
    "playbook": null
  }
}
```

#### incident_resolved

Pushed when the problem is gone.

```json
{
  "type": "incident_resolved",
  "data": {
    "incident_id": "inc_1a2b3c4d",
    "dedup_key": "pipeline:throughput_drop",
    "outcome": "resolved",
    "diagnosis": "...",
    "resolution": "...",
    "post_mortem": "..."
  }
}
```

#### gate_request

Pushed when an agent needs human approval before executing a high-risk tool.

```json
{
  "type": "gate_request",
  "incident_id": "inc_1a2b3c4d",
  "tool": "disable_output",
  "args": {"output_name": "output_influxdb"},
  "risk": "HIGH",
  "agent": "RemediationAgent"
}
```

Respond with a `gate_decision` message within `gate_timeout_secs`, or the agent will
discard the action.

---

## Human Gate Flow

The human gate prevents high-risk tool calls from executing without explicit
approval. The flow:

```
RemediationAgent
      │
      │  wants to call disable_output (risk=HIGH)
      │
      ▼
  Gate check:  risk >= config.human_gate_risk_level?
      │
      YES ──► emit  human.gate.request  event
      │              │
      │              ├─► WebSocket push → connected clients
      │              └─► on-call message (PagerDuty, webhook), if configured
      │
      │       wait up to gate_timeout_secs (default 300s)
      │
      ├── POST /api/gate {approved: true}  ──► tool executes
      ├── POST /api/gate {approved: false} ──► tool skipped
      └── timeout                          ──► tool discarded, agent continues
```

**Configure the gate threshold** in `agentic.toml`:

```toml
[agentic]
human_gate_risk_level = "HIGH"   # gate only HIGH-risk tools (default)
# human_gate_risk_level = "MED"  # also gate medium-risk tools
# human_gate_risk_level = "LOW"  # gate everything except READ
```

---

## Tool Risk Levels

| Level | Value | Requires gate | Examples |
|-------|-------|--------------|---------|
| `READ` | 0 | Never | `get_pipeline_status`, `get_latest_metrics`, `list_plugins` |
| `LOW` | 1 | If gate ≤ LOW | `backup_config`, `resume_plugin`, `create_alert_rule` |
| `MED` | 2 | If gate ≤ MED | `pause_plugin`, `silence_alert` |
| `HIGH` | 3 | Always (default) | `disable_output`, `rollback_config`, `reconfigure_plugin` |

`reconfigure_plugin` with `dry_run=true` only previews the change and is never
gated.  Set `dry_run_always = true` in config and no non-READ tool is executed:
the call is written to the audit log and reported back to the agent instead.

The API listens on `api_host`:`api_port` (default `127.0.0.1:8080`).  When
`api_host` is not a loopback address and no API key is required, `/api/query`
and `/api/gate` answer 403.

---

## Incident Lifecycle

```
MonitoringAgent polls every poll_interval_secs
      │
      ├── snapshot() ──► PipelineSnapshot
      │
      └── detect_anomalies() ──► [Incident, ...]
                │
                ├── severity < threshold? ──► discard
                ├── metric silenced?      ──► discard
                ├── already open?         ──► deduplicate, until the next attempt is due
                │
                └── new incident ──► EpisodicMemory.save()
                                 ──► event_bus.emit(incident.detected)
                                        │
                                        ▼
                              OrchestratorAgent (PriorityQueue)
                                        │
                              ┌─────────┴──────────┐
                              ▼                    ▼
                        DiagnosisAgent      PlaybookStore.match()
                        (ReAct loop)              │
                              │              fast-path hints
                              ▼                    │
                        RemediationAgent ◄─────────┘
                        (dry_run first,
                         then verify)
                              │
                              ▼
                  problem gone for 3 polls ──► resolved
                              │
                              ▼
                        ReportingAgent
                        (post-mortem)
```

**Incident status transitions:**

```
open  →  investigating  →  remediating  →  resolved
                        →  escalated    →  resolved
```

- `remediating`: the agents gave an answer; the problem may still be there.
- `escalated`: the agents could not finish, for example because a model call failed.
- `resolved`: the problem was not seen for three polls. Nothing else closes an incident.
- `suppressed`: an older duplicate, found at a restart.

Error rate, drop rate and throughput cover the last 5 minutes, so such an incident ends
a few minutes after the repair.

**Throughput drops** are measured against the lowest throughput of the last 24 hours, so
batches, quiet minutes and nights are not reported. The first half hour after a start, a
configuration change or a paused plugin is used for learning. If less arrives for 6 hours,
that becomes the new normal; if nothing arrives at all, the incident stays open. Not
noticed: a drop at a busy hour to a level that is usual at night, and sources that send
less often than every 5 minutes.

**Cost control:** while a problem lasts, the agents look at it again after 15 minutes,
then 30, 60 and so on, up to every 4 hours. The same pause applies to a problem that
goes away and comes back. All agents and questions together make at most
`max_llm_calls_per_hour` model calls (default 100, 0 = no limit); beyond it they answer
that the limit is reached. The count starts again when telegrafpy restarts.

---

## Example Workflows

### 1. Query current pipeline health

```bash
curl -s http://localhost:8080/api/status | python3 -m json.tool
```

### 2. Ask the agent in natural language

```bash
curl -s -X POST http://localhost:8080/api/query \
  -H 'Content-Type: application/json' \
  -d '{"question": "What is the pipeline throughput trend over the last 10 minutes?"}' \
  | python3 -m json.tool
```

### 3. Check open incidents

```bash
curl -s 'http://localhost:8080/api/incidents?status=open&limit=10' | python3 -m json.tool
```

### 4. Approve a high-risk remediation via curl

```bash
# Get the incident_id and tool from a gate_request event, then:
curl -s -X POST http://localhost:8080/api/gate \
  -H 'Content-Type: application/json' \
  -d '{"incident_id": "inc_1a2b3c4d", "tool": "disable_output", "approved": true}'
```

### 5. Scrape Prometheus metrics

```bash
curl -s http://localhost:8080/metrics
```

### 6. Run WebSocket chat (requires wscat)

```bash
npm install -g wscat
wscat -c ws://localhost:8765
# then type: {"type":"query","text":"Are there any open incidents?","id":"1"}
```

### 7. Run a scenario test

```bash
# All scenarios (dry-run, no LLM needed):
python -m extensions.agentic.scenarios.runner

# Single scenario with live LLM (paid calls; fails if the agents make no diagnosis):
ANTHROPIC_API_KEY=sk-ant-... \
  python -m extensions.agentic.scenarios.runner --scenario cascading_failure --no-dry-run
```

### 8. Deploy to Kubernetes

```bash
# Apply all manifests via kustomize (safe to repeat: it does not touch your keys):
kubectl apply -k k8s/

# First time only: create the keys. The pod waits until they exist.
kubectl create secret generic telegrafpy-secrets \
  --from-literal=ANTHROPIC_API_KEY=sk-ant-... \
  --from-literal=INFLUXDB_TOKEN=your-token \
  --from-literal=TELEGRAFPY_API_KEY="$(openssl rand -hex 32)" \
  -n telegrafpy

# Watch the deployment:
kubectl rollout status deploy/telegrafpy-agent -n telegrafpy

# Forward the dashboard locally:
kubectl port-forward svc/telegrafpy-agent 8080:8080 -n telegrafpy

# Change one key later, for example the InfluxDB token:
kubectl patch secret telegrafpy-secrets -n telegrafpy \
  -p '{"stringData":{"INFLUXDB_TOKEN":"new-token"}}'
kubectl rollout restart deploy/telegrafpy-agent -n telegrafpy
```

- The agent picks up a changed ConfigMap by itself, usually within about a minute. Changes
  to `[agentic]` or to the Secret need `kubectl rollout restart`; metrics are not collected
  for about 30 seconds meanwhile.
- A config with an error is rejected and the old one keeps running, but the next restart
  would fail. Look for errors in the log first:
  `kubectl logs deploy/telegrafpy-agent -n telegrafpy`.

---

## MCP Server

Lets an external agent (Claude Code, or any MCP client) query a running telegrafpy.

```bash
pip install "mcp>=2,<3"
```

```toml
[agentic]
enabled = true
mcp_enabled = true
```

```bash
claude mcp add --transport http telegrafpy http://127.0.0.1:8081/mcp
```

- Only `READ` tools are listed or callable. Every call is written to the audit log
  with agent `mcp`.
- `get_latest_metrics` returns the newest collected value of each series, filtered by
  name (`cpu*`) and tags. `age_secs` shows how fresh it is: a source that stopped
  reporting keeps its last value. `query_metrics` is different: it returns the history
  of telegrafpy's own pipeline figures, such as throughput.
- No Anthropic key is needed. Without one, telegrafpy runs its monitoring loop and the
  MCP server but none of its own LLM agents, REST API or dashboard.
- With `api_key_required = true`, clients send `Authorization: Bearer <key>` or
  `X-API-Key: <key>`. A `mcp_host` other than loopback is refused without it. The server
  speaks plain HTTP, so put TLS in front of it on an untrusted network.

### Describe devices

Raw metrics do not say what a value means. Describe a device in the main config, at the top
level and not under `[agentic]`, and agents get its location, units and normal ranges:

```toml
[inputs.mqtt]
broker = "localhost"
port = 1883
topic = "sensors/#"

[[devices]]
name = "cold-room"
description = "Vaccine storage. The door sensor is unreliable below 0 °C."
location = "Building A, room 12"
metric = "mqtt"                               # which metric carries the readings
tags = { topic = "sensors/cold-room/data" }   # and which of its series
max_age = 120                                 # seconds until a reading is stale, default 300

[[devices.measurements]]
name = "temperature"
field = "temp"                                # default: the measurement's name
unit = "°C"
min = 2                                       # normal range, both ends optional
max = 8

[[devices.measurements]]
name = "door"
description = "open or closed"
tags = { topic = "sensors/cold-room/door" }   # adds to or replaces the device's tags
field = "value"
```

- `list_devices` returns the descriptions, `read_device` the newest readings of one device.
  Each reading has a status: `ok`, `out_of_range`, `stale`, `not_numeric` or `no_data`.
- `metric` and `tags` are matched after the processors ran. `get_latest_metrics` shows the
  names and tags to use.
- Any input works, not just MQTT.
- Changes apply without a restart. A mistake, such as an unknown setting, rejects the whole
  new config, and `--validate-config` finds it beforehand.
- The range is information for the agent. telegrafpy raises no alarm and enforces nothing,
  and agents cannot write to a device.

### Connect other agents

Any agent that supports MCP over streamable HTTP can connect. Set the key first; drop the
header or key option if `api_key_required` is off.

```bash
export TELEGRAFPY_API_KEY=...   # the key telegrafpy runs with

# Claude Code
claude mcp add --transport http telegrafpy http://127.0.0.1:8081/mcp \
  --header "Authorization: Bearer $TELEGRAFPY_API_KEY"

# Codex: reads the variable each time it starts, so keep it set in your shell
codex mcp add telegrafpy --url http://127.0.0.1:8081/mcp \
  --bearer-token-env-var TELEGRAFPY_API_KEY

# Gemini CLI
gemini mcp add --transport http telegrafpy http://127.0.0.1:8081/mcp \
  --header "Authorization: Bearer $TELEGRAFPY_API_KEY"
```

Claude Code and Gemini CLI store the key itself in their settings file.

Cursor, `~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "telegrafpy": {
      "url": "http://127.0.0.1:8081/mcp",
      "headers": { "Authorization": "Bearer ${env:TELEGRAFPY_API_KEY}" }
    }
  }
}
```

VS Code, `.vscode/mcp.json` (asks for the key once):

```json
{
  "inputs": [
    { "type": "promptString", "id": "telegrafpy-key", "description": "telegrafpy API key", "password": true }
  ],
  "servers": {
    "telegrafpy": {
      "type": "http",
      "url": "http://127.0.0.1:8081/mcp",
      "headers": { "Authorization": "Bearer ${input:telegrafpy-key}" }
    }
  }
}
```

Apps that only start local (stdio) servers, such as Claude Desktop's config file, need the
third-party bridge [mcp-remote](https://github.com/geelen/mcp-remote) and Node.js:

```json
{
  "mcpServers": {
    "telegrafpy": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "http://127.0.0.1:8081/mcp", "--header", "Authorization:${AUTH}"],
      "env": { "AUTH": "Bearer <key>" }
    }
  }
}
```

Your own agent, in Python with any model provider (`pip install "mcp<2"`):

```python
import asyncio, os
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

async def main():
    headers = {"Authorization": f"Bearer {os.environ['TELEGRAFPY_API_KEY']}"}
    async with streamablehttp_client("http://127.0.0.1:8081/mcp", headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools   # name, description, inputSchema (JSON Schema)
            result = await session.call_tool("get_latest_metrics", {"name": "cpu*"})
            print(len(tools), result.content[0].text)

asyncio.run(main())
```

Agents that run in the cloud cannot reach `127.0.0.1`. They need telegrafpy behind an HTTPS
address, with `api_key_required = true`.
