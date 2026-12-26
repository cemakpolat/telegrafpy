# TelegrafPy Plugin Development Guide

> Last updated: 2026-06-23. All examples are grounded in the actual source code.

## Quick start (60 seconds)

1. Pick a category — `inputs/`, `outputs/`, `processors/`, or `aggregators/`
2. Create one file: `plugins/<category>/<name>_<type>.py`
3. Define exactly one class that inherits the matching base
4. Add `[inputs.<name>]` (or outputs / processors / aggregators) to your TOML config
5. Start telegrafpy — the framework discovers and wires your plugin automatically

No registration boilerplate. No factory wiring. The framework reads your class name, strips the suffix (`Plugin`, `Processor`, `Aggregator`), lowercases the rest, and that becomes the config key.

```
class GPUInput(InputPlugin)        → [inputs.gpu]
class RegexProcessor(Processor)    → [processors.regex]
class RateAggregator(AggregatorPlugin) → [aggregators.rate]
class FileOutputPlugin(OutputPlugin)   → [outputs.file]
```

---

## Table of Contents

1. [How discovery works](#how-discovery-works)
2. [The Metric object](#the-metric-object)
3. [Input plugins](#input-plugins)
4. [Processor plugins](#processor-plugins)
5. [Aggregator plugins](#aggregator-plugins)
6. [Output plugins](#output-plugins)
7. [Optional dependencies — graceful degradation](#optional-dependencies)
8. [Health checks](#health-checks)
9. [Testing your plugin](#testing-your-plugin)
10. [Config mapping rules](#config-mapping-rules)
11. [Real examples from the codebase](#real-examples-from-the-codebase)

---

## How discovery works

`PluginManager._discover_plugin_type()` does this:

```python
for path in Path(f"plugins/{category}s").glob("*.py"):
    module = importlib.import_module(f"plugins.{category}s.{path.stem}")
    for name, cls in inspect.getmembers(module, inspect.isclass):
        if issubclass(cls, base_class) and cls is not base_class:
            register(name.lower().removesuffix("plugin")
                              .removesuffix("processor")
                              .removesuffix("aggregator"), cls)
```

**Implications:**

- One class per file is the convention (multiple are allowed; all get registered).
- The class name drives the config key — don't change the name after deployment.
- The plugin `__init__` signature is the config schema. Every `[inputs.X]` key
  is matched against parameter names by reflection. Unknown keys are silently
  ignored. Required parameters (no default) raise `ValueError` at startup.

---

## The Metric object

```python
from base import Metric

# All fields are required except timestamp (defaults to now)
m = Metric(
    name="cpu_usage",           # measurement name — becomes the table name in outputs
    tags={"host": "web-01"},    # low-cardinality labels (strings only)
    fields={"percent": 72.5},   # actual values (int, float, str, bool)
    timestamp=1700000000,        # Unix epoch seconds, may have decimals
)

# Access
m.name          # "cpu_usage"
m.tags["host"]  # "web-01"
m.fields        # {"percent": 72.5}
m.timestamp     # 1700000000
```

**Rules:**
- Tags: strings only, low cardinality (host, region, env, plugin_name…)
- Fields: any scalar — `float`, `int`, `str`, `bool`. Lists/dicts are not supported.
- `timestamp` is always Unix epoch seconds, with microseconds as decimals. The pipeline does not convert timezones.

---

## Input plugins

**Contract:** `gather() -> List[Metric]`

```python
# plugins/inputs/my_service_input.py
import logging
from typing import List
from base import Metric, InputPlugin

logger = logging.getLogger(__name__)


class MyServiceInput(InputPlugin):
    """Collects latency + status from an internal service.

    Config keys (all optional):
        host     (str)  hostname of the service   default: localhost
        port     (int)  port                      default: 9000
        timeout  (int)  request timeout secs      default: 5
    """

    def __init__(self, host: str = "localhost", port: int = 9000, timeout: int = 5):
        self.host = host
        self.port = port
        self.timeout = timeout

    def gather(self) -> List[Metric]:
        # ... fetch data from self.host:self.port, and let errors raise ...
        return [
            Metric(
                name="my_service",
                tags={"host": self.host},
                fields={"latency_ms": 12.4, "status": "ok"},
            )
        ]

    def is_healthy(self) -> bool:
        """Optional. Called every 30s, see "Health checks"."""
        try:
            # quick connectivity check
            return True
        except Exception:
            return False
```

**Config:**
```toml
[inputs.myservice]
host    = "prod-svc-01"
port    = 9000
timeout = 10
```

**On errors:** raise an exception. The agent logs and counts it, `/health` reports the
plugin after three failures in a row, and the other plugins keep running. If only a part
of a read failed, raise `base.ReadError(message, metrics)` with the metrics you did read.

### interval — who controls it?

The agent does. It calls `gather()` every `interval` seconds of the plugin's section, or
of `[global]` if the section has none. Your plugin does not need the setting.

---

## Processor plugins

**Contract:** `process(metrics: List[Metric]) -> List[Metric]`

Processors are called in the order they appear in config. The return list replaces
the input — you can add, remove, or modify metrics freely.

```python
# plugins/processors/add_region_processor.py
import logging
from typing import List
from base import Metric, Processor

logger = logging.getLogger(__name__)


class AddRegionProcessor(Processor):
    """Stamps every metric with a region tag.

    Config keys:
        region  (str)  tag value to add   required
    """

    def __init__(self, region: str):
        if not region:
            raise ValueError("'region' is required for AddRegionProcessor")
        self.region = region

    def process(self, metrics: List[Metric]) -> List[Metric]:
        out = []
        for m in metrics:
            new_tags = {**m.tags, "region": self.region}
            out.append(Metric(m.name, new_tags, m.fields, m.timestamp))
        return out
```

**Config:**
```toml
[processors.addregion]
region = "eu-west-1"
```

**Tips:**
- Create new `Metric` objects instead of mutating in place — metrics may be shared.
- Return `[]` to drop all metrics; return `[m]` (unchanged) to pass through.
- Raise on errors: the agent logs and counts them, and the batch continues without this processor's changes.

---

## Aggregator plugins

**Contract:** `aggregate(metrics: List[Metric], window: TimeWindow) -> List[Metric]`

The base class collects the metrics and calls `aggregate()` once per `period` with all of
them. Return derived/summary metrics. `TimeWindow` carries `start_time`, `end_time`, and `duration` (seconds).

```python
# plugins/aggregators/sum_aggregator.py
import logging
from collections import defaultdict
from typing import List
from base import Metric, AggregatorPlugin, TimeWindow

logger = logging.getLogger(__name__)


class SumAggregator(AggregatorPlugin):
    """Sums all numeric fields per metric name + tag combination.

    Config keys:
        period         (int)   window size in seconds               default: 60
        drop_original  (bool)  send only the results, not the input  default: True
    """

    def __init__(self, period: int = 60, drop_original: bool = True):
        super().__init__(period, drop_original)  # needed: sets up the buffer

    def aggregate(self, metrics: List[Metric], window: TimeWindow) -> List[Metric]:
        buckets: dict = defaultdict(lambda: defaultdict(float))
        tag_store: dict = {}

        for m in metrics:
            key = (m.name, tuple(sorted(m.tags.items())))
            tag_store[key] = m.tags
            for field, value in m.fields.items():
                if isinstance(value, (int, float)):
                    buckets[key][field] += value

        results = []
        for key, fields in buckets.items():
            name, _ = key
            results.append(Metric(
                name=f"{name}_sum",
                tags=tag_store[key],
                fields=dict(fields),
                timestamp=int(window.end_time),
            ))
        return results
```

**Config:**
```toml
[aggregators.sum]
period = 30
```

---

## Output plugins

**Contract:** `write(metrics: List[Metric]) -> None` (or return an int for bytes written)

The `AsyncOutputManager` calls `write()` in parallel for all configured outputs.
It applies the circuit breaker + retry wrapper around your call — you don't need to
implement either yourself.

```python
# plugins/outputs/my_http_output.py
import json
import logging
import urllib.request
from typing import List
from base import Metric, OutputPlugin

logger = logging.getLogger(__name__)


class MyHttpOutput(OutputPlugin):
    """POSTs metrics as JSON to an HTTP endpoint.

    Config keys:
        url         (str)  target URL                   required
        batch_size  (int)  metrics per request           default: 100
        timeout     (int)  request timeout secs          default: 10
    """

    def __init__(self, url: str, batch_size: int = 100, timeout: int = 10):
        if not url:
            raise ValueError("'url' is required for MyHttpOutput")
        self.url = url
        self.batch_size = batch_size
        self.timeout = timeout

    def write(self, metrics: List[Metric]) -> None:
        for i in range(0, len(metrics), self.batch_size):
            batch = metrics[i : i + self.batch_size]
            payload = [
                {"name": m.name, "tags": m.tags, "fields": m.fields, "ts": m.timestamp}
                for m in batch
            ]
            body = json.dumps(payload).encode()
            req = urllib.request.Request(
                self.url, data=body, method="POST",
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                if resp.status not in (200, 201, 202, 204):
                    raise RuntimeError(f"HTTP {resp.status} from {self.url}")
```

**Config:**
```toml
[outputs.myhttp]
url        = "http://ingest.example.com/metrics"
batch_size = 500
timeout    = 15
```

**On errors:** raise an exception — the circuit breaker will catch it, count the
failure, and retry according to `output_manager.retry_attempts`. Don't swallow errors:
the agent would take the metrics as delivered and they would be lost.

---

## Optional dependencies

If your plugin needs a library that isn't always installed (boto3, psycopg2, paho…),
guard the import and raise a clear error at instantiation time — never at module import
time. This keeps discovery working for unrelated plugins.

```python
# plugins/inputs/s3_metrics_input.py
from typing import List
from base import Metric, InputPlugin

try:
    import boto3
    _BOTO3_AVAILABLE = True
except ImportError:
    boto3 = None
    _BOTO3_AVAILABLE = False

class S3MetricsInput(InputPlugin):
    def __init__(self, bucket: str, region: str = "us-east-1"):
        if not _BOTO3_AVAILABLE:
            raise ImportError(
                "S3MetricsInput requires boto3. Install with: pip install boto3"
            )
        self.client = boto3.client("s3", region_name=region)
        self.bucket = bucket

    def gather(self) -> List[Metric]:
        ...
```

The `__init__.py` in each plugin category already imports every plugin in a guarded
loop — a failing import skips that plugin and logs at DEBUG. Your module-level guard
just ensures the import never fails (only instantiation does).

---

## Health checks

Inputs and outputs can implement `is_healthy() -> bool`. The agent calls it every
`[plugin_manager] health_check_interval` seconds (default: 30). After three failed checks in a
row the plugin counts as failing, as after three failed reads or writes: `/health` is
`degraded`, `auto_restart_failed` restarts it, and the AI agents get an incident.

```python
def is_healthy(self) -> bool:
    try:
        # Must be fast (<1s). Use a ping or lightweight check.
        return self._connection is not None and self._connection.is_open()
    except Exception:
        return False
```

**Rules:**
- Must complete in <1s (it's called on a health-check thread, not the main loop)
- An exception counts as a failed check, and so does no answer within 5s
- If your plugin has no meaningful health concept, leave the method out

---

## Testing your plugin

Create a test file in `tests/unit/`. No fixtures required — instantiate directly.

```python
# tests/unit/test_my_service_input.py
from plugins.inputs.my_service_input import MyServiceInput
from base import Metric


class TestMyServiceInput:
    def test_init_defaults(self):
        p = MyServiceInput()
        assert p.host == "localhost"
        assert p.port == 9000

    def test_gather_returns_list(self):
        p = MyServiceInput()
        result = p.gather()
        assert isinstance(result, list)
        assert all(isinstance(m, Metric) for m in result)

    # Once gather() really connects, also test that errors reach the agent:
    #     with pytest.raises(OSError):
    #         MyServiceInput(host="does-not-exist.invalid").gather()

    def test_is_healthy(self):
        p = MyServiceInput()
        assert isinstance(p.is_healthy(), bool)
```

Run the suite:
```bash
pytest tests/unit/ -q
```

Test with a live pipeline (optional):
```bash
python agent.py --config config/my.toml --validate-config
python agent.py --config config/my.toml
```

---

## Config mapping rules

These are exact — the framework does NOT do fuzzy matching.

| TOML key type | What it maps to | Example |
|---|---|---|
| `[inputs.X]` | `class *Input(InputPlugin)` with key = lowercase sans suffix | `[inputs.gpu]` → `GPUInput` |
| `[outputs.X]` | `class *Output(OutputPlugin)` | `[outputs.file]` → `FileOutputPlugin` |
| `[processors.X]` | `class *Processor(Processor)` | `[processors.regex]` → `RegexProcessor` |
| `[aggregators.X]` | `class *Aggregator(AggregatorPlugin)` | `[aggregators.rate]` → `RateAggregator` |

Each TOML key under the section is passed **by name** to `__init__`. Keys with no
matching parameter are ignored, with a warning in the log. Parameters with no default are required.

```toml
[inputs.myservice]
host    = "prod-01"    # → __init__(host=...)
port    = 9000         # → __init__(port=...)
unknown = "ignored"   # ignored, with a warning
```

---

## Real examples from the codebase

| Plugin | File | Interesting pattern |
|---|---|---|
| `GPUInput` | [plugins/inputs/gpu_input.py](../plugins/inputs/gpu_input.py) | subprocess + fallback (nvidia-smi / rocm-smi) |
| `RegexProcessor` | [plugins/processors/regex_processor.py](../plugins/processors/regex_processor.py) | capture group → new field |
| `PercentileAggregator` | [plugins/aggregators/percentile_aggregator.py](../plugins/aggregators/percentile_aggregator.py) | sliding window for p50/p95/p99 |
| `TimescaleDBOutput` | [plugins/outputs/timescaledb_output.py](../plugins/outputs/timescaledb_output.py) | optional dep guard + batch insert |
| `EnrichmentProcessor` | [plugins/processors/enrichment_processor.py](../plugins/processors/enrichment_processor.py) | GeoIP + DNS + API enrichment with LRU cache |

---

## Checklist before shipping a plugin

- [ ] One class per file, inheriting the correct base
- [ ] All required `__init__` params are documented with types + defaults
- [ ] Optional deps are guarded with `try/except ImportError` at module level; `ImportError` raised at `__init__` time with a clear `pip install` hint
- [ ] `gather()`, `process()`, `aggregate()` and `write()` raise on failure, so the agent can log and count it
- [ ] `is_healthy()`, if there is one, returns a `bool` and completes in <1s
- [ ] Unit test covers: init, happy path, error path, health check
- [ ] `--validate-config` passes: `python agent.py --config config/my.toml --validate-config`
