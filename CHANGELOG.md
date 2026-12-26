# Changelog

`python agent.py --version` shows the version that is running.

## 1.4.1 (2026-12-26)

### Fixed
- A server with secrets (Vault, AWS Secrets Manager) that does not answer no longer stops all metrics when
  the configuration changes, and delays the start by 5 seconds at most. All secrets are read at the same time.
- A plugin whose secret was not found at the start is started as soon as the secret is there, also without
  `auto_restart_failed`. The agent asks again every `health_check_interval`.
- If a changed configuration was rejected, saving the same file again gives it another try.
- **Security:** if the secret for the `api_key` of the AI agents was not found, their API and MCP server
  accepted the text of the reference (`${secret:...}`) as the key. Now the AI agents do not start and the log
  names the missing secret. The web API, which already refused this, now also does so if the reference is only
  a part of the key.

## 1.4.0 (2026-12-26)

### Fixed
- An input or output whose server does not answer no longer holds up the start of the agent. Inputs and
  outputs are created at the same time, and after 5 seconds the agent starts without those that are not
  ready. They join as soon as they are; until then, metrics for such an output wait for it.
- The same applies when the configuration changes while the agent runs, and to restarts of single plugins.
- The agent stops within some 9 seconds, even if a plugin hangs. Before, an output that did not answer
  could delay this for minutes, longer than Docker waits. If you want outputs to have more time for the
  last metrics, set `shutdown_timeout` in `[global]`.
- An agent with a processor that hangs can be stopped.

## 1.3.2 (2026-12-26)

### Fixed
- A plugin whose health check hangs no longer stops the checks of the other plugins. A check that takes
  longer than 5 seconds counts as failed.
- The on-call alert of the AI agents is logged as sent only if PagerDuty or the webhook accepted it.
- The secret part of Microsoft Teams webhook addresses no longer appears in the log.

## 1.3.1 (2026-12-26)

### Fixed
- The console output shows metrics at once in Docker, under systemd and in pipes. Before, they were held
  back until enough had collected, and were lost if the agent was killed.

## 1.3.0 (2026-12-25)

Check these before you update:
- Scripts that use `POST /api/query` must expect status 500 when the agent fails.
- With an API key set, failing plugins can now cause paid model calls.
- On some computers, `[inputs.network]` used the other of two plugins. There, the names of its metrics
  and fields change.

### Fixed
- A question to the AI agents no longer blocks the REST API, the dashboard and the health check until
  it is answered. Over the WebSocket, approvals no longer wait for the answer to a question either.
- `POST /api/query` answers with status 500 and the reason if the agent failed. Before, it reported
  success. WebSocket answers have a new field `success`.
- The WebSocket accepts questions in the form that the documentation showed (`question`, `request_id`).
  Before, they got no answer. The documentation of the API matches the code again.
- `/health` shows that the monitoring agent runs. Before, it always said `stopped` and `degraded`.
- Your own aggregators work as the plugin guide describes. Before, they failed on every batch unless
  they had their own `process_metrics`.
- A plugin whose own health check (`is_healthy()`) fails three times in a row counts as failing: it
  shows in `/health` and `auto_restart_failed` restarts it. Before, there was only a warning in the log.
- The AI agents get an incident (`plugin_down`) for plugins that fail or could not start. Before, this
  happened only in the simulation. With an API key set, each such incident can cause model calls.
- `[inputs.network]` is the same plugin on every computer. Before, the order of the files on the disk
  decided between two.

## 1.2.1 (2026-12-25)

If you approve actions of the AI agents over the WebSocket, update: a rejection sent as `null` or as
text counted as an approval.

### Added
- The agentic extension reports bad data (`bad_data`): when at least 10% of the metrics with one name
  have no values, NaN or infinity, or text in a field that was a number before.

### Fixed
- The AI agents no longer change their instructions during a run. Claude 5.5 and newer check for this
  and can reject the request, so an agent could fail after its first tool call.
- When the model declines a request or its answer is cut off, the agent says so. Before, it reported
  "Reached max steps". An answer can have 16,000 tokens instead of 4,096.
- Over the WebSocket, only `true` approves an action. Before, `null` or a text such as `"no"` did, too.
- An approval that no agent is waiting for, for example after the time limit, is reported as such.
  Before, it was confirmed as "approved", although nothing was executed.
- The scenario runner starts the AI agents with `--no-dry-run` and fails if they make no diagnosis.
  Before, it never called the model and still passed.
- `reconfigure_plugin` works with the simulated plugins of the demo and the scenarios.
- The AI agents close the incident database after each access. Before, the file could stay open.

## 1.2.0 (2026-12-25)

### Added
- The agentic extension reports an output as slow (`slow_output`) when its writes take more than a
  fifth of the output timeout on average, 6 seconds by default.
- It also reports when a disk that TelegrafPy writes to is more than 85% full (`disk_pressure`): that
  of a file output, of `undelivered_path` or of the log file.

### Fixed
- `get_output_health` shows AI agents the real write times, counts and last error of each output.
  Before, they were always 0 or empty.
- The average write time of an output includes writes that timed out.
- The pipeline statistics for AI agents count the errors of inputs, processors, aggregators and
  outputs separately. Before, all errors counted as input errors, and the others were always 0.
- The programs, the `.deb` and `.rpm` packages and the Python package contain the playbooks of the AI
  agents. Before, only the Docker image and the source code did. A missing `playbooks_dir` is logged.
- The diagnosis agent gets the state of the pipeline at the time of the incident. Before, it was empty.
- With `--debug`, S3, Kinesis and CloudWatch no longer write the temporary AWS session token to the log.
- An unreachable Kafka server no longer floods the log with some 20 lines per second.

## 1.1.1 (2026-12-25)

If a URL in your configuration contains a login or token, update, and then change that password or
token: earlier versions could write it to the log, and some inputs to the database.

### Fixed
- Logs and error messages no longer show logins and tokens that are part of a URL, such as
  `http://user:password@host`, `?token=...` or the end of a Slack, Discord or Telegram webhook.
  Older log files may still contain them.
- The HTTP API, WebSocket, Jenkins, CoAP and certificate inputs no longer store them in the database
  as part of the tag `url`, `uri` or `source`. If your URL contains a login or token, its values
  continue in a new series, with `***` in the tag: adjust dashboards that filter by it. Older values
  in the database still contain them.
- AI agents get the hints and steps of the playbooks. Before, they ignored those of the bundled
  playbooks, and `queue_pressure` never matched. What needs your approval has not changed.

## 1.1.0 (2026-12-25)

### Added
- Describe sensors and machines in `[[devices]]`, with location, units and normal ranges. AI agents
  read them, with the current values, through the MCP server: see "Describe devices" in
  `docs/AGENTIC_API.md`.
- Docker Compose: Grafana starts with a dashboard for CPU, memory, disk and network.
- `.deb` and `.rpm` packages for Linux on Intel/AMD and ARM, with the systemd service. See "Running as
  a Linux Service" in `docs/GETTING_STARTED.md`.

### Fixed
- Kubernetes input: InfluxDB no longer rejects values because a field changes between integer and
  decimal. `k8s/rbac.yaml` gives it the permissions that it needs in the cluster.
- `/health` of the AI agents shows the real uptime instead of 0.
- With AI agents enabled, the agent stops at once instead of after up to 10 seconds.
- Disk input on Windows: `/`, which is also the default, means the system drive (usually `C:`).
  Before, it reported nothing and gave no error.

### Changed
- `/health` of the AI agents, which the Kubernetes setup uses, is `degraded` when an input or output
  failed three times in a row or could not start. `checks.plugins.failing` has the number. It still
  answers with HTTP 200.
- Docker Compose: the MQTT broker needs a login and `MQTT_PASSWORD`, see the README. Before, it
  accepted everyone on this machine.
- `k8s/`: the tag `host` is always `telegrafpy-agent`. Before, it was the name of the pod, which
  changes with every restart. Adjust dashboards that filter by it.

## 1.0.1 (2026-12-25)

### Fixed
- The CPU, disk, HTTP API, Kubernetes and certificate inputs follow `[global] interval`. Before,
  they used their own default (5, 30, 5, 60 and 3600 seconds) unless their section had an
  `interval`. With a short global interval, give Kubernetes and certificates a longer one:
  `interval = 3600`. Cloud inputs keep their `collection_interval`.

### Added
- The Docker image also runs on ARM, such as Apple Silicon Macs and Raspberry Pi (64-bit).

## 1.0.0 (2026-12-25)

### Changed
- Metric times have microseconds. Before, databases such as InfluxDB kept only the last of
  several values of a series within one second. In JSON (files, Kafka, MQTT, HTTP and others)
  `timestamp` is now a number with decimals. Graphite and Datadog still get whole seconds.
- `--validate-config` fails for unknown sections and settings, and for intervals that are not
  a number above 0. When running, unknown ones are logged as a warning.
- `[logging]`, `[global] log_level`, `[global] debug` and `--debug` work from the start. The
  environment variables `TELEGRAFPY_LOG_FILE` and `TELEGRAFPY_LOG_LEVEL` win over the file.
- Google Cloud Monitoring gets all values of a series that are at least 5 seconds apart.
- AI agents: an incident ends when its problem is gone; model calls are limited per hour.
- A read that brings more metrics than fit into the buffer waits for room. Before, metrics with
  the same name could only use a part of the buffer, and the rest was lost without a message.
  Metrics that are lost nevertheless are reported in the log.
- The syslog input receives in the background. Before, a read did not end while messages kept
  arriving. Its `timeout` has no effect any more.
- A plugin whose secret is not found does not start. Before, it used the text `${secret:...}`
  as the password. Secrets inside a longer text are replaced too.
- The Kafka and AMQP inputs read everything that is waiting, up to 50,000 messages per interval.
  Before, it was 500 and 1,000. The WebSocket input never stops trying to reconnect.
- When the agent stops, reads that are under way finish, and what listening inputs have received
  since their last read is sent.
- The `rate` aggregator takes a falling value for a restarted counter and no longer reports a
  negative rate. Set `allow_negative = true` for values that may fall.
- On Windows, Ctrl+Break stops the agent cleanly, like Ctrl+C.
- `[secrets.file]` uses real encryption. Create encrypted files again with `--encrypt-secrets`.

### Added
- Inputs `tail` (log files), `exec` (your own programs) and `statsd`.
- 20 plugins, OAuth2 for HTTP, a systemd service, undelivered metrics kept on disk, changes to
  the configuration while running, automatic restart of failing plugins, `process_timeout`.
- Web API: restart, pause and resume plugins and replace the configuration, with an `admin_key`.
- `[output_manager] crash_safe`, which also restores the buffer and open windows after a crash.
- Encryption for SNMP (version 3), Syslog (TLS) and CoAP (TLS, DTLS); Syslog messages in RFC 5424 format.
- OAuth2 with signed tokens, token files and header login, also for Prometheus and VictoriaMetrics.
- MySQL statistics per query, user and index; Azure App Service and AKS workload identities.
- `tls_*` settings for more plugins; a build of a single program;
  a Windows service; ping on Windows; MySQL replication and table sizes; Azure managed identity.

### Removed
- `fast_model` and `semantic_memory_enabled` in `[agentic]`, which had no effect.
- `setup.py`; `pyproject.toml` replaces it.
