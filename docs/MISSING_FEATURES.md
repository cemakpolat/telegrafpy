# TelegrafPy compared with Telegraf

What TelegrafPy has today and what is still missing. Last checked against the code in December 2026.

## What is there

| Area | Available |
|------|-----------|
| Inputs | CPU, RAM, disk, network, processes, GPU, kernel, interrupts, connection tracking, log files, own programs, StatsD, Docker, Kubernetes, PostgreSQL and MySQL statistics and queries, Nginx, Jenkins, ping, DNS, Redis, Kafka, MQTT, AMQP, CoAP, WebSocket, SNMP, syslog, HTTP APIs, Prometheus, CloudWatch, APM, X.509 certificates |
| Outputs | Console, file, InfluxDB, Prometheus, Elasticsearch, TimescaleDB, VictoriaMetrics, Graphite, Redis, Kafka, MQTT, HTTP, S3, Azure Blob Storage, Google Cloud Storage, Slack, Datadog, Splunk, New Relic, QuestDB, CrateDB, Amazon Kinesis, Azure Monitor, Google Cloud Monitoring |
| Processors | Tags, renaming, default values, value mapping, dates, pivot, clone, regex, template, conversion, enrichment, Python code, external programs |
| Aggregators | Basic statistics, counter, histogram, moving average, percentile, rate, windowing |
| Extensions | Anomaly detection, stream windows, web API (read-only unless an admin key is set), CloudWatch, AI agents |
| Operation | Configuration changes while running, automatic restart of failing plugins, undelivered metrics sent again later |
| Secrets | Environment variables, encrypted file, HashiCorp Vault, AWS Secrets Manager |
| Filters | By metric name, tag, field and name prefix, for every plugin |

S3, Azure Blob Storage and Google Cloud Storage were tested against local stand-ins. The cloud plugins and AI agents have not been tested against the real services.

## What is missing

### Plugins

Telegraf has more than 300 plugins, this project 76. Limits of the ones that both have:

- **Google Cloud Monitoring:** values of a series that are less than 5 seconds apart are left out, because Google refuses them.
- **CoAP:** encryption over UDP (`coaps://`) works with a shared key, not with certificates, and needs `DTLSSocket`, which has to be compiled.

### Functions

| Function | Today |
|----------|-------|
| Metrics kept after a power failure | With `crash_safe`, all but those of the last seconds. After a crash of the agent alone, all that the agent had read |
| Stream windows | Fixed length (tumbling) and sliding. Session windows, which end after a pause, are not supported |
| OAuth2 logins | As an application only (client credentials). Logins of a person, with a refresh token, are not supported |
| Running as a Windows service | Set up with WinSW, not by the agent itself. Every release is tried on Windows Server |
| Installation | Each release has a single program for Linux, macOS (Apple chips only) and Windows, since 1.1.0 also `.deb` and `.rpm`. No package repository for automatic updates, no Homebrew |

## References

- [Telegraf plugin directory](https://docs.influxdata.com/telegraf/v1/plugins/)
- [Telegraf configuration](https://docs.influxdata.com/telegraf/v1/configuration/)
