#!/usr/bin/env python3
"""
TelegrafPy Agentic Demo
=======================
Runs the full agentic layer against a mock pipeline.
No real Telegraf, InfluxDB, or external services required.
The mock pipeline generates realistic-looking stats and lets you
inject anomalies to watch the agents detect, diagnose, and remediate.

Usage:
    # Basic demo (anomaly auto-injected after 30s)
    python -m extensions.agentic.demo

    # Interactive mode (anomaly injection via CLI prompts)
    python -m extensions.agentic.demo --interactive

    # Skip LLM calls (agents detect + log but don't call Claude)
    python -m extensions.agentic.demo --dry-run

Requirements:
    ANTHROPIC_API_KEY env var (unless --dry-run)
"""

import argparse
import logging
import os
import sys
import tempfile
import threading
import time

# ── Path setup ─────────────────────────────────────────────────────────────────
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("demo")


def build_agentic_extension(dry_run: bool, poll_interval: int):
    """Assemble the AgenticExtension against the mock pipeline."""
    from extensions.agentic.main import AgenticExtension
    from extensions.agentic.simulation.mock_pipeline import MockPipelineOrchestrator, MockPluginManager

    pipeline = MockPipelineOrchestrator(base_throughput=2000.0)
    plugin_mgr = MockPluginManager()
    folder = tempfile.mkdtemp(prefix="telegrafpy-demo-")  # open incidents of an earlier demo would hide new ones

    config = {
        "enabled": True,
        "model": "claude-sonnet-4-6",
        "fast_model": "claude-haiku-4-5-20251001",
        "anthropic_api_key": os.environ.get("ANTHROPIC_API_KEY", ""),
        "human_gate_risk_level": "HIGH",
        "gate_timeout_secs": 30,
        "poll_interval_secs": poll_interval,
        "anomaly_severity_threshold": 0.5,
        "episodic_db_path": os.path.join(folder, "incidents.db"),
        "playbooks_dir": os.path.join(os.path.dirname(__file__), "playbooks"),
        "max_react_steps": 8,
        "dry_run_always": dry_run,
        "audit_log_path": os.path.join(folder, "audit.jsonl"),
        "nl_interface_enabled": True,
        "nl_interface_host": "localhost",
        "nl_interface_port": 8765,
    }

    ext = AgenticExtension(
        config_dict=config,
        pipeline=pipeline,
        plugin_manager=plugin_mgr,
    )
    if ext.observer:
        ext.observer.throughput_window_secs = poll_interval  # learns in seconds, not in half an hour
    return ext, pipeline, plugin_mgr


def run_scenario(pipeline, plugin_mgr, scenario: str) -> None:
    """Inject a named anomaly scenario."""
    scenarios = {
        "throughput_drop": lambda: pipeline.inject_throughput_drop(0.25),
        "error_spike": lambda: pipeline.inject_error_spike(0.18),
        "queue_pressure": lambda: pipeline.inject_queue_pressure(0.92),
        "metric_drops": lambda: pipeline.inject_metric_drops(0.12),
        "plugin_error": lambda: plugin_mgr.inject_plugin_error("input_cpu", "simulated CPU plugin crash"),
        "heal": lambda: (pipeline.heal(), plugin_mgr.heal_all()),
    }
    fn = scenarios.get(scenario)
    if fn:
        fn()
        logger.info("Injected scenario: %s", scenario)
    else:
        logger.warning("Unknown scenario: %s. Available: %s", scenario, list(scenarios.keys()))


def interactive_loop(pipeline, plugin_mgr) -> None:
    """Run a simple CLI prompt for manual anomaly injection."""
    print("\n" + "="*60)
    print("INTERACTIVE ANOMALY INJECTION")
    print("="*60)
    print("Commands:")
    print("  throughput_drop  — simulate 75%% throughput drop")
    print("  error_spike      — simulate 18%% error rate")
    print("  queue_pressure   — fill queue to 92%%")
    print("  metric_drops     — drop 12%% of metrics")
    print("  plugin_error     — put input_cpu in error state")
    print("  heal             — remove all injected anomalies")
    print("  status           — print current pipeline stats")
    print("  quit             — exit")
    print("="*60 + "\n")

    while True:
        try:
            cmd = input("anomaly> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            break

        if cmd == "quit":
            break
        elif cmd == "status":
            s = pipeline.get_status()
            print(f"  state={s['state']}  throughput={s['throughput_per_second']:.0f}/s"
                  f"  errors={s['errors']['total']}  queue={s['queue_size']}")
        elif cmd in ("throughput_drop", "error_spike", "queue_pressure", "metric_drops", "plugin_error", "heal"):
            run_scenario(pipeline, plugin_mgr, cmd)
        else:
            print(f"  Unknown command: {cmd}")


def auto_demo_loop(pipeline, plugin_mgr, wait_secs: int) -> None:
    """Automatically inject and heal anomalies on a timer."""
    logger.info("Auto demo: first anomaly in %ds", wait_secs)
    time.sleep(wait_secs)

    scenarios = [
        ("throughput_drop", "Throughput drop", 45),
        ("error_spike", "Error spike", 45),
        ("queue_pressure", "Queue pressure", 45),
        ("plugin_error", "Plugin error", 45),
    ]

    for scenario, label, duration in scenarios:
        logger.info("AUTO DEMO → Injecting: %s", label)
        run_scenario(pipeline, plugin_mgr, scenario)
        time.sleep(duration)
        logger.info("AUTO DEMO → Healing after %s", label)
        run_scenario(pipeline, plugin_mgr, "heal")
        time.sleep(15)

    logger.info("AUTO DEMO complete. Press Ctrl+C to exit.")


def main():
    parser = argparse.ArgumentParser(description="TelegrafPy Agentic Demo")
    parser.add_argument("--interactive", "-i", action="store_true", help="Manual anomaly injection via CLI")
    parser.add_argument("--dry-run", action="store_true", help="Skip LLM calls (detect only)")
    parser.add_argument("--poll-interval", type=int, default=15, help="Observer poll interval in seconds")
    parser.add_argument("--wait", type=int, default=120, help="Seconds before first auto-injected anomaly (normal throughput is learned first)")
    args = parser.parse_args()

    if not args.dry_run and not os.environ.get("ANTHROPIC_API_KEY"):
        print("WARNING: ANTHROPIC_API_KEY not set. Use --dry-run to skip LLM calls.")
        print("         Agents will detect anomalies but cannot run diagnosis/remediation.\n")

    print("\n" + "="*60)
    print("TelegrafPy Agentic Demo")
    print("="*60)
    print(f"  Poll interval : {args.poll_interval}s")
    print(f"  Dry run       : {args.dry_run}")
    print(f"  NL WebSocket  : ws://localhost:8765")
    print("="*60 + "\n")

    ext, pipeline, plugin_mgr = build_agentic_extension(args.dry_run, args.poll_interval)

    if not ext._available:
        print("ERROR: AgenticExtension could not start. Check logs above.")
        sys.exit(1)

    ext.start()
    logger.info("AgenticExtension running. Connect to ws://localhost:8765 to chat.")

    try:
        if args.interactive:
            interactive_loop(pipeline, plugin_mgr)
        else:
            # Run auto demo in a background thread so Ctrl+C works
            t = threading.Thread(
                target=auto_demo_loop,
                args=(pipeline, plugin_mgr, args.wait),
                daemon=True,
            )
            t.start()
            t.join()

    except KeyboardInterrupt:
        logger.info("Interrupted by user")
    finally:
        ext.stop()
        logger.info("Demo stopped.")


if __name__ == "__main__":
    main()
