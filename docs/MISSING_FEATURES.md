# TelegrafPy compared with Telegraf

What TelegrafPy has today and what is still missing. Last checked against the code in December 2026.

## What is there

| Area | Available |
|------|-----------|
| Inputs | CPU, RAM, disk, network, processes, GPU, kernel, interrupts, connection tracking, logs, Docker, Kubernetes, PostgreSQL and MySQL statistics and queries, Nginx, Jenkins, ping, DNS, Redis, Kafka, MQTT, AMQP, CoAP, WebSocket, SNMP, syslog, HTTP APIs, Prometheus, CloudWatch, APM, X.509 certificates |
| Outputs | Console, file, InfluxDB, Prometheus, Elasticsearch, TimescaleDB, VictoriaMetrics, Graphite, Redis, Kafka, MQTT, HTTP, S3, Azure Blob Storage, Google Cloud Storage, Slack, Datadog, Splunk, New Relic, QuestDB, CrateDB, Amazon Kinesis, Azure Monitor, Google Cloud Monitoring |
| Processors | Tags, renaming, default values, value mapping, dates, pivot, clone, regex, template, conversion, enrichment, Python code, external programs |
| Aggregators | Basic statistics, counter, histogram, moving average, percentile, rate, windowing |
| Extensions | Anomaly detection, stream windows, read-only web API, CloudWatch, AI agents |
| Operation | Configuration changes while running, automatic restart of failing plugins, undelivered metrics sent again later |
| Secrets | Environment variables, encrypted file, HashiCorp Vault, AWS Secrets Manager |
| Filters | By metric name, tag, field and name prefix, for every plugin |

S3, Azure Blob Storage and Google Cloud Storage were tested against local stand-ins. The cloud plugins and AI agents have not been tested against the real services.

## What is missing

### Plugins

Telegraf has more than 300 plugins, this project 73. Limits of the ones that both have:

- **Ping:** not on Windows.
- **MySQL:** the server's status counters only, no replication or per-table statistics.
- **Azure Monitor:** logs in with an app registration, not with a managed identity.
- **Google Cloud Monitoring:** of several values of a series in one batch only the newest is sent, because Google takes one per request.

### Functions

| Function | Today |
|----------|-------|
| Metrics kept after a crash | With `undelivered_path`, undelivered metrics survive a crash except for the last seconds. Metrics not yet handed to an output are lost |
| Remote control | The web API is read-only. Change the configuration file instead |
| Encryption settings | AMQP, HTTP, Kafka, MQTT, Nginx, Jenkins, QuestDB, CrateDB, Redis, TimescaleDB and VictoriaMetrics have the common `tls` settings. Other plugins have their own or none |
| OAuth2 logins | For the HTTP input and output and Azure Monitor, with client credentials only |
| Running as a service | Files for systemd, Docker, Compose and Kubernetes are included, none for Windows |
| Installation | Needs Python and its packages; Telegraf is a single program |

## References

- [Telegraf plugin directory](https://docs.influxdata.com/telegraf/v1/plugins/)
- [Telegraf configuration](https://docs.influxdata.com/telegraf/v1/configuration/)
