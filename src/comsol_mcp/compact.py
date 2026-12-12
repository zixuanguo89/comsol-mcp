"""Small MCP surface backed by the same validated COMSOL operations."""
from collections import OrderedDict
import inspect
import json
from pathlib import Path
import threading
from typing import Any
from uuid import uuid4

from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel, ConfigDict, Field

from .tools.common import add_tool, dumps


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    show: bool = False


def expose(inner, settings):
    guide = Path(__file__).with_name("resources").joinpath("SKILL.md").read_text(encoding="utf8")
    guide = guide.split("---", 2)[-1].strip()
    outer = MCPServer(name=inner.name, version=inner.version, instructions=guide)
    registry = inner._tool_manager._tools

    def matches(name, patterns):
        return any(p.strip() and name.startswith(p.strip().rstrip("*")) for p in patterns)

    def allowed(name):
        return not matches(name, settings.tool_deny) and (
            not settings.tool_allow or matches(name, settings.tool_allow))

    operations = {}
    for name, tool in registry.items():
        if not allowed(name):
            continue
        if name.startswith("visual_view_"):
            add_tool(outer, tool.fn, name=name, description=tool.description.splitlines()[0])
        else:
            operations[name] = tool

    lock = threading.RLock()
    pages = OrderedDict()
    capacity = 16_000_000

    def shorten(data, limit):
        raw = dumps(data)
        if len(raw) <= limit:
            return data
        result = {"chars": len(raw), "preview": raw[:limit]}
        if len(raw) <= capacity:
            key = uuid4().hex
            with lock:
                while pages and (len(pages) >= 16 or sum(map(len, pages.values())) + len(raw) > capacity):
                    pages.popitem(last=False)
                pages[key] = raw
            result["page"] = key
        else:
            result["hint"] = "Too large to cache. Export data or narrow the query."
        return result

    def fetch_result(page: str, offset: int = 0, size: int = 3000) -> str:
        """Read cached JSON by character offset without rerunning a step."""
        with lock:
            raw = pages.get(page)
        if raw is None:
            return dumps({"ok": False, "code": "expired_or_unknown_page"})
        offset = max(0, offset)
        end = min(len(raw), offset + max(1, min(size, 12000)))
        return dumps({"ok": True, "text": raw[offset:end], "next": end if end < len(raw) else None})

    def discover(query: str = "", names: list[str] | None = None, detail: bool = False,
                 offset: int = 0, limit: int = 12) -> str:
        """Search operations by terms or get signatures for exact names. detail adds docs and schemas."""
        if not query.strip() and not names:
            return dumps({"groups": sorted({n.split("_")[0] for n in operations})})
        words = query.lower().split()
        hits = names or sorted(
            (n for n, t in operations.items() if all(w in (n + " " + t.description).lower() for w in words)),
            key=lambda n: (-sum(w in n for w in words), n))
        start = max(0, offset)
        selected = hits[start:start + min(25, max(1, limit))]
        items = {}
        for name in selected:
            t = operations.get(name)
            if not t:
                items[name] = "unavailable"
            elif detail:
                items[name] = {"doc": t.description, "schema": t.parameters}
            else:
                items[name] = str(inspect.signature(t.fn)) + " " + t.description.splitlines()[0][:115]
        return dumps({"total": len(hits), "items": shorten(items, 6000)})

    def run_steps(steps: list[Step], check_only: bool = False, max_chars: int = 2400) -> str:
        """Preflight 1-48 ordered calls. Return last and show=true results. Stop on first error, no rollback."""
        if not 1 <= len(steps) <= 48:
            return dumps({"ok": False, "error": "Expected 1 to 48 steps"})
        prepared = []
        snapshot = operations.get("model_snapshot")
        def needs_backup(name):
            return settings.snapshot_before_mutate and (
                name.endswith("_remove") or name in {"geom_delete_feature", "solution_clear"})

        for i, step in enumerate(steps, 1):
            try:
                t = operations.get(step.tool)
                if t is None:
                    raise ValueError("Unavailable operation. Use discover.")
                if needs_backup(step.tool) and not snapshot:
                    raise ValueError("Required model_snapshot operation is unavailable.")
                extra = step.args.keys() - t.parameters.get("properties", {}).keys()
                if extra:
                    raise ValueError(f"Unknown arguments: {sorted(extra)}")
                validated = t.fn_metadata.arg_model.model_validate(step.args)
                prepared.append((t.fn, {k: getattr(validated, k) for k in step.args}))
            except Exception as exc:
                return dumps({"ok": False, "completed": 0, "invalid": i, "tool": step.tool,
                              "error": str(exc)[:600]})
        if check_only:
            return dumps({"ok": True, "validated": len(steps), "completed": 0})
        shown = {}
        budget = min(12000, max(300, max_chars))
        with lock:
            for i, (fn, args) in enumerate(prepared, 1):
                step = steps[i-1]
                try:
                    if needs_backup(step.tool):
                        saved = json.loads(snapshot.fn(model=args.get("model")))
                        if not saved.get("ok"):
                            return dumps({"ok": False, "completed": i-1, "failed": i,
                                          "tool": "model_snapshot", "error": shorten(saved, 800),
                                          "results": shown})
                        shown[f"before_{i}"] = saved["snapshot"]
                    raw = fn(**args)
                    data = json.loads(raw) if isinstance(raw, str) else raw
                except Exception as exc:
                    data = {"ok": False, "error": str(exc)[:600]}
                if isinstance(data, dict) and (data.get("ok") is False or data.get("isError")):
                    error = shorten(data, 750)
                    if isinstance(error, dict) and "preview" in error:
                        for key in ("code", "error", "hint"):
                            if key in data:
                                error[key] = str(data[key])[:400]
                        if "error" in error:
                            error.pop("preview")
                    return dumps({"ok": False, "completed": i-1, "failed": i, "tool": step.tool,
                                  "error": error, "results": shown})
                if step.show or i == len(steps) or step.tool in (
                    "model_save", "model_snapshot", "study_solve_async"):
                    item = shorten(data, max(0, budget))
                    shown[str(i)] = item
                    budget -= len(dumps(item))
            return dumps({"ok": True, "completed": len(steps), "results": shown})

    for fn in (discover, run_steps, fetch_result):
        if not matches(fn.__name__, settings.tool_deny):
            add_tool(outer, fn)
    return outer
