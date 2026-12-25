# TelegrafPy compared with Telegraf

What TelegrafPy has today and what is still missing. Last checked against the code in December 2026.

## What is there

| Area | Available |
|------|-----------|
| Inputs | CPU, RAM, disk, network, processes, GPU, kernel, interrupts, connection tracking, log files, own programs, StatsD, Docker, Kubernetes, PostgreSQL and MySQL statistics and queries, Nginx, Jenkins, ping, DNS, Redis, Kafka, MQTT, AMQP, CoAP, WebSocket, SNMP, syslog, HTTP APIs, Prometheus, CloudWatch, APM, X.509 certificates |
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

Telegraf has more than 300 plugins, this project 76. Limits of the ones that both have:

- **MySQL:** status counters, replication and table sizes, but no statistics per query, user or index.
- **Azure Monitor:** the managed identity works on virtual machines and AKS nodes, not in App Service or with AKS workload identity.
- **Google Cloud Monitoring:** values of a series that are less than 5 seconds apart are left out, because Google refuses them.

### Functions

| Function | Today |
|----------|-------|
| Metrics kept after a crash | With `undelivered_path` and `crash_safe`, all but those still in the `[buffer]` (about a second) and in the open windows of aggregators |
| Encryption settings | Most network plugins have the common `tls` settings. Docker, Kubernetes and the AWS plugins use those of their client libraries. CoAP, SNMP and Syslog have none |
| OAuth2 logins | For the HTTP input and output and Azure Monitor, with client credentials only |
| Running as a Windows service | Set up with WinSW, not yet tested on Windows |
| Installation | You can build a single program for your system, but there are none to download |

## References

- [Telegraf plugin directory](https://docs.influxdata.com/telegraf/v1/plugins/)
- [Telegraf configuration](https://docs.influxdata.com/telegraf/v1/configuration/)
