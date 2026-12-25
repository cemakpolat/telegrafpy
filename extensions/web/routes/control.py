"""Controlling the agent. The server registers these routes only if they are enabled, and
lets only requests with the admin key through."""

import asyncio
import logging
import shutil
import threading
from pathlib import Path

import toml
from fastapi import APIRouter, Body, HTTPException, Request

from .metrics import _agent

router = APIRouter()
config_router = APIRouter()
_config_lock = threading.Lock()


def _log(request: Request, what: str):
    logging.warning(f"Web API: {what}, requested by {request.client.host if request.client else 'unknown'}")


@router.post("/api/plugins/{name}/{action}")
def control_plugin(name: str, action: str, request: Request):
    agent = _agent(request)
    actions = {"restart": agent.restart_plugin, "pause": agent.pause_plugin, "resume": agent.resume_plugin}
    if action not in actions:
        raise HTTPException(404, f"Unknown action, use one of {', '.join(actions)}")
    if name not in agent._loaded:
        raise HTTPException(404, "There is no such plugin, see /plugins for the names")
    _log(request, f"{action} plugin {name}")
    if not actions[action](name):
        raise HTTPException(409, f"Could not {action} the plugin, see the agent's log")
    return {"plugin": name, "action": action}


@config_router.put("/api/config")
def replace_config(request: Request, text: str = Body(media_type="application/toml")):
    """Checks a complete configuration, writes it to the agent's file and applies it. The
    previous file is kept as <name>.bak, and comes back if the agent rejects the new one."""
    agent = _agent(request)
    manager, path = agent.config_manager, Path(agent.config_path)
    try:
        valid, errors = manager.validator.validate(toml.loads(text))
    except Exception as e:
        valid, errors = False, [f"not valid TOML: {e}"]
    if not valid:
        raise HTTPException(422, {"errors": [str(e) for e in errors]})

    def apply():
        asyncio.run_coroutine_threadsafe(manager.reload_config(), agent.event_loop).result(120)
        return agent.config == manager.get_config()  # the agent keeps its old one if it rejects this

    with _config_lock:
        _log(request, "new configuration")
        previous, watching = path.read_text(encoding="utf-8"), manager.reload_enabled
        manager.reload_enabled = False  # the file watcher would apply it a second time
        try:
            shutil.copy2(path, f"{path}.bak")
            path.write_text(text, encoding="utf-8")
            if not apply():
                path.write_text(previous, encoding="utf-8")
                apply()
                raise HTTPException(422, {"errors": ["The agent rejected it and keeps the previous one, see its log"]})
        except OSError as e:
            raise HTTPException(409, f"The configuration file cannot be written: {e}")
        finally:
            manager.reload_enabled = watching
    return {"applied": True, "failing_plugins": agent.failing_plugins()}
