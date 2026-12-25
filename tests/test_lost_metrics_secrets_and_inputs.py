"""The buffer's limit, UDP inputs under load, secrets, and the tail, exec and statsd inputs"""
import asyncio
import json
import logging
import os
import socket
import sys
import threading
import time

import pytest

from agent import TelegrafPyV2
from base import Metric, ReadError
from core.buffer import BackpressurePolicy, MetricBuffer
from core.config_manager import unknown_settings
from core.plugin_manager import PluginManager
from core.secret_manager import SecretConfig, SecretManager, decrypt, encrypt, encrypt_file
from plugins.inputs.exec_input import ExecInput
from plugins.inputs.statsd_input import StatsdInput
from plugins.inputs.syslog_input import SyslogInputPlugin
from plugins.inputs.tail_input import TailInput
from plugins.outputs.console_output import to_line_protocol
from plugins.parsers import parse, parse_influx


def metrics(n, name="m"):
    return [Metric(name, {}, {"i": i}) for i in range(n)]


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def send(port, *messages):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        for m in messages:
            s.sendto(m if isinstance(m, bytes) else m.encode(), ("127.0.0.1", port))
    time.sleep(0.2)


# ---------------------------------------------------------------- buffer

def test_one_name_may_fill_the_whole_buffer(caplog):
    buffer = MetricBuffer(max_size=1000)
    assert all(buffer.put(m) for m in metrics(1000)) and buffer.get_stats().total_dropped == 0
    with caplog.at_level(logging.WARNING):
        for m in metrics(50):
            buffer.put(m)
    assert buffer.free() == 0 and buffer.get_stats().total_dropped == 50
    assert len([r for r in caplog.records if "Metrics are lost" in r.message]) == 1  # not 50 times


@pytest.mark.parametrize("policy,kept", [(BackpressurePolicy.DROP_NEWEST, 0), (BackpressurePolicy.BLOCK, 0),
                                         (BackpressurePolicy.DROP_OLDEST, 9)])
def test_full_buffer_never_grows(policy, kept):
    buffer = MetricBuffer(max_size=9, backpressure_policy=policy)
    results = [buffer.put(m) for m in metrics(12)]
    assert sum(p.qsize() for p in buffer.partitions) == 9 and results[:9] == [True] * 9
    assert buffer.get_stats().total_dropped == 3


def agent_with(buffer):
    agent = TelegrafPyV2.__new__(TelegrafPyV2)
    agent.metric_buffer, agent.running = buffer, True
    agent.internal_metrics = {"total_metrics_received": 0, "errors": 0}
    return agent


def test_a_read_larger_than_the_buffer_arrives_completely():
    got = []
    buffer = MetricBuffer(max_size=100, batch_size=10, flush_interval=0.05)
    buffer.start(got.extend)
    asyncio.run(agent_with(buffer)._handle_input_metrics(metrics(5000)))
    buffer.stop()
    assert sorted(m.fields["i"] for m in got) == list(range(5000))


def test_a_full_buffer_is_emptied_without_waiting_for_the_interval():
    got = []
    buffer = MetricBuffer(max_size=100, batch_size=10, flush_interval=2)
    buffer.start(got.extend)
    time.sleep(0.1)
    start = time.monotonic()
    asyncio.run(agent_with(buffer)._handle_input_metrics(metrics(3000)))
    assert time.monotonic() - start < 1.5
    buffer.stop()
    assert len(got) == 3000


def test_a_stuck_pipeline_holds_an_input_only_once():
    buffer = MetricBuffer(max_size=100, flush_interval=-4.7)  # waits 0.3 s
    start = time.monotonic()
    asyncio.run(agent_with(buffer)._handle_input_metrics(metrics(500)))
    assert 0.25 < time.monotonic() - start < 1 and buffer.get_stats().total_dropped == 400


# ---------------------------------------------------------------- UDP

def test_syslog_read_returns_while_messages_keep_coming():
    port, stop = free_port(), threading.Event()
    plugin = SyslogInputPlugin("127.0.0.1", port)

    def sender():
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            while not stop.wait(0.01):
                s.sendto(b"<34>Oct 11 22:14:15 h app: x", ("127.0.0.1", port))
    thread = threading.Thread(target=sender)
    thread.start()
    try:
        time.sleep(0.3)
        start = time.time()
        got = plugin.gather()
        assert time.time() - start < 0.5 and got
        assert got[0].timestamp < start - 0.1  # the time of arrival, not of the read
    finally:
        stop.set()
        thread.join()
        plugin.close()
    SyslogInputPlugin("127.0.0.1", port).close()  # the port is free again at once


def test_udp_reports_what_it_had_to_drop(monkeypatch):
    monkeypatch.setattr("plugins.udp.MAX_WAITING", 3)
    port = free_port()
    plugin = SyslogInputPlugin("127.0.0.1", port)
    send(port, *["<34>Oct 11 22:14:15 h app: x"] * 5)
    with pytest.raises(ReadError, match="2 syslog messages lost") as e:
        plugin.gather()
    assert len(e.value.metrics) == 3 and plugin.gather() == []
    plugin.close()


@pytest.mark.parametrize("signalled", [True, False])
def test_agent_delivers_everything_until_it_stops(tmp_path, signalled):
    """The real agent, small buffer, stopped right after the last message"""
    port, out = free_port(), tmp_path / "out.jsonl"
    (tmp_path / "c.toml").write_text(f"""
[global]
interval = 60
[buffer]
max_size = 200
flush_interval = 0.1
[inputs.syslog]
host = "127.0.0.1"
port = {port}
[inputs.exec]
commands = ['"{sys.executable}" "{tmp_path / "many.py"}"']
[outputs.file]
path = "{out.as_posix()}"
""")
    (tmp_path / "many.py").write_text("for i in range(3000): print(f'big n={i}i')")

    async def scenario():
        agent = TelegrafPyV2(str(tmp_path / "c.toml"))
        task = asyncio.create_task(agent.start())
        await asyncio.sleep(3)
        await asyncio.to_thread(send, port, *[f"<34>Oct 11 22:14:15 h app: nr {i}" for i in range(700)])
        if signalled:  # as main() does it for SIGTERM and SIGINT
            agent.shutdown_event.set()
            await asyncio.wait_for(task, 10)
        await agent.stop()
        await asyncio.wait_for(task, 10)
    asyncio.run(scenario())
    lines = [json.loads(line) for line in out.read_text().splitlines()]
    assert {m["fields"]["n"] for m in lines if m["name"] == "big"} == set(range(3000))
    assert len({m["fields"]["message"] for m in lines if m["name"] == "syslog"}) == 700


def test_a_read_that_is_under_way_is_delivered_when_the_agent_stops(tmp_path):
    out = tmp_path / "out.jsonl"
    (tmp_path / "slow.py").write_text("import time; time.sleep(2); print('slow v=1i')")
    (tmp_path / "c.toml").write_text(f"""
[global]
interval = 60
[inputs.exec]
commands = ['"{sys.executable}" "{tmp_path / "slow.py"}"']
[outputs.file]
path = "{out.as_posix()}"
""")

    async def scenario():
        agent = TelegrafPyV2(str(tmp_path / "c.toml"))
        task = asyncio.create_task(agent.start())
        await asyncio.sleep(1.5)
        agent.shutdown_event.set()
        await asyncio.wait_for(task, 10)
        await agent.stop()
    asyncio.run(scenario())
    assert '"slow"' in out.read_text()


# ---------------------------------------------------------------- secrets

def test_secrets_file_is_really_encrypted(tmp_path, monkeypatch):
    plain, target = tmp_path / "s.json", tmp_path / "s.enc"
    plain.write_text('{"db": "pässword-123456"}', encoding="utf-8")
    monkeypatch.setenv("TELEGRAFPY_SECRET_KEY", "the key")
    encrypt_file(str(plain), str(target))
    text = target.read_text()
    assert "word" not in text and encrypt("x", "k") != encrypt("x", "k")
    if os.name != "nt":
        assert target.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        encrypt_file(str(plain), str(target))
    with pytest.raises(ValueError, match="wrong encryption_key"):
        decrypt(text, "other key")
    with pytest.raises(ValueError, match="create it again"):
        decrypt("b2xkIGZvcm1hdA==", "the key")
    manager = SecretManager([SecretConfig("file", {"file_path": str(target), "encryption_key": "the key"})])
    assert manager.resolve_secret("${secret:file:db}") == "pässword-123456"


def test_secrets_inside_text_and_missing_ones(monkeypatch):
    monkeypatch.setenv("DB_USER", "u")
    monkeypatch.setenv("DB_PASS", "p")
    manager = SecretManager()
    assert manager.resolve_secret("pg://${secret:env:DB_USER}:${secret:env:DB_PASS}@h") == "pg://u:p@h"
    left = manager.resolve_secret("pg://${secret:env:DB_USER}:${secret:env:NOT_THERE}@h")
    assert left == "pg://u:${secret:env:NOT_THERE}@h"
    with pytest.raises(ValueError, match=r"secret not found: \$\{secret:env:NOT_THERE\}$"):
        PluginManager(enable_health_checks=False).bind_config(ExecInput, {"commands": [left]})


def test_validation_names_missing_secrets(tmp_path, monkeypatch):
    monkeypatch.delenv("NOT_THERE", raising=False)
    config = tmp_path / "c.toml"
    config.write_text('[global]\ninterval = 5\n[inputs.exec]\ncommands = ["true"]\n'
                      '[outputs.http]\nurl = "http://h/${secret:env:NOT_THERE}"\n')
    assert TelegrafPyV2(str(config)).validate_config_only() == [
        "[outputs.http] secret not found: ${secret:env:NOT_THERE}"]
    web = {"extensions": {"web_enabled": True, "web": {"api_key": "${secret:env:NOT_THERE}"}}}
    assert unknown_settings(web) == ["[extensions.web] secret not found: ${secret:env:NOT_THERE}"]
    web["extensions"]["web_enabled"] = False
    assert unknown_settings(web) == []


def test_the_key_of_the_secrets_file_may_be_a_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAFPY_SECRET_KEY", "k1")
    (tmp_path / "s").write_text(encrypt('{"a": "found"}', "k1"))
    config = tmp_path / "c.toml"
    config.write_text(f'[global]\ninterval = 5\n[secrets.file]\nfile_path = "{(tmp_path / "s").as_posix()}"\n'
                      'encryption_key = "${secret:env:TELEGRAFPY_SECRET_KEY}"\n'
                      '[inputs.exec]\ncommands = ["echo ${secret:file:a}"]\n[outputs.console]\n')
    agent = TelegrafPyV2(str(config))
    assert agent.load_config() and agent.config["inputs"]["exec"]["commands"] == ["echo found"]
    asyncio.run(agent.stop())


# ---------------------------------------------------------------- parsers and exec

def test_line_protocol_is_read_as_it_is_written():
    m = Metric("a b,c", {"t, 1": "x=y z"}, {"i": 3, "f": -1.5e-7, "s": 'say "hi", ok=1 \\ end', "b": True}, 1700000000.123456)
    got = parse_influx(to_line_protocol(m))
    assert (got.name, got.tags, got.fields, got.timestamp) == (m.name, m.tags, m.fields, m.timestamp)
    for bad in ("cpu", "cpu v", "cpu v=", "cpu v=abc", 'cpu v="x', "cpu,t v=1", "cpu v=1 abc", "cpu v=1,"):
        with pytest.raises(ValueError):
            parse_influx(bad)


def test_json_and_single_values():
    (m,), errors = parse('{"a": {"b": 1, "c": [2, null]}, "d": "x"}', "json", "n")
    assert (m.name, m.fields, errors) == ("n", {"a_b": 1, "a_c_0": 2, "d": "x"}, [])
    (m,), _ = parse('[{"name": "cpu", "tags": {"h": "1"}, "fields": {"v": 2}, "timestamp": 5.5}]', "json", "n")
    assert (m.name, m.tags, m.fields, m.timestamp) == ("cpu", {"h": "1"}, {"v": 2}, 5.5)
    found, errors = parse('{"a": 1}\nnonsense\n{"a": 2}\n', "json", "n")
    assert [m.fields["a"] for m in found] == [1, 2] and len(errors) == 1
    assert [parse(t, "value", "n")[0][0].fields["value"] for t in ("42\n", "1.5", "up")] == [42, 1.5, "up"]
    assert parse(" \n", "value", "n") == ([], [])


def python(code):
    return f'"{sys.executable}" -c "{code}"'


def test_exec_runs_all_commands_and_reports_failed_ones():
    plugin = ExecInput([python("print('cpu,h=a v=1i')"), python("import sys; sys.exit('no access')"),
                        "/does/not/exist secret"], timeout=20)
    with pytest.raises(ReadError, match=r"exit code 1: no access \(and 1 more") as e:
        plugin.gather()
    (m,) = e.value.metrics
    assert (m.name, m.tags, m.fields) == ("cpu", {"h": "a"}, {"v": 1})
    (m,) = ExecInput([python("import os; print(os.environ['X'])")], "value", 20, "temp", environment={"X": 7}).gather()
    assert m.name == "temp" and m.fields == {"value": 7} and "command" in m.tags


@pytest.mark.skipif(os.name == "nt", reason="uses a shell")
def test_exec_stops_a_command_with_its_children():
    start = time.monotonic()
    with pytest.raises(ReadError, match="stopped after 0.5 s"):
        ExecInput(["sh -c 'sleep 30 & sleep 30'"], timeout=0.5).gather()
    assert time.monotonic() - start < 5


@pytest.mark.parametrize("settings", [{"commands": "date"}, {"commands": []}, {"commands": [""]},
                                      {"commands": ["a"], "data_format": "xml"}, {"commands": ["a"], "timeout": 0}])
def test_exec_refuses_wrong_settings(settings):
    with pytest.raises(ValueError, match="exec"):
        ExecInput(**settings)


# ---------------------------------------------------------------- tail

def messages(plugin):
    return [m.fields["message"] for m in plugin.gather()]


def test_tail_follows_rotation_and_waits_for_complete_lines(tmp_path):
    log = tmp_path / "app.log"
    log.write_text("old\n")
    plugin = TailInput([str(tmp_path / "*.log")])
    assert messages(plugin) == []
    with log.open("ab") as f:
        f.write("one\r\ntwo\n\nhalf ü".encode()[:-1])
    assert messages(plugin) == ["one", "two"]
    with log.open("ab") as f:
        f.write("ü".encode()[1:] + b" done\nlast words\n")
    log.rename(tmp_path / "app.log.1")             # rotated before the last lines were read
    log.write_text("new file\n")
    assert messages(plugin) == ["half ü done", "last words", "new file"]
    log.write_text("x\n")                          # emptied and written again
    assert messages(plugin) == ["x"]
    (tmp_path / "later.log").write_text("from its start\n")
    (m,) = plugin.gather()
    assert m.fields == {"message": "from its start"} and m.tags == {"path": str(tmp_path / "later.log")}
    log.unlink()
    assert messages(plugin) == []
    log.write_text("back\n")
    assert messages(plugin) == ["back"]
    plugin.close()


def test_tail_pattern_json_and_missing_file(tmp_path):
    log = tmp_path / "a"
    log.write_text('GET /x 200 0.25\nnoise\nGET /y 500 1\n')
    got = TailInput([str(log)], True, pattern=r"(?P<path_>/\S+) (?P<status>\d+) (?P<seconds>\S+)$").gather()
    assert [m.fields for m in got] == [{"path_": "/x", "status": 200, "seconds": 0.25},
                                       {"path_": "/y", "status": 500, "seconds": 1}]
    log.write_text('{"level": "info", "ms": 3}\nbroken\n')
    with pytest.raises(ReadError, match="cannot read 'broken' as json") as e:
        TailInput([str(log)], True, "json").gather()
    assert e.value.metrics[0].fields == {"level": "info", "ms": 3}
    missing = TailInput([str(tmp_path / "missing")])
    with pytest.raises(ReadError, match="No such file|cannot find the file"):
        missing.gather()
    (tmp_path / "missing").write_text("here\n")
    assert messages(missing) == ["here"]
    with pytest.raises(ValueError, match="named groups"):
        TailInput(["a"], pattern=r"\d+")


def test_tail_reads_large_files_in_parts(tmp_path, monkeypatch):
    monkeypatch.setattr("plugins.inputs.tail_input.MAX_BYTES", 10)
    (tmp_path / "a").write_text("".join(f"line {i}\n" for i in range(9)))
    plugin, got = TailInput([str(tmp_path / "a")], True), []
    for _ in range(10):
        got += messages(plugin)
    assert got == [f"line {i}" for i in range(9)]


def test_tail_continues_after_a_restart(tmp_path):
    log, position = tmp_path / "app.log", str(tmp_path / "state" / "tail.json")

    def start():
        return TailInput([str(tmp_path / "*.log")], position_file=position)

    def add(text):
        with log.open("a") as f:
            f.write(text)
    log.write_text("before the first start\n")
    plugin = start()
    add("one\nha")
    assert messages(plugin) == ["one"]
    plugin.close()
    add("lf\ntwo\n")
    plugin = start()
    assert messages(plugin) == ["half", "two"] and messages(plugin) == []
    plugin.close()

    add("last words\n")                            # rotated while the agent is down, to a name that is not followed
    log.rename(tmp_path / "app.log.1")
    log.write_text("new file\n")
    (tmp_path / "other.log").write_text("appeared\n")
    plugin = start()
    assert sorted(messages(plugin)) == ["appeared", "last words", "new file"] and messages(plugin) == []
    plugin.close()

    log.write_text("x\n")                          # emptied while the agent is down
    plugin = start()
    assert messages(plugin) == ["x"]
    add("not saved\n")
    assert messages(plugin) == ["not saved"]       # a crash now sends the last read again, and loses nothing
    assert messages(start()) == ["not saved"]
    plugin.close()

    open(position, "w").write("broken")
    assert messages(start()) == []


def test_tail_follows_a_file_that_is_rotated_to_a_name_it_also_follows(tmp_path):
    log = tmp_path / "app.log"
    log.write_text("")
    plugin = TailInput([str(tmp_path / "app.log*")])
    for round_number in range(3):
        for i in (2, 1):
            if (tmp_path / f"app.log.{i}").exists():
                (tmp_path / f"app.log.{i}").rename(tmp_path / f"app.log.{i + 1}")
        with log.open("a") as f:
            f.write(f"end {round_number}\n")
        log.rename(tmp_path / "app.log.1")
        log.write_text(f"start {round_number}\n")
        assert sorted(messages(plugin)) == [f"end {round_number}", f"start {round_number}"]
    plugin.close()


# ---------------------------------------------------------------- other inputs, rate

def test_websocket_never_gives_up(monkeypatch):
    from plugins.inputs import websocket_input
    attempts, waits, enough, created = [], [], threading.Event(), threading.Event()

    def connect(*args, **kwargs):
        attempts.append(1)
        raise OSError("down")

    async def sleep(seconds):
        created.wait(5)  # the thread starts before the constructor returns
        waits.append(seconds)
        if len(waits) >= 12:
            plugin._closing = True
            enough.set()
    monkeypatch.setattr(websocket_input.websockets, "connect", connect)
    monkeypatch.setattr(websocket_input, "asyncio", type("A", (), {**vars(asyncio), "sleep": staticmethod(sleep)}))
    plugin = websocket_input.WebSocketInputPlugin("ws://127.0.0.1:1")
    created.set()
    assert enough.wait(5) and waits[:6] == [2, 4, 8, 10, 10, 10]


@pytest.mark.parametrize("allowed,expected", [(False, [5.0, 0.5, 2.0]), (True, [5.0, -14.5, 2.0])])
def test_rate_of_a_restarted_counter(allowed, expected):
    from plugins.aggregators.rate_aggregator import RateAggregator
    plugin = RateAggregator(allow_negative=allowed)
    got = [plugin.aggregate([Metric("m", {}, {"v": v}, 1e9 + 10 * i)], None) for i, v in enumerate((100, 150, 5, 25))]
    assert [m.fields["rate_v"] for (m,) in got[1:]] == expected


# ---------------------------------------------------------------- statsd

def test_statsd_types():
    port = free_port()
    plugin = StatsdInput(port=port)
    try:
        send(port, "hits:1|c\nhits:2|c|@0.1", "hits:1|c|#env:prod,beta", "load,host=a:3.5|g", "load,host=a:-1|g",
             *[f"time:{i}|ms" for i in range(1, 11)], "users:ann|s\nusers:bob|s\nusers:ann|s", "_sc|x|0", "size:1:3|d")
        got = {(m.name, tuple(sorted(m.tags.items()))): m.fields for m in plugin.gather()}
        counter = ("metric_type", "counter")
        assert got[("hits", (counter,))] == {"value": 21}
        assert got[("hits", (("beta", "true"), ("env", "prod"), counter))] == {"value": 1}
        assert got[("load", (("host", "a"), ("metric_type", "gauge")))] == {"value": 2.5}
        assert got[("users", (("metric_type", "set"),))] == {"value": 2}
        timing = got[("time", (("metric_type", "timing"),))]
        assert (timing["count"], timing["mean"], timing["lower"], timing["upper"], timing["90_percentile"]) == (10, 5.5, 1, 10, 9)
        assert got[("size", (("metric_type", "timing"),))]["sum"] == 4
        send(port, "load,host=a:+1|g", "hits:1|c")   # a gauge keeps its value, a counter starts again
        assert sorted(m.fields["value"] for m in plugin.gather()) == [1, 3.5]
        send(port, "bad", "x:abc|c", "x:nan|g", "x:1|q", "x:1|c|@0", "ok:1|c", b"\xff\xfe")
        with pytest.raises(ReadError, match="6 invalid messages") as e:
            plugin.gather()
        assert [m.name for m in e.value.metrics] == ["ok"] and plugin.gather() == []
    finally:
        plugin.close()
    assert plugin.gather() == []


def test_statsd_limits_the_number_of_series(monkeypatch):
    monkeypatch.setattr("plugins.inputs.statsd_input.MAX_SERIES", 2)
    port = free_port()
    plugin = StatsdInput(port=port)
    send(port, *[f"g{i}:1|g" for i in range(5)])
    with pytest.raises(ReadError, match="3 values refused") as e:
        plugin.gather()
    assert len(e.value.metrics) == 2
    plugin.close()
