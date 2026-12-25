# TelegrafPy Test Harness

Self-contained Docker Compose stacks that exercise TelegrafPy end-to-end with
**simulated input data and protocols** — no real sensors, brokers, or cloud
accounts required. Each scenario spins up data simulators, runs the real
TelegrafPy pipeline, and lets you watch metrics flow (and faults get detected).

## Prerequisites

- Docker + Docker Compose v2 (`docker compose`, not the legacy `docker-compose`)
- Run commands from the repo root. All output lands in `test-harness/out/`.

## Scenarios

| File | What it tests | Simulated protocol |
|------|---------------|--------------------|
| `docker-compose.mqtt.yml`    | MQTT/IoT telemetry ingestion | MQTT (pub/sub) |
| `docker-compose.http.yml`    | HTTP API scraping            | HTTP/JSON polling |
| `docker-compose.agentic.yml` | Autonomous monitoring/diagnosis | mock pipeline + injectable faults |
| `docker-compose.full.yml`    | Both protocols at once       | MQTT + HTTP together |

---

### A. MQTT / IoT telemetry

A simulator publishes JSON sensor readings (temperature, humidity, pressure,
battery) for 5 devices to `sensors/telemetry/<device>`. TelegrafPy subscribes
with a wildcard and writes to console + a JSONL file. After 60s the simulator
injects a temperature **spike** on `device-01`.

```bash
docker compose -f test-harness/docker-compose.mqtt.yml up --build
# in another terminal:
docker compose -f test-harness/docker-compose.mqtt.yml logs -f telegrafpy
tail -f test-harness/out/mqtt_metrics.jsonl
```

Tune via env in the compose file: `MQTT_DEVICES`, `PUBLISH_INTERVAL`,
`ANOMALY_AFTER`, `ANOMALY_KIND` (`spike` | `dropout` | `drift`).

---

### B. HTTP API scraping

A stdlib HTTP server serves a JSON array of per-service metrics (latency, RPS,
error rate, CPU) at `:8090/metrics`. TelegrafPy's `http_api` input polls it every
5s. Trigger a fault on demand:

```bash
docker compose -f test-harness/docker-compose.http.yml up --build
curl -X POST http://localhost:8090/anomaly/on    # payment-service latency+error spike
curl -X POST http://localhost:8090/anomaly/off
tail -f test-harness/out/http_metrics.jsonl
```

---

### C. Agentic layer

Runs the self-contained agentic demo against a **mock pipeline** that injects
throughput drops, error spikes, queue pressure, and plugin failures on a timer.
Prometheus scrapes the agent's `/metrics`.

```bash
docker compose -f test-harness/docker-compose.agentic.yml up --build
```

- Dashboard:  http://localhost:8080
- Prometheus: http://localhost:9091  (try query `agentic_incidents_total`)
- NL WebSocket: `ws://localhost:8765`

Runs with `--dry-run` by default (agents detect + reason, **no LLM call, no API
key needed**). For real diagnosis/remediation:

```bash
export ANTHROPIC_API_KEY=sk-ant-...
# edit docker-compose.agentic.yml: remove "--dry-run" from the command
docker compose -f test-harness/docker-compose.agentic.yml up --build
```

---

### D. Full stack (both protocols)

MQTT and HTTP inputs feed one pipeline simultaneously → console + a combined
JSONL file. Confirms fan-in from multiple protocols and multi-output fan-out.

```bash
docker compose -f test-harness/docker-compose.full.yml up --build
tail -f test-harness/out/all_metrics.jsonl
```

---

## Verifying it works

- **Logs**: `docker compose -f <file> logs -f telegrafpy` — you should see
  `Initialized input plugin: mqtt` / `http_api` and periodic metric activity.
- **Output files**: `test-harness/out/*.jsonl` accumulate metrics; during an
  anomaly window you'll see the affected fields jump (e.g. `temperature` ~50+,
  `payment-service` `error_rate` ~0.2+).
- **Agentic**: incidents appear on the dashboard and as `agentic_incidents_total`
  in Prometheus.

## Teardown

```bash
docker compose -f test-harness/docker-compose.<scenario>.yml down -v
```

## Notes & extending

- **Metric → fields mapping**: an MQTT JSON object becomes a metric's `fields`;
  the HTTP endpoint returns a JSON *array*, so each element becomes one metric.
  Match your simulator payloads to that shape.
- **Database sink**: the bundled `influxdb` output targets InfluxDB **1.x**
  (`host`/`port`/`database`) and requires the `influxdb` Python client. To send to
  InfluxDB 2.x or TimescaleDB, add the relevant output section and ensure its
  driver is in `requirements.txt` (e.g. `psycopg2-binary` for TimescaleDB), then
  add the DB service to the compose file.
- **Other protocols**: the same pattern works for the `prometheus`, `coap`,
  `snmp`, and `websocket` inputs — add a simulator service and a matching
  `[inputs.<name>]` section.

## Long-running test

Runs the agent for days with InfluxDB, Grafana and a numbered StatsD stream, to find lost metrics, memory leaks and errors:

```bash
docker compose -f test-harness/docker-compose.soak.yml up -d
python test-harness/soak_check.py 24h      # OK or PROBLEMS FOUND, with the details
docker compose -f test-harness/docker-compose.soak.yml down -v   # removes everything, also the data
```

The dashboard is at http://127.0.0.1:13300. InfluxDB keeps 7 days. `TELEGRAFPY_IMAGE` selects another version of the agent.

To see what an outage does, stop InfluxDB for a while: `docker stop telegrafpy-soak-influxdb-1`, later `docker start telegrafpy-soak-influxdb-1`.
