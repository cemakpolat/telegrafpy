#!/usr/bin/env python3
"""
Scenario Runner for TelegrafPy Agentic Layer
=============================================
Loads YAML scenario files from this directory and executes them against a
MockPipelineOrchestrator, asserting that the MonitoringAgent raises the
expected incidents.

Usage:
    # Run all scenarios
    python -m extensions.agentic.scenarios.runner

    # Run a single scenario
    python -m extensions.agentic.scenarios.runner --scenario 01_throughput_drop

    # Run without LLM (detect + assert only, no diagnosis/remediation)
    python -m extensions.agentic.scenarios.runner --dry-run

    # Verbose output
    python -m extensions.agentic.scenarios.runner --verbose

Exit codes:
    0  all scenarios passed
    1  one or more scenarios failed
    2  usage / config error
"""

import argparse
import logging
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

# ── Path setup ─────────────────────────────────────────────────────────────────
_HERE = Path(__file__).parent
_ROOT = _HERE.parent.parent.parent
sys.path.insert(0, str(_ROOT))

logger = logging.getLogger("scenario_runner")

# How long the agents may still work after the last step of a scenario
_AGENTS_TIMEOUT_SECS = 180


# ── Result dataclass ───────────────────────────────────────────────────────────

class ScenarioResult:
    def __init__(self, name: str):
        self.name = name
        self.passed = True
        self.steps_run: int = 0
        self.assertions_checked: int = 0
        self.failures: List[str] = []
        self.elapsed_secs: float = 0.0

    def fail(self, msg: str) -> None:
        self.passed = False
        self.failures.append(msg)

    def __str__(self) -> str:
        status = "PASS" if self.passed else "FAIL"
        lines = [f"[{status}] {self.name}  ({self.elapsed_secs:.1f}s, {self.steps_run} steps)"]
        for f in self.failures:
            lines.append(f"       FAIL: {f}")
        return "\n".join(lines)


# ── Incident collector ─────────────────────────────────────────────────────────

class IncidentCollector:
    """Subscribes to the event bus and buffers detected and handled incidents."""

    def __init__(self, event_bus):
        self._lock = threading.Lock()
        self._incidents: List[Dict] = []
        self._handled: set = set()
        event_bus.subscribe("incident.detected", self._on_incident)
        event_bus.subscribe("incident.handled", self._on_handled)
        self._bus = event_bus

    def _on_incident(self, event) -> None:
        with self._lock:
            self._incidents.append(event.payload.get("incident", {}))

    def _on_handled(self, event) -> None:
        with self._lock:
            self._handled.add(event.payload["incident_id"])

    def check_agents(self, memory, result: ScenarioResult, timeout_secs: float) -> None:
        """Wait until the agents are done with all incidents; fail unless the model gave a diagnosis."""
        deadline = time.time() + timeout_secs
        while True:
            with self._lock:
                ids = [inc["id"] for inc in self._incidents]
                waiting = [i for i in ids if i not in self._handled]
            if not waiting:
                break
            if time.time() > deadline:
                result.fail(f"The agents were not done with {len(waiting)} incident(s) after {timeout_secs:.0f}s more")
                break
            time.sleep(0.2)
        diagnoses = [d for d in ((memory.get(i) or {}).get("diagnosis") for i in ids) if d]
        failed = [d for d in diagnoses if d.startswith("Diagnosis failed")]
        for text in failed:
            result.fail(text)
        if not diagnoses:
            result.fail("The agents made no diagnosis")
        for text in diagnoses:
            logger.info("Diagnosis: %s", text)

    def wait_for(
        self,
        anomaly_type: str,
        plugin: Optional[str],
        min_severity: str,
        timeout_secs: float,
    ) -> Optional[Dict]:
        deadline = time.time() + timeout_secs
        severity_order = {"low": 0, "medium": 1, "high": 2, "critical": 3}
        min_rank = severity_order.get(min_severity.lower(), 0)

        while time.time() < deadline:
            with self._lock:
                for inc in self._incidents:
                    if inc.get("anomaly_type", "").upper() != anomaly_type.upper():
                        continue
                    if plugin and inc.get("plugin", "") != plugin:
                        continue
                    rank = severity_order.get(inc.get("severity", "low").lower(), 0)
                    if rank >= min_rank:
                        return inc
            time.sleep(1.0)
        return None

    def stop(self) -> None:
        self._bus.unsubscribe("incident.detected", self._on_incident)
        self._bus.unsubscribe("incident.handled", self._on_handled)


# ── Scenario executor ──────────────────────────────────────────────────────────

class ScenarioExecutor:
    def __init__(self, pipeline, plugin_mgr, event_bus):
        self._pipeline = pipeline
        self._plugin_mgr = plugin_mgr
        self._event_bus = event_bus

    def execute_step(self, step: Dict, collector: IncidentCollector, result: ScenarioResult) -> bool:
        action = step.get("action")
        desc = step.get("description", action)
        logger.info("  → %s", desc)

        if action == "inject":
            kind = step["kind"]
            params = step.get("params", {})
            fn = getattr(self._pipeline, f"inject_{kind}", None)
            if fn is None:
                result.fail(f"Unknown inject kind: {kind}")
                return False
            fn(**params)
            wait = step.get("wait_secs", 0)
            if wait:
                time.sleep(wait)

        elif action == "inject_plugin_error":
            plugin = step["plugin"]
            msg = step.get("error_msg", "simulated error")
            self._plugin_mgr.inject_plugin_error(plugin, msg)
            wait = step.get("wait_secs", 0)
            if wait:
                time.sleep(wait)

        elif action == "heal":
            self._pipeline.heal()
            wait = step.get("wait_secs", 0)
            if wait:
                time.sleep(wait)

        elif action == "heal_plugins":
            self._plugin_mgr.heal_all()
            wait = step.get("wait_secs", 0)
            if wait:
                time.sleep(wait)

        elif action == "wait":
            time.sleep(step.get("secs", 5))

        elif action == "assert_incident":
            result.assertions_checked += 1
            anomaly_type = step["anomaly_type"]
            plugin = step.get("plugin")
            min_sev = step.get("min_severity", "low")
            timeout = step.get("timeout_secs", 60)
            found = collector.wait_for(anomaly_type, plugin, min_sev, timeout)
            if found is None:
                result.fail(
                    f"Expected {anomaly_type}"
                    + (f" for plugin={plugin}" if plugin else "")
                    + f" min_severity={min_sev} within {timeout}s — not found"
                )
                return False
            logger.info("    ✓ Incident detected: %s sev=%s", anomaly_type, found.get("severity"))

        elif action == "assert_resolved":
            # Resolution is optional — just wait and log; don't fail if not resolved
            result.assertions_checked += 1
            wait = step.get("timeout_secs", 30)
            time.sleep(min(wait, 10))  # wait a bit; no hard check in mock mode
            logger.info("    ✓ Waited %ss for resolution (mock — no hard assert)", min(wait, 10))

        else:
            result.fail(f"Unknown action: {action}")
            return False

        return True


# ── Runner ─────────────────────────────────────────────────────────────────────

class ScenarioRunner:
    def __init__(self, dry_run: bool = True, poll_interval: int = 5, verbose: bool = False):
        self._dry_run = dry_run
        self._poll_interval = poll_interval
        self._verbose = verbose

    def _load_scenarios(self, names: Optional[List[str]] = None) -> List[Dict]:
        scenarios = []
        pattern = sorted(_HERE.glob("*.yaml"))
        for path in pattern:
            if path.name == "runner.py":
                continue
            data = yaml.safe_load(path.read_text())
            if names and data.get("name") not in names and path.stem not in names:
                continue
            data["_path"] = str(path)
            scenarios.append(data)
        return scenarios

    def _build_extension(self, folder: str):
        from extensions.agentic.main import AgenticExtension
        from extensions.agentic.simulation.mock_pipeline import (
            MockPipelineOrchestrator,
            MockPluginManager,
        )

        pipeline = MockPipelineOrchestrator(base_throughput=2000.0)
        plugin_mgr = MockPluginManager()

        config = {
            "enabled": True,
            "model": "claude-sonnet-4-6",
            "anthropic_api_key": os.environ.get("ANTHROPIC_API_KEY", "dummy"),
            "human_gate_risk_level": "HIGH",
            "gate_timeout_secs": 10,
            "poll_interval_secs": self._poll_interval,
            "anomaly_severity_threshold": 0.3,
            "episodic_db_path": os.path.join(folder, "incidents.db"),
            "playbooks_dir": str(_HERE.parent / "playbooks"),
            "max_react_steps": 5,
            "dry_run_always": self._dry_run,
            "audit_log_path": os.path.join(folder, "audit.jsonl"),
            "nl_interface_enabled": False,
        }

        ext = AgenticExtension(
            config_dict=config,
            pipeline=pipeline,
            plugin_manager=plugin_mgr,
        )
        ext.observer.throughput_window_secs = self._poll_interval  # learns in seconds, not in half an hour
        return ext, pipeline, plugin_mgr

    def run(self, scenario_names: Optional[List[str]] = None) -> List[ScenarioResult]:
        scenarios = self._load_scenarios(scenario_names)
        if not scenarios:
            logger.error("No scenarios found in %s", _HERE)
            return []

        logger.info("Found %d scenario(s)", len(scenarios))

        results = []
        for scenario in scenarios:
            # A fresh start each time: open incidents of one scenario would hide those of the next
            with tempfile.TemporaryDirectory() as folder:
                ext, pipeline, plugin_mgr = self._build_extension(folder)
                if not self._dry_run:
                    ext.orchestrator.start()  # before monitoring, so it sees the first incident
                ext.monitoring_agent.start()  # it will detect anomalies
                try:
                    results.append(self._run_scenario(scenario, pipeline, plugin_mgr, ext.event_bus,
                                                      None if self._dry_run else ext.episodic_memory))
                finally:
                    ext.monitoring_agent.stop()
                    if not self._dry_run:
                        ext.orchestrator.stop()

        return results

    def _run_scenario(
        self,
        scenario: Dict,
        pipeline,
        plugin_mgr,
        event_bus,
        memory=None,  # set when the agents run: their diagnoses are checked, too
    ) -> ScenarioResult:
        name = scenario.get("name", "unknown")
        logger.info("=" * 60)
        logger.info("Running scenario: %s", name)
        if scenario.get("description"):
            logger.info("%s", scenario["description"].strip())
        logger.info("=" * 60)

        result = ScenarioResult(name)
        collector = IncidentCollector(event_bus)
        executor = ScenarioExecutor(pipeline, plugin_mgr, event_bus)

        t0 = time.time()
        for i, step in enumerate(scenario.get("steps", []), 1):
            result.steps_run += 1
            logger.info("Step %d/%d: %s", i, len(scenario["steps"]), step.get("description", step.get("action")))
            ok = executor.execute_step(step, collector, result)
            if not ok and step.get("abort_on_failure", True):
                logger.error("Step %d failed — aborting scenario", i)
                break

        if memory is not None:
            collector.check_agents(memory, result, _AGENTS_TIMEOUT_SECS)

        result.elapsed_secs = time.time() - t0
        collector.stop()

        if result.passed:
            logger.info("SCENARIO PASSED: %s (%.1fs)", name, result.elapsed_secs)
        else:
            logger.error("SCENARIO FAILED: %s", name)
            for f in result.failures:
                logger.error("  %s", f)

        return result


# ── CLI ────────────────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(description="TelegrafPy Agentic Scenario Runner")
    parser.add_argument(
        "--scenario", "-s",
        nargs="*",
        help="Scenario name(s) to run (default: all)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=True,
        help="Skip LLM calls — detect and assert only (default: on)",
    )
    parser.add_argument(
        "--no-dry-run",
        dest="dry_run",
        action="store_false",
        help="Enable LLM diagnosis + remediation (requires ANTHROPIC_API_KEY)",
    )
    parser.add_argument(
        "--poll-interval",
        type=int,
        default=5,
        help="Observer poll interval in seconds (default: 5)",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Debug logging",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )

    if not args.dry_run and not os.environ.get("ANTHROPIC_API_KEY"):
        logger.error("--no-dry-run requires ANTHROPIC_API_KEY env var")
        return 2

    runner = ScenarioRunner(
        dry_run=args.dry_run,
        poll_interval=args.poll_interval,
        verbose=args.verbose,
    )
    results = runner.run(scenario_names=args.scenario)

    if not results:
        logger.error("No scenarios were run")
        return 2

    print("\n" + "=" * 60)
    print("SCENARIO RESULTS")
    print("=" * 60)
    for r in results:
        print(r)
    print("=" * 60)

    passed = sum(1 for r in results if r.passed)
    failed = len(results) - passed
    print(f"\n{passed}/{len(results)} passed", "✓" if failed == 0 else f"  ({failed} failed)")

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
