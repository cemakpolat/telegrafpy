"""The agent's own counters: Prometheus text at /metrics, JSON at /status"""

import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse

router = APIRouter()


def _agent(request: Request):
    agent = request.app.state.agent
    if agent is None:
        raise HTTPException(status_code=503, detail="TelegrafPy instance not available")
    return agent


def prometheus_text(agent) -> str:
    """Internal counters in Prometheus text exposition format"""
    counters = agent.internal_metrics
    started = counters["start_time"]
    samples = [
        ("telegrafpy_metrics_received_total", "counter", "Metrics accepted from inputs",
         counters["total_metrics_received"]),
        ("telegrafpy_metrics_processed_total", "counter", "Metrics that left the processing pipeline",
         counters["total_metrics_processed"]),
        ("telegrafpy_metrics_sent_total", "counter", "Metrics written to at least one output",
         counters["total_metrics_sent"]),
        ("telegrafpy_errors_total", "counter", "Failed plugin calls, dropped metrics and other pipeline errors", counters["errors"]),
        ("telegrafpy_buffer_utilization_ratio", "gauge", "Fill level of the metric buffer (0-1)",
         agent.metric_buffer.get_performance_metrics()["buffer_utilization"] if agent.metric_buffer else 0),
        ("telegrafpy_uptime_seconds", "gauge", "Seconds since the agent started",
         time.time() - started if started else 0),
    ]
    text = "".join(f"# HELP {name} {help_text}\n# TYPE {name} {kind}\n{name} {value}\n"
                   for name, kind, help_text, value in samples)

    plugins = agent.plugin_manager.get_all_plugins() if agent.plugin_manager else {}
    outputs = agent.output_manager.get_performance_metrics()["output_details"] if agent.output_manager else {}
    for name, kind, help_text, label, values in (
            ("telegrafpy_plugin_errors_total", "counter", "Failed calls per plugin", "plugin",
             {plugin: info.error_count for plugin, info in plugins.items()}),
            ("telegrafpy_output_metrics_waiting", "gauge", "Undelivered metrics that will be sent again", "output",
             {output: details["metrics_waiting"] for output, details in outputs.items()}),
            ("telegrafpy_output_metrics_dropped_total", "counter", "Undelivered metrics given up", "output",
             {output: details["metrics_dropped"] for output, details in outputs.items()})):
        text += f"# HELP {name} {help_text}\n# TYPE {name} {kind}\n"
        for key, value in values.items():
            key = key.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
            text += f'{name}{{{label}="{key}"}} {value}\n'
    return text


@router.get("/metrics", response_class=PlainTextResponse)
def metrics(request: Request):
    return PlainTextResponse(prometheus_text(_agent(request)),
                             media_type="text/plain; version=0.0.4; charset=utf-8")


@router.get("/status")
@router.get("/api/metrics/status")
def status(request: Request):
    return _agent(request).get_status()
