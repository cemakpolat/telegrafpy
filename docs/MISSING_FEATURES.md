# TelegrafPy compared with Telegraf

What TelegrafPy has today and what is still missing. Last checked against the code in December 2026.

## What is there

| Area | Available |
|------|-----------|
| Inputs | CPU, RAM, disk, network, processes, GPU, logs, Docker, Kubernetes, PostgreSQL and MySQL queries, Redis, Kafka, MQTT, AMQP, CoAP, WebSocket, SNMP, syslog, HTTP APIs, Prometheus, CloudWatch, APM, X.509 certificates |
| Outputs | Console, file, InfluxDB, Prometheus, Elasticsearch, TimescaleDB, VictoriaMetrics, Graphite, Redis, Kafka, MQTT, HTTP, S3, Azure Blob Storage, Google Cloud Storage, Slack, Datadog, Splunk, New Relic |
| Processors | Tags, regex, template, conversion, enrichment, Python code, external programs |
| Aggregators | Basic statistics, counter, histogram, moving average, percentile, rate, windowing |
| Extensions | Anomaly detection, stream windows, read-only web API, CloudWatch, AI agents |
| Operation | Configuration changes while running, automatic restart of failing plugins, undelivered metrics sent again later |
| Secrets | Environment variables, encrypted file, HashiCorp Vault, AWS Secrets Manager |
| Filters | By metric name, tag, field and name prefix, for every plugin |

S3, Azure Blob Storage and Google Cloud Storage were tested against local stand-ins. The cloud plugins and AI agents have not been tested against the real services.

## What is missing

### Plugins

Telegraf has more than 300 plugins. Common ones without a counterpart here:

- **Inputs:** Nginx, ping, DNS queries, Jenkins, connection tracking, kernel and interrupt statistics.
- **Outputs:** Google Cloud Monitoring, Azure Monitor, Amazon Kinesis, CrateDB, QuestDB.
- **Processors:** renaming, default values, value mapping, date formatting, pivot, clone.

PostgreSQL and MySQL are read with your own SQL queries; there are no ready-made server statistics.

### Functions

| Function | Today |
|----------|-------|
| Metrics kept after a crash | With `undelivered_path`, undelivered metrics survive a crash except for the last seconds. Metrics not yet handed to an output are lost |
| Remote control | The web API is read-only. Change the configuration file instead |
| Encryption settings | AMQP, Kafka, MQTT, Redis, TimescaleDB and VictoriaMetrics have the common `tls` settings. Other plugins have their own or none |
| OAuth2 logins | Not available |
| Running as a service | No systemd or Windows service files are included. Docker, Compose and Kubernetes files are |
| Installation | Needs Python and its packages; Telegraf is a single program |

## References

- [Telegraf plugin directory](https://docs.influxdata.com/telegraf/v1/plugins/)
- [Telegraf configuration](https://docs.influxdata.com/telegraf/v1/configuration/)
