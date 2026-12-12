"""Measure the serialized MCP tools/list payload without starting COMSOL."""
import asyncio
import json
import sys

from comsol_mcp.config import load_settings
from comsol_mcp.server import build_server


async def measure(profile):
    settings = load_settings()
    settings.tool_profile = profile
    server = build_server(settings)
    payload = await server.list_tools()
    tools = getattr(payload, 'tools', payload)
    data = [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools]
    encoded = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
    print(profile, len(data), "tools,", len(encoded), "schema bytes,",
          len(server.instructions.encode()), "instruction bytes")


if __name__ == "__main__":
    for mode in sys.argv[1:] or ["full", "minimal", "compact"]:
        asyncio.run(measure(mode))
