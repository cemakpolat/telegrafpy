"""Judges the long-running test of docker-compose.soak.yml: python test-harness/soak_check.py [24h]

Exits with 1 if the agent lost metrics, paused, dropped something or its memory keeps growing."""
import csv
import io
import subprocess
import sys
from datetime import datetime

INTERVAL = 10  # seconds, as in configs/soak.toml
RATE = 20  # messages per second of the service "load"


def query(period: str, measurement: str, field: str = "value"):
    """[(time, value)], oldest first"""
    flux = (f'from(bucket: "metrics") |> range(start: -{period}) '
            f'|> filter(fn: (r) => r._measurement == "{measurement}" and r._field == "{field}") '
            '|> group() |> sort(columns: ["_time"]) |> keep(columns: ["_time", "_value"])')
    out = subprocess.run(["docker", "exec", "telegrafpy-soak-influxdb-1", "influx", "query", "--raw",
                          "--org", "telegrafpy", "--token", "soak-test-token", flux],
                         capture_output=True, text=True, check=True).stdout
    rows = csv.DictReader(io.StringIO("\n".join(x for x in out.splitlines() if x and x[0] != "#")))
    return [(datetime.fromisoformat(r["_time"][:19] + "+00:00").timestamp(), float(r["_value"])) for r in rows]


def rise(counter):
    """How far a counter rose. A lower value: its program was restarted and began at 0"""
    return sum(b - a if b >= a else b for (_, a), (_, b) in zip(counter, counter[1:]))


def stream_loss(sent, total):
    """The counters received after the first total have to add up to how far the total rose"""
    if len(total) < 2:
        return 0, 0
    return rise(total), rise(total) - sum(v for t, v in sent if total[0][0] < t <= total[-1][0])


def machine_was_busy(total, start, end):
    """The service "load" was slowed down in the same time, so it was not the agent"""
    before = [v for t, v in total if t <= start + INTERVAL / 2]
    after = [v for t, v in total if t >= end - INTERVAL / 2]
    return bool(before and after) and 0 <= after[0] - before[-1] < RATE * (end - start) / 2


def growth(memory):
    """MB between the medians of the second and the last quarter: the first is the start"""
    n = len(memory) // 4
    if not n:
        return 0.0
    values = [v for _, v in memory]
    return sorted(values[-n:])[n // 2] - sorted(values[n:2 * n])[n // 2]


def main(period="24h"):
    ram = query(period, "ram", "percent")
    if len(ram) < 2:
        sys.exit("No metrics in this period")
    total = query(period, "soak_total")
    gaps = [(a, b - a, machine_was_busy(total, a, b)) for (a, _), (b, _) in zip(ram, ram[1:]) if b - a > 2.5 * INTERVAL]
    sent, lost = stream_loss(query(period, "soak_sent"), total)
    memory = query(period, "process_metrics", "memory_mb")
    uptime = [v for _, v in query(period, "telegrafpy_uptime_seconds")]
    dropped = rise(query(period, "telegrafpy_output_metrics_dropped_total"))
    errors = rise(query(period, "telegrafpy_errors_total"))
    waiting = query(period, "telegrafpy_output_metrics_waiting")
    grown = growth(memory)
    restarts = sum(b < a for a, b in zip(uptime, uptime[1:]))

    print(f"Period    {(ram[-1][0] - ram[0][0]) / 3600:.1f} hours, agent restarts: {restarts}")
    print(f"Stream    {sent:.0f} sent, {lost:.0f} lost (a restart costs up to {30 * RATE}: UDP messages do not wait)")
    print(f"Gaps      {len(gaps)}" + "".join(
        f"\n          {datetime.fromtimestamp(t):%d.%m. %H:%M:%S}: {s:.0f} s{', the whole computer was slow' if busy else ''}" for t, s, busy in gaps[-10:]))
    print(f"Memory    {memory[0][1]:.0f} MB at first, {memory[-1][1]:.0f} MB now, "
          f"{max(v for _, v in memory):.0f} MB at most, growth {grown:+.1f} MB")
    print(f"Outputs   {dropped:.0f} dropped, {max(v for _, v in waiting):.0f} waiting at most, {waiting[-1][1]:.0f} now")
    print(f"Errors    {errors:.0f} (failed writes while InfluxDB is down count too)")
    # ponytail: fixed limits. 0.1 % covers a counter that is read just before its total
    allowed = max(50, sent * 0.001) + restarts * 30 * RATE
    bad = any(not busy for *_, busy in gaps) or dropped > 0 or lost > allowed or grown > 30
    print("PROBLEMS FOUND" if bad else "OK")
    return bad


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:2]))
