"""Live MCP smoke test: spawn the server over stdio and drive it through MCP.

Usage:  python tests/live/mcp_smoke.py [--full]
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def env():
    e = dict(os.environ)
    e["PYTHONPATH"] = str(SRC) + os.pathsep + e.get("PYTHONPATH", "")
    e["PYTHONIOENCODING"] = "utf-8"
    e["COMSOL_MCP_WORKDIR"] = str(ROOT / "comsol_workspace")
    e["COMSOL_MCP_AUTOSTART"] = "0"
    e["COMSOL_MCP_LOG_LEVEL"] = "INFO"
    return e


def parse_result(result) -> dict:
    """Extract JSON payload from CallToolResult."""
    texts = []
    for block in result.content:
        if getattr(block, "type", None) == "text":
            texts.append(block.text)
    raw = "\n".join(texts)
    try:
        return json.loads(raw)
    except Exception:
        return {"raw": raw, "is_error": getattr(result, "isError", None)}


async def main() -> int:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "comsol_mcp", "--transport", "stdio"],
        env=env(),
        cwd=str(ROOT),
    )
    failures = []
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            print("initialize:", init.server_info.name, init.server_info.version,
                  "protocol:", init.protocol_version)
            tools = await session.list_tools()
            names = [t.name for t in tools.tools]
            print(f"tools: {len(names)}")
            expect = {"session_start", "session_status", "model_create", "model_load",
                      "tree_children", "tree_set_property", "parameter_set",
                      "catalog_physics_interfaces", "java_eval"}
            missing = expect - set(names)
            if missing:
                failures.append(f"missing tools: {missing}")
            prefixes = ("session_", "model_", "tree_", "param", "geom_", "phys_",
                        "mat_", "mesh_", "study_", "result_", "plot_", "anim_",
                        "export_", "report_", "job_", "catalog_", "docs_", "library_",
                        "visual_", "multiphysics_")
            domains = {p: sum(1 for n in names if n.startswith(p)) for p in prefixes}
            empty = [p for p, c in domains.items() if c == 0]
            print("tool domains:", {k: v for k, v in domains.items() if v})
            if empty:
                print("note: domains without tools yet:", empty)
            if len(names) < 120:
                failures.append(f"expected >=120 tools, got {len(names)}")

            def call(name, args=None):
                return parse_result  # placeholder

            async def tc(name, args=None):
                t0 = time.time()
                res = await session.call_tool(name, args or {})
                data = parse_result(res)
                print(f"  {name}({json.dumps(args or {})[:80]}) -> "
                      f"{json.dumps(data, ensure_ascii=False)[:220]} [{time.time()-t0:.1f}s]")
                return data

            print("\n-- capabilities --")
            cap = await tc("comsol_capabilities")
            if not cap.get("ok"):
                failures.append("capabilities failed")
            print("catalog summary:", cap.get("catalogs"))

            print("\n-- catalogs --")
            phys = await tc("catalog_physics_interfaces", {"dimension": "3", "query": "heat"})
            if not phys.get("interfaces"):
                failures.append("physics catalog empty")
            feats = await tc("catalog_physics_features", {"interface": "HeatTransfer", "dimension": "3"})
            print("  HeatTransfer feature types:", len(feats.get("features", [])))
            geom = await tc("catalog_geometry_features", {"dimension": "3"})
            print("  geom types:", len(geom.get("features", [])))

            print("\n-- session --")
            st = await tc("session_status")
            if not st.get("connected"):
                start = await tc("session_start", {"cores": 2})
                if not start.get("connected"):
                    failures.append("session_start failed")
            st = await tc("session_status")
            print("  version:", st.get("version"), "modules:", len(st.get("modules") or []))

            print("\n-- model --")
            mc = await tc("model_create", {"name": "SmokeTest", "dimension": 3})
            if not mc.get("ok"):
                failures.append("model_create failed")
            await tc("parameter_set", {"values": {"L": "0.1[m]", "T0": "293.15[K]"}})
            await tc("parameter_list")
            await tc("tree_children", {"path": "parameters"})
            desc = await tc("model_describe")
            print("  model:", desc.get("name"), "components:", desc.get("components"))
            await tc("tree_dump", {"max_depth": 1})
            await tc("model_save", {"path": str(ROOT / "comsol_workspace" / "smoke_test.mph")})

    print("\nFAILURES:", failures if failures else "none")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
