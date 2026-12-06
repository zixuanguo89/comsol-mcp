"""Test MCP resources and the java_eval escape hatch through the MCP protocol."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def env() -> dict:
    e = dict(os.environ)
    e["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + e.get("PYTHONPATH", "")
    e["PYTHONIOENCODING"] = "utf-8"
    e["COMSOL_MCP_WORKDIR"] = str(ROOT / "comsol_workspace")
    e["COMSOL_MCP_AUTOSTART"] = "0"
    return e


def parse(result) -> dict:
    raw = "\n".join(b.text for b in result.content if getattr(b, "type", None) == "text")
    try:
        return json.loads(raw)
    except Exception:
        return {"raw": raw}


async def main() -> int:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    failures = []
    params = StdioServerParameters(command=sys.executable, args=["-m", "comsol_mcp"],
                                   env=env(), cwd=str(ROOT))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            res = await session.list_resources()
            uris = [str(r.uri) for r in res.resources]
            tmpl = await session.list_resource_templates()
            templates = [str(t.uri_template) for t in tmpl.resource_templates]
            print("resources:", uris)
            print("templates:", templates)
            if "comsol://status" not in uris:
                failures.append("comsol://status missing")
            for uri in uris:
                r = await session.read_resource(uri)
                texts = [c.text for c in r.contents if hasattr(c, "text")]
                data = json.loads(texts[0]) if texts else {}
                print(f"  read {uri}: keys={list(data)[:6]}")

            print("\n-- java_eval --")
            await session.call_tool("session_start", {"cores": 2})
            await session.call_tool("model_create", {"name": "JavaEvalTest", "dimension": 3})
            code = (
                "jm = model.java\n"
                "geom = jm.geom('geom1')\n"
                "blk = geom.create('blk1', 'Block')\n"
                "from com.comsol.model.util import ModelUtil\n"
                "blk.set('size', ['1','2','3'])\n"
                "geom.run()\n"
                "result = {'domains': geom.getNDomains(), 'boundaries': geom.getNBoundaries(),\n"
                "          'version': str(model.version())}"
            )
            r = await session.call_tool("java_eval", {"code": code})
            data = parse(r)
            print("java_eval:", data)
            if not data.get("ok"):
                failures.append(f"java_eval failed: {data}")
            else:
                result = data.get("result") or {}
                if result.get("domains") != 1 or result.get("boundaries") != 6:
                    failures.append(f"unexpected geometry result: {result}")

            # error path: bad code must return structured error
            r = await session.call_tool("java_eval", {"code": "raise ValueError('boom')"})
            data = parse(r)
            print("java_eval error path ok:", not data.get("ok"), data.get("error", "")[:80])
            if data.get("ok"):
                failures.append("java_eval error path did not fail")

            await session.call_tool("session_stop", {})

    print("\nRESULT:", "PASS" if not failures else f"FAIL {failures}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
