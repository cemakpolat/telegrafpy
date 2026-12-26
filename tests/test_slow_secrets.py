"""A server with secrets that hangs or is down must not hold up the plugins"""
import asyncio
import threading
import time

import pytest

import core.secret_manager as secrets
from tests.test_slow_plugins import Store, config, inp, out, plugins, run, until  # noqa: F401 (plugins is a fixture)

VAULT = '[secrets.vault]\ntoken = "t"\n[plugin_manager]\nhealth_check_interval = 0.2\n'


class Server:
    """Stands for Vault: answers every request with the last part of its name, once `up` is set"""
    def __init__(self):
        self.up, self.down, self.asked = threading.Event(), False, []

    def get_secret(self, reference):
        self.asked.append(reference)
        if self.down:
            raise ConnectionError("refused")
        self.up.wait(30)
        return reference.rsplit("/", 1)[1]


@pytest.fixture
def server(monkeypatch):
    server = Server()
    monkeypatch.setattr(secrets.HashiCorpVaultBackend, "get_secret", lambda self, ref: server.get_secret(ref))
    monkeypatch.setattr(secrets, "SECRET_LIMIT", 0.4)
    yield server
    server.up.set()


def secret(name):
    return f"${{secret:vault:app/{name}}}"


def test_start_while_the_server_hangs(tmp_path, server):
    start = time.monotonic()

    async def scenario(agent, path):
        await until(lambda: Store.got.get("a"))
        assert time.monotonic() - start < 3
        assert set(agent.failing_plugins()) == {f"output_store_{n}" for n in "xyz"}
        await asyncio.sleep(1)
        assert sorted(server.asked) == ["app/x", "app/y", "app/z"]  # not asked again while it hangs
        server.up.set()
        await until(lambda: all(Store.got.get(n) for n in "xyz"))
        assert agent.failing_plugins() == []

    run(tmp_path, config(inp("a", "ok"), out("a", "ok"), *(out(secret(n), n) for n in "xyz"), extra=VAULT), scenario)


def test_metrics_go_on_when_the_configuration_changes_while_the_server_hangs(tmp_path, server):
    async def scenario(agent, path):
        await until(lambda: Store.got.get("a"))
        path.write_text(config(inp("a", "ok"), out("a", "ok"), out(secret("x"), "x"), extra=VAULT))
        longest, last, asked = 0, time.monotonic(), None
        while not asked or last < asked + 0.7:  # longer than SECRET_LIMIT
            await asyncio.sleep(0.01)
            now = time.monotonic()
            longest, last = max(longest, now - last), now
            asked = asked or (now if server.asked else None)
        assert longest < 0.3, longest

    run(tmp_path, config(inp("a", "ok"), out("a", "ok"), extra=VAULT), scenario)


def test_a_rejected_configuration_gets_another_try(tmp_path, server):
    server.down = True

    async def scenario(agent, path):
        await until(lambda: Store.got.get("a"))
        text = config(inp("a", "ok"), out("a", "ok"), out(secret("x"), "x"), extra=VAULT)
        path.write_text(text)
        assert not await agent.config_manager.reload_config()
        assert "output_store_x" not in agent._loaded
        assert agent.config_manager.get_config()["outputs"] == agent.config["outputs"]
        server.down = False
        server.up.set()
        assert await agent.config_manager.reload_config()  # the same content
        await until(lambda: Store.got.get("x"))

    run(tmp_path, config(inp("a", "ok"), out("a", "ok"), extra=VAULT), scenario)
