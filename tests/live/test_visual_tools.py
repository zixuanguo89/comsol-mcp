"""Test visual_view_image / visual_view_animation MCP image-content tools."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "comsol_workspace" / "visual_test"


def env() -> dict:
    e = dict(os.environ)
    e["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + e.get("PYTHONPATH", "")
    e["PYTHONIOENCODING"] = "utf-8"
    e["COMSOL_MCP_WORKDIR"] = str(ROOT / "comsol_workspace")
    e["COMSOL_MCP_AUTOSTART"] = "0"
    return e


def make_assets() -> tuple[Path, Path]:
    from PIL import Image, ImageDraw
    WORK.mkdir(parents=True, exist_ok=True)
    png = WORK / "test_plot.png"
    img = Image.new("RGB", (400, 300), (30, 60, 90))
    draw = ImageDraw.Draw(img)
    draw.rectangle([50, 50, 350, 250], outline=(255, 128, 0), width=4)
    draw.text((90, 140), "COMSOL MCP visual test", fill=(255, 255, 255))
    img.save(png)
    gif = WORK / "test_anim.gif"
    frames = []
    for i in range(10):
        frame = Image.new("RGB", (320, 240), (20 + i * 15, 40, 120 - i * 8))
        d = ImageDraw.Draw(frame)
        d.ellipse([40 + i * 20, 80, 120 + i * 20, 160], fill=(255, 200, 0))
        d.text((10, 10), f"frame {i}", fill=(255, 255, 255))
        frames.append(frame)
    frames[0].save(gif, save_all=True, append_images=frames[1:], duration=100, loop=0)
    return png, gif


async def main() -> int:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    png, gif = make_assets()
    failures = []
    params = StdioServerParameters(command=sys.executable, args=["-m", "comsol_mcp"],
                                   env=env(), cwd=str(ROOT))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = [t.name for t in (await session.list_tools()).tools]
            for name in ("visual_view_image", "visual_view_animation"):
                if name not in tools:
                    failures.append(f"{name} missing")
            print("tool count:", len(tools))

            r = await session.call_tool("visual_view_image", {"path": str(png), "max_width": 200})
            kinds = [b.type for b in r.content]
            print("view_image content types:", kinds)
            if "image" not in kinds:
                failures.append("visual_view_image did not return an image block")
            letters = [b for b in r.content if b.type == "image"]
            if letters:
                import base64
                from io import BytesIO
                from PIL import Image
                img = Image.open(BytesIO(base64.b64decode(letters[0].data)))
                print("  returned image:", img.size, letters[0].mime_type)
                if img.width > 200:
                    failures.append("max_width not applied")

            r = await session.call_tool("visual_view_animation", {"path": str(gif), "frames": 5})
            kinds = [b.type for b in r.content]
            n_images = kinds.count("image")
            summary = [b.text for b in r.content if b.type == "text"]
            print("view_animation content:", kinds)
            print("  summary:", summary[0] if summary else None)
            if n_images != 5:
                failures.append(f"expected 5 sampled frames, got {n_images}")
            data = json.loads(summary[0]) if summary else {}
            if data.get("frames") != 10:
                failures.append(f"frame count wrong: {data}")

    print("\nRESULT:", "PASS" if not failures else f"FAIL {failures}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
