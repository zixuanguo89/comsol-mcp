"""Shared harness for COMSOL MCP end-to-end scenario tests (L3/L4).

Every scenario script starts its own MCP server over stdio (the server starts its
own private COMSOL session), then drives it exactly like an AI agent would: JSON
tool results are parsed, artifacts are validated with Pillow / csv, and timings
are recorded.  No direct Java/MPh access is used here - these tests validate the
*assembled product* through the public MCP tool surface.

Usage from a scenario script::

    from e2e_common import E2E, E2EFailure, WORK, check_png

    async def scenario(e: E2E) -> None:
        await e.connect()
        ...

    if __name__ == "__main__":
        raise SystemExit(E2E.main("e2e_heat", scenario))

Run from the repository root::

    python tests/live/e2e_heat.py
"""

from __future__ import annotations

import asyncio
import csv
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Awaitable

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
WORK = ROOT / "comsol_workspace" / "e2e"


# --------------------------------------------------------------------------
# server environment / JSON helpers
# --------------------------------------------------------------------------
def server_env(**overrides: Any) -> dict[str, str]:
    """Environment for a private MCP stdio server (own COMSOL session)."""
    e = dict(os.environ)
    e["PYTHONPATH"] = str(SRC) + os.pathsep + e.get("PYTHONPATH", "")
    e["PYTHONIOENCODING"] = "utf-8"
    e["COMSOL_MCP_WORKDIR"] = str(ROOT / "comsol_workspace")
    e["COMSOL_MCP_AUTOSTART"] = "0"
    e["COMSOL_MCP_LOG_LEVEL"] = "WARNING"
    for key, value in overrides.items():
        e[str(key)] = str(value)
    return e


def parse_result(result: Any) -> dict:
    """Extract the JSON payload from an MCP CallToolResult."""
    texts = [b.text for b in getattr(result, "content", []) if getattr(b, "type", None) == "text"]
    raw = "\n".join(texts)
    try:
        data = json.loads(raw)
        if isinstance(data, dict) and "ok" not in data:
            data["ok"] = True
        return data
    except Exception:
        return {"ok": False, "raw": raw[:4000],
                "is_error": getattr(result, "isError", None), "code": "non_json_result"}


def dig(data: Any, *path: Any, default: Any = None) -> Any:
    """Small nested lookup helper (dict keys / list indices)."""
    cur = data
    for key in path:
        try:
            if isinstance(key, int):
                cur = cur[key]
            elif isinstance(cur, dict):
                cur = cur[key]
            else:
                cur = getattr(cur, key)
        except Exception:
            return default
    return cur


def to_float(value: Any, default: float | None = None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def field_value(payload: dict, index: int = 0, sol: int = 0) -> float | None:
    """First solution value of expression ``index`` in a result field payload."""
    exprs = payload.get("expressions") or []
    if index >= len(exprs):
        return None
    sols = exprs[index].get("solutions") or []
    if sol < len(sols):
        sol_data = sols[sol]
        values = sol_data.get("values") or []
        if len(values) == 1:
            return to_float(values[0])
        return to_float(sol_data.get("mean"))
    return None


def scalar_value(payload: dict, key: str = "value") -> float | None:
    """Extract a scalar from a scalar_payload-style result."""
    if key in payload:
        return to_float(payload[key])
    return to_float(dig(payload, "rows", 0, 0))


class E2EFailure(RuntimeError):
    """Raised when a required tool call fails; aborts the scenario with a verdict."""


# --------------------------------------------------------------------------
# artifact validators
# --------------------------------------------------------------------------
def _register(e: "E2E", label: str, path: str | os.PathLike, **info: Any) -> Path:
    p = Path(path)
    e.artifacts[label] = {"path": str(p), **info}
    return p


def check_file(e: "E2E", label: str, path: str | os.PathLike, min_size: int = 1) -> Path | None:
    p = Path(path)
    if not p.is_file():
        e.check(label, False, f"missing file: {path}")
        return None
    size = p.stat().st_size
    ok = size >= min_size
    e.check(label, ok, f"{p.name}: {size} bytes")
    if ok:
        _register(e, label, p, size=size)
        return p
    return None


def check_png(e: "E2E", label: str, path: str | os.PathLike,
              width: int | None = None, height: int | None = None,
              min_size: int = 1000) -> Path | None:
    p = Path(path)
    if not p.is_file():
        e.check(label, False, f"missing PNG: {path}")
        return None
    try:
        from PIL import Image
        with Image.open(p) as im:
            im.load()
            w, h = im.size
            fmt = im.format
        size = p.stat().st_size
        ok = size >= min_size and w > 0 and h > 0
        if width is not None:
            ok = ok and w == width
        if height is not None:
            ok = ok and h == height
        e.check(label, ok, f"{p.name}: {size} bytes {w}x{h} {fmt}")
        if ok:
            _register(e, label, p, size=size, width=w, height=h, format=fmt)
            return p
    except Exception as exc:  # pragma: no cover - defensive
        e.check(label, False, f"Pillow could not open {p}: {exc}")
    return None


def check_gif(e: "E2E", label: str, path: str | os.PathLike,
              min_frames: int = 5, min_size: int = 2000) -> dict | None:
    p = Path(path)
    if not p.is_file():
        e.check(label, False, f"missing GIF: {path}")
        return None
    try:
        from PIL import Image
        with Image.open(p) as im:
            frames = int(getattr(im, "n_frames", 1))
            w, h = im.size
            duration = 0.0
            try:
                for i in range(frames):
                    im.seek(i)
                    duration += float(im.info.get("duration") or 0) / 1000.0
            except Exception:
                duration = 0.0
        size = p.stat().st_size
        ok = frames >= min_frames and size >= min_size and w > 0 and h > 0
        info = {"path": str(p), "size": size, "frames": frames, "width": w,
                "height": h, "duration_s": round(duration, 3)}
        e.check(label, ok, f"{p.name}: {size} bytes {w}x{h} frames={frames} "
                           f"duration={duration:.2f}s")
        if ok:
            _register(e, label, p, **{k: v for k, v in info.items() if k != "path"})
            return info
    except Exception as exc:
        e.check(label, False, f"Pillow could not open GIF {p}: {exc}")
    return None


def check_mp4(e: "E2E", label: str, path: str | os.PathLike, min_size: int = 5000) -> Path | None:
    p = Path(path)
    if not p.is_file():
        e.check(label, False, f"missing MP4: {path}")
        return None
    size = p.stat().st_size
    header = b""
    try:
        with p.open("rb") as fh:
            header = fh.read(12)
    except Exception:
        pass
    ok = size >= min_size and (b"ftyp" in header)
    e.check(label, ok, f"{p.name}: {size} bytes header={header[:8]!r}")
    if ok:
        _register(e, label, p, size=size)
        return p
    return None


def read_csv_rows(path: str | os.PathLike) -> list[list[str]]:
    """Parse a COMSOL CSV export (skips '%' comment lines)."""
    rows: list[list[str]] = []
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("%"):
                continue
            rows.append(next(csv.reader([line])))
    return rows


def check_csv(e: "E2E", label: str, path: str | os.PathLike,
              min_rows: int = 1) -> list[list[str]] | None:
    p = Path(path)
    if not p.is_file():
        e.check(label, False, f"missing CSV: {path}")
        return None
    try:
        rows = read_csv_rows(p)
        numeric = 0
        for row in rows:
            for cell in row:
                try:
                    float(cell)
                    numeric += 1
                    break
                except ValueError:
                    continue
        ok = len(rows) >= min_rows and numeric >= min_rows
        header = rows[0] if rows else []
        e.check(label, ok, f"{p.name}: {len(rows)} data rows, {len(header)} cols, "
                           f"{numeric} numeric rows, header={header[:6]}")
        if ok:
            _register(e, label, p, size=p.stat().st_size, rows=len(rows), cols=len(header))
            return rows
    except Exception as exc:
        e.check(label, False, f"CSV parse failed: {exc}")
    return None


# --------------------------------------------------------------------------
# the MCP client driver
# --------------------------------------------------------------------------
class E2E:
    """One MCP server connection + PASS/FAIL bookkeeping."""

    def __init__(self, session: Any, name: str, tool_count: int = 0):
        self.session = session
        self.name = name
        self.tool_count = tool_count
        self.t0 = time.time()
        self.checks: list[tuple[str, bool, str]] = []
        self.failures: list[tuple[str, str]] = []
        self.artifacts: dict[str, dict] = {}
        self.started = False
        self._call_log: list[dict] = []

    # -- tool calls ------------------------------------------------------
    async def call(self, tool: str, args: dict | None = None,
                   required: bool = True, quiet: bool = False) -> dict:
        t0 = time.time()
        try:
            res = await self.session.call_tool(tool, args or {})
            data = parse_result(res)
        except Exception as exc:
            data = {"ok": False, "error": f"protocol error: {exc}", "code": "protocol"}
        elapsed = time.time() - t0
        self._call_log.append({"tool": tool, "seconds": round(elapsed, 3),
                               "ok": bool(data.get("ok"))})
        if not quiet:
            summary = json.dumps(data, ensure_ascii=False)
            if len(summary) > 360:
                summary = summary[:360] + "..."
            print(f"  [{'OK ' if data.get('ok') else 'ERR'}] {tool} ({elapsed:5.2f}s) {summary}")
        if not data.get("ok") and required:
            self.check(f"{tool} required call", False,
                       str(data.get("error") or data.get("code") or "ok=false"))
            detail = data.get("error") or json.dumps(data, ensure_ascii=False)[:600]
            raise E2EFailure(f"{tool} failed: {detail}")
        return data

    async def connect(self, cores: int = 2) -> dict:
        """Start a private COMSOL session (mirrors what an agent must do)."""
        st = await self.call("session_status", quiet=True)
        if not st.get("connected"):
            t0 = time.time()
            data = await self.call("session_start", {"cores": cores})
            self.started = True
            print(f"  [..] COMSOL session start took {time.time() - t0:.1f}s")
            self.check("session_start", bool(data.get("connected")), 
                       f"version={data.get('version')}")
        st = await self.call("session_status", quiet=True)
        modules = st.get("modules") or []
        self.check("session connected", bool(st.get("connected")),
                   f"version={st.get('version')} modules={len(modules)}")
        self.check("licensed modules >= 20", len(modules) >= 20, f"count={len(modules)}")
        return st

    async def check_tools(self, min_count: int = 260) -> dict:
        names = await self.tool_names()
        self.check("tool registry size", len(names) >= min_count,
                   f"{len(names)} tools (expected >= {min_count})")
        domains: dict[str, int] = {}
        for name in names:
            prefix = name.split("_", 1)[0] + "_"
            domains[prefix] = domains.get(prefix, 0) + 1
        print(f"  [..] registry by domain: {dict(sorted(domains.items()))}")
        return domains

    async def tool_names(self) -> list[str]:
        tools = await self.session.list_tools()
        return [t.name for t in tools.tools]

    async def wait_job(self, job_id: str, timeout_s: float = 180.0,
                       poll_s: float = 1.0) -> dict:
        deadline = time.time() + timeout_s
        last: dict = {}
        while time.time() < deadline:
            last = await self.call("job_status", {"job_id": job_id, "include_result": True},
                                   quiet=True)
            status = last.get("status")
            if status in {"success", "error", "cancelled"}:
                print(f"  [..] job {job_id} finished status={status} "
                      f"after {timeout_s - (deadline - time.time()):.1f}s")
                return last
            await asyncio.sleep(poll_s)
        self.check(f"job {job_id} finished in time", False, f"last status={last.get('status')}")
        return last

    # -- bookkeeping -----------------------------------------------------
    def check(self, label: str, ok: bool, detail: str = "") -> bool:
        ok = bool(ok)
        self.checks.append((label, ok, str(detail)))
        if not ok:
            self.failures.append((label, str(detail)))
        print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f"  ({detail})" if detail else ""))
        return ok

    def finish(self) -> int:
        dt = time.time() - self.t0
        total = len(self.checks)
        passed = total - len(self.failures)
        print("\n" + "=" * 72)
        print(f"[{self.name}] checks: {total}  passed: {passed}  failed: {len(self.failures)}  "
              f"wall: {dt:.1f}s  MCP tools: {self.tool_count}")
        if self.failures:
            print("FAILURES:")
            for label, detail in self.failures:
                print(f"  - {label} :: {detail}")
        if self.artifacts:
            print("ARTIFACTS:")
            for label, info in self.artifacts.items():
                print(f"  {label}: {json.dumps(info, ensure_ascii=False)}")
        calls = len(self._call_log)
        if calls:
            secs = sorted(c["seconds"] for c in self._call_log)
            print(f"tool calls: {calls}  total tool time: {sum(secs):.1f}s  "
                  f"median: {secs[len(secs)//2]:.3f}s  slowest: {secs[-1]:.1f}s")
        verdict = "PASS" if not self.failures else "FAIL"
        print(f"RESULT: {verdict}")
        return 0 if not self.failures else 1

    # -- driver ----------------------------------------------------------
    @classmethod
    async def _run(cls, name: str,
                   scenario: Callable[["E2E"], Awaitable[None]]) -> int:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        WORK.mkdir(parents=True, exist_ok=True)
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "comsol_mcp", "--transport", "stdio"],
            env=server_env(),
            cwd=str(ROOT),
        )
        print(f"[{name}] starting private MCP server + COMSOL session ...")
        t0 = time.time()
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                tools = await session.list_tools()
                print(f"[{name}] MCP server {init.server_info.name} "
                      f"v{init.server_info.version} up in {time.time() - t0:.1f}s; "
                      f"{len(tools.tools)} tools")
                e = cls(session, name, tool_count=len(tools.tools))
                try:
                    await scenario(e)
                except E2EFailure as exc:
                    print(f"  [!!] scenario aborted: {exc}")
                except Exception as exc:  # noqa: BLE001 - QA must record any crash
                    import traceback
                    traceback.print_exc()
                    e.check("no unhandled scenario exception", False, repr(exc))
                finally:
                    # always shut the private COMSOL server down (no orphan processes)
                    try:
                        await asyncio.wait_for(e.call("session_stop", quiet=True), timeout=60)
                        print("  [..] private COMSOL session stopped")
                    except Exception as exc:  # noqa: BLE001
                        print(f"  [..] session_stop failed (non-fatal): {exc}")
        return e.finish()

    @classmethod
    def main(cls, name: str, scenario: Callable[["E2E"], Awaitable[None]]) -> int:
        try:
            return asyncio.run(cls._run(name, scenario))
        except KeyboardInterrupt:
            return 130


# --------------------------------------------------------------------------
# small shared scenario fragments
# --------------------------------------------------------------------------
async def pick_boundary(e: E2E, axis: str, value: float, tol: float = 1e-6,
                        entity_dim: int = 2) -> int | None:
    """Return the boundary id whose bbox lies on a coordinate plane (3D: dim 2, 2D: dim 1)."""
    filt: list[Any] = [None, None, None, None, None, None]
    idx = {"x": (0, 1), "y": (2, 3), "z": (4, 5)}[axis]
    filt[idx[0]] = value
    filt[idx[1]] = value
    data = await e.call("geom_entity_info",
                        {"entity_dim": entity_dim, "filter_bbox": filt,
                         "condition": "inside", "tol": tol}, quiet=True)
    items = data.get("entities") or data.get("items") or []
    ids = []
    for item in items:
        if isinstance(item, dict):
            for key in ("id", "entity", "number", "index"):
                if key in item:
                    ids.append(int(item[key]))
                    break
            else:
                ids.append(None)
        else:
            ids.append(int(item))
    ids = [i for i in ids if i is not None]
    print(f"  [..] fetched boundary on {axis}={value}: ids={ids} (payload keys="
          f"{sorted(data.keys())})")
    if len(ids) != 1:
        return None
    return ids[0]


async def save_and_reload(e: E2E, path: Path, model_name: str | None = None) -> None:
    """model_save -> model_create(other) -> model_load round-trip."""
    saved = await e.call("model_save", {"path": str(path)})
    p = check_file(e, "model_save .mph", saved.get("path") or path, min_size=100_000)
    if p is None:
        return
    await e.call("model_create", {"name": "E2E_TempModel", "dimension": 3})
    loaded = await e.call("model_load", {"path": str(p), "name": model_name})
    names = [str(m) for m in (dig(loaded, "models", default=[]) or [])]
    desc = await e.call("model_describe", {"model": model_name or p.stem}, quiet=True)
    e.check("model_load round-trip", bool(loaded.get("ok")) and
            bool(desc.get("name") or desc.get("components")),
            f"models={names} described={desc.get('name')}")
