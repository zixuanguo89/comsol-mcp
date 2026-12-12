import json
from types import SimpleNamespace
import asyncio
from functools import wraps


def run_async(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        return asyncio.run(fn(*args, **kwargs))
    return run


import pytest
from comsol_mcp.server import build_server
from comsol_mcp.config import Settings
from comsol_mcp.core.models import ModelManager


@pytest.fixture(scope="module")
def server():
    return build_server(Settings(tool_profile="compact", tool_deny=["java_eval", "session_kill"]))


async def call(server, name="run_steps", **args):
    result = await server.call_tool(name, args)
    return json.loads(result.content[0].text)


@run_async
async def test_surface_and_filter(server):
    assert set(server._tool_manager._tools) == {
        "discover", "run_steps", "fetch_result", "visual_view_image", "visual_view_animation"}
    hits = await call(server, "discover", names=["java_eval", "session_kill", "geom_build"])
    assert hits["items"]["java_eval"] == hits["items"]["session_kill"] == "unavailable"
    assert "geometry" in hits["items"]["geom_build"]
    for name in ("java_eval", "session_kill", "run_steps"):
        assert (await call(server, steps=[dict(tool=name)]))["invalid"] == 1


@run_async
async def test_preflight(server):
    for args in ({"dimension": "bad"}, {"typo": 3}):
        data = await call(server, steps=[dict(tool="session_status"), dict(tool="model_create", args=args)])
        assert data["invalid"] == 2 and data["completed"] == 0
    data = await call(server, steps=[dict(tool="model_create")], check_only=True)
    assert data["validated"] == 1 and not data["completed"]


@run_async
async def test_stop_and_show(server):
    data = await call(server, steps=[dict(tool="session_status", show=True),
                                    dict(tool="model_describe"), dict(tool="session_start")])
    assert data["failed"] == 2 and data["completed"] == 1
    assert not data["results"]["1"]["connected"]


@run_async
async def test_cache(server):
    data = await call(server, steps=[dict(tool="session_status"), dict(tool="comsol_capabilities")],
                      max_chars=300)
    assert list(data["results"]) == ["2"]
    item = data["results"]["2"]
    page = await call(server, "fetch_result", page=item["page"], offset=5, size=40)
    assert page["text"] == item["preview"][5:45] and page["next"] == 45


def test_refresh_no_remote_rename():
    live = [SimpleNamespace(java=SimpleNamespace(tag=lambda: "m1"), name=lambda: "A")]
    mgr = ModelManager(SimpleNamespace(client=SimpleNamespace(models=lambda: live)))
    assert mgr.sync_from_client()[0]["current"]
    live[0].name = lambda: "B"
    assert mgr.sync_from_client()[0]["name"] == "B"
    live.clear()
    assert mgr.sync_from_client() == [] and mgr.current_name() is None


@run_async
async def test_snapshot_guard_and_allowlist():
    guarded = build_server(Settings(tool_profile="compact", snapshot_before_mutate=True,
                                    tool_allow=["model_remove"]))
    data = await call(guarded, steps=[dict(tool="model_remove")])
    assert "model_snapshot" in data["error"] and data["completed"] == 0
    data = await call(guarded, steps=[dict(tool="model_list")])
    assert data["invalid"] == 1


@run_async
async def test_auto_snapshot_failure_stops_removal(monkeypatch):
    from comsol_mcp.tools.common import app
    guarded = build_server(Settings(tool_profile="compact", snapshot_before_mutate=True))
    calls = []
    def fail(*args):
        calls.append("backup")
        raise ValueError("No free space")
    monkeypatch.setattr(app().models, "snapshot", fail)
    monkeypatch.setattr(app().models, "remove", lambda *args: calls.append("removed"))
    data = await call(guarded, steps=[dict(tool="model_remove")])
    assert data["tool"] == "model_snapshot" and calls == ["backup"]
