#!/usr/bin/env python3
"""Generate ``docs/TOOL_REFERENCE.md`` (and a machine-readable JSON) from the
live MCP tool registry.

The reference is produced by importing :func:`comsol_mcp.server.build_server`,
which imports and registers every tool module exactly like the real server does.
No COMSOL installation, license or session is required: nothing in this script
connects to COMSOL (the first COMSOL call only happens when a tool is invoked).

Usage::

    python scripts/gen_tool_reference.py                 # write both outputs
    python scripts/gen_tool_reference.py --md-only       # only the Markdown
    python scripts/gen_tool_reference.py --out /tmp/ref.md --json-out /tmp/ref.json
    python scripts/gen_tool_reference.py --check         # print stats, write nothing

Exit codes: 0 = success, 1 = the tool registry could not be built.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
DEFAULT_MD = ROOT / "docs" / "TOOL_REFERENCE.md"
DEFAULT_JSON = ROOT / "docs" / "tool_reference.json"

#: Ordered domain groups used by the reference document. The first prefix
#: that matches a tool name wins; exact tool names are listed separately.
DOMAINS: list[tuple[str, str, tuple[str, ...], tuple[str, ...]]] = [
    ("会话与模型 Session & model", "session_", ("session_", "model_"),
     ("comsol_capabilities", "health_check", "server_info")),
    ("参数、变量、函数与选择 Parameters & selections", "parameters_",
     ("parameter_", "variable_", "function_", "selection_"), ()),
    ("几何 Geometry", "geometry", ("geom_",), ()),
    ("材料 Materials", "materials", ("mat_",), ()),
    ("物理场 Physics", "physics", ("phys_",), ()),
    ("多物理场 Multiphysics", "multiphysics", ("multiphysics_",), ()),
    ("网格 Mesh", "mesh", ("mesh_",), ()),
    ("求解 Study & solver", "study", ("study_", "solver_", "solution_"), ()),
    ("结果 Results", "results", ("result_", "dataset_", "table_"), ()),
    ("绘图与可视化 Plots & visualization", "plots", ("plot_", "visual_"), ()),
    ("动画与媒体 Animation & media", "animation", ("anim_", "media_"), ()),
    ("导出 Export", "export", ("export_",), ()),
    ("报告 Report", "report", ("report_",), ()),
    ("知识库 Knowledge", "knowledge", ("docs_",), ()),
    ("模型库 Model library", "library", ("library_",), ()),
    ("通用模型树 Model tree", "tree", ("tree_",), ()),
    ("后台任务 Jobs", "jobs", ("job_",), ()),
    ("类型目录 Type catalogs", "catalogs", ("catalog_",), ()),
    ("原生 Java 通道 Escape hatch", "java_eval", ("java_",), ()),
]

FALLBACK_DOMAIN = ("其他 Other", "other", (), ())

MAX_SUMMARY = 190
MAX_PARAMS = 14


def prepare_import_path() -> None:
    """Make ``import comsol_mcp`` work from a source checkout, no install needed."""
    os.environ.setdefault("COMSOL_MCP_WORKDIR", str(ROOT / "comsol_workspace"))
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    src = str(SRC)
    if src not in sys.path:
        sys.path.insert(0, src)


def domain_of(name: str) -> str:
    """Return the stable id of the domain group that owns *name*."""
    for _title, domain_id, prefixes, exact in DOMAINS:
        if name in exact or name.startswith(prefixes):
            return domain_id
    return FALLBACK_DOMAIN[1]


def collect_tools() -> dict[str, dict[str, Any]]:
    """Build the server and return ``{tool_name: {...}}`` for every registered tool."""
    prepare_import_path()
    from comsol_mcp.server import build_server  # noqa: PLC0415 - after sys.path setup

    server = build_server()
    # MCPServer keeps the JSON-Schema tool objects in its tool manager.
    registry = getattr(server, "_tool_manager", None)
    raw = getattr(registry, "_tools", None)
    if not isinstance(raw, dict) or not raw:
        raise RuntimeError("could not introspect the MCP tool registry")
    tools: dict[str, dict[str, Any]] = {}
    for name in sorted(raw):
        tool = raw[name]
        tools[name] = {
            "name": name,
            "title": getattr(tool, "title", None),
            "description": getattr(tool, "description", "") or "",
            "parameters": getattr(tool, "parameters", None) or {},
            "output_schema": getattr(tool, "output_schema", None),
            "domain": domain_of(name),
        }
    return tools


def _first_paragraph(text: str) -> str:
    """Return the first docstring paragraph on one line."""
    text = (text or "").strip()
    if not text:
        return ""
    for block in text.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        # A docstring that starts directly with "Args:" has no summary line.
        if block.startswith(("Args:", "Returns:", "Example:")):
            continue
        return " ".join(block.split())
    return ""


def _json_type(schema: dict[str, Any]) -> str:
    """Render a compact JSON-Schema type such as ``str``, ``int|None``, ``list[str]``."""
    if not isinstance(schema, dict):
        return "any"
    if "anyOf" in schema and isinstance(schema["anyOf"], list):
        parts = []
        for option in schema["anyOf"]:
            part = _json_type(option)
            if part not in parts:
                parts.append(part)
        return "|".join(parts)
    if "const" in schema:
        return f"const:{schema['const']}"
    if "enum" in schema and isinstance(schema["enum"], list):
        return "enum(" + ", ".join(str(v) for v in schema["enum"]) + ")"
    kind = schema.get("type")
    if kind == "array":
        return f"list[{_json_type(schema.get('items') or {})}]"
    if kind == "object":
        if schema.get("additionalProperties") in (True, {}):
            return "dict"
        return "object"
    if kind is None and "properties" in schema:
        return "object"
    return {"string": "str", "integer": "int", "number": "float",
            "boolean": "bool", "null": "None"}.get(kind, kind or "any")


def _format_default(value: Any) -> str:
    if value is None:
        return "None"
    if isinstance(value, str):
        shown = value if len(value) <= 32 else value[:29] + "..."
        return json.dumps(shown, ensure_ascii=False)
    if isinstance(value, (list, dict)):
        text = json.dumps(value, ensure_ascii=False)
        return text if len(text) <= 40 else text[:37] + "..."
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _format_parameters(schema: dict[str, Any], *, limit: int = MAX_PARAMS) -> str:
    """Render the property list of a tool input schema compactly."""
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict) or not props:
        return "—"
    required = set(schema.get("required") or [])
    chunks: list[str] = []
    for name, prop in props.items():
        prop = prop if isinstance(prop, dict) else {}
        text = f"`{name}{'*' if name in required else ''}: {_json_type(prop)}`"
        if "default" in prop:
            text += f"={_format_default(prop['default'])}"
        if isinstance(prop.get("enum"), list):
            text += " " + "{" + ", ".join(str(v) for v in prop["enum"][:6]) + "}"
        chunks.append(text)
    shown = chunks[:limit]
    if len(chunks) > limit:
        shown.append(f"… (+{len(chunks) - limit})")
    return " ".join(shown)


def _escape_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def generate_markdown(tools: dict[str, dict[str, Any]], *, generated_at: str | None = None) -> str:
    """Render the full ``TOOL_REFERENCE.md`` document."""
    generated_at = generated_at or datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
    by_domain: dict[str, list[str]] = {}
    for name, info in tools.items():
        by_domain.setdefault(info["domain"], []).append(name)
    titles = {d[1]: d[0] for d in DOMAINS}
    titles[FALLBACK_DOMAIN[1]] = FALLBACK_DOMAIN[0]
    ordered_domains = [d[1] for d in DOMAINS]
    if FALLBACK_DOMAIN[1] in by_domain:
        ordered_domains.append(FALLBACK_DOMAIN[1])

    lines: list[str] = []
    lines.append("# COMSOL MCP 工具参考 / Tool Reference")
    lines.append("")
    lines.append(f"> 自动生成 / generated: {generated_at}")
    lines.append(f"> 工具总数 / total tools: **{len(tools)}**")
    lines.append("> 生成器 / generator: `python scripts/gen_tool_reference.py`")
    lines.append("> 机器可读 / JSON: [`tool_reference.json`](tool_reference.json)")
    lines.append("")
    lines.append("所有工具均为同步调用，返回紧凑 JSON 字符串（`ok:true/false`，"
                 "耗时 `elapsed_ms`）。参数名后带 `*` 为必填；`None` 表示可省略。")
    lines.append("")
    lines.append("All tools are synchronous and return a compact JSON string "
                 "(`ok: true/false` plus `elapsed_ms`). `*` marks a required argument.")
    lines.append("")
    lines.append("**用法 / Usage**：每个工具对应一次 MCP `tools/call`。在 DSH / Claude 等"
                 "客户端中工具名带服务器前缀，例如 `mcp__comsol__geom_primitive`；"
                 "参数按下方“主要参数”传入。成功返回 `{\"ok\": true, ...}`，"
                 "失败返回 `{\"ok\": false, \"code\": ..., \"message\": ..., \"hint\": ...}`"
                 "——把 `hint` 当作下一步提示。典型调用：")
    lines.append("")
    lines.append("```json")
    lines.append('{"name": "geom_primitive", "arguments": {"kind": "Block", '
                 '"size": ["0.1", "0.05", "0.02"], "tag": "blk1"}}')
    lines.append("```")
    lines.append("")
    lines.append("Tip: call `comsol_capabilities` first, and `docs_workflow(goal=...)` "
                 "when unsure about a modelling sequence.")
    lines.append("")

    # domain overview table
    lines.append("## 领域总览 / Domains")
    lines.append("")
    lines.append("| # | 领域 / Domain | 工具数 / Tools | 代表工具 / Examples |")
    lines.append("|---|---|---:|---|")
    for index, domain_id in enumerate(ordered_domains, start=1):
        names = by_domain.get(domain_id)
        if not names:
            continue
        examples = ", ".join(f"`{n}`" for n in names[:4])
        if len(names) > 4:
            examples += " …"
        lines.append(f"| {index} | {titles[domain_id]} | {len(names)} | {examples} |")
    lines.append("")

    # per-domain tables
    for index, domain_id in enumerate(ordered_domains, start=1):
        names = sorted(by_domain.get(domain_id) or [])
        if not names:
            continue
        lines.append(f"## {index}. {titles[domain_id]}")
        lines.append("")
        lines.append(f"共 {len(names)} 个工具 / {len(names)} tools.")
        lines.append("")
        lines.append("| 工具 / Tool | 说明 / Summary | 主要参数 / Parameters |")
        lines.append("|---|---|---|")
        for name in names:
            info = tools[name]
            summary = _escape_cell(_first_paragraph(info["description"]))
            if len(summary) > MAX_SUMMARY:
                summary = summary[: MAX_SUMMARY - 3].rstrip() + "..."
            if not summary:
                summary = "—"
            params = _escape_cell(_format_parameters(info["parameters"]))
            lines.append(f"| `{name}` | {summary} | {params} |")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("完整 JSON Schema（含 `output_schema`）：[`tool_reference.json`](tool_reference.json)。"
                 "  ")
    lines.append("Full JSON Schemas (including `output_schema`): "
                 "[`tool_reference.json`](tool_reference.json).")
    lines.append("")
    return "\n".join(lines) + "\n"


def generate_json(tools: dict[str, dict[str, Any]], *, generated_at: str | None = None) -> dict[str, Any]:
    """Render the machine-readable tool reference payload."""
    generated_at = generated_at or datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
    domains: dict[str, dict[str, Any]] = {}
    for _title, domain_id, _prefixes, _exact in DOMAINS:
        domains[domain_id] = {"id": domain_id, "title": _title, "tools": []}
    domains[FALLBACK_DOMAIN[1]] = {"id": FALLBACK_DOMAIN[1], "title": FALLBACK_DOMAIN[0],
                                   "tools": []}
    for name, info in tools.items():
        domains.setdefault(info["domain"], {"id": info["domain"], "title": info["domain"],
                                            "tools": []})["tools"].append(name)
    for entry in domains.values():
        entry["tools"].sort()
        entry["count"] = len(entry["tools"])
    return {
        "generated_at": generated_at,
        "generator": "scripts/gen_tool_reference.py",
        "server": "comsol-mcp",
        "tool_count": len(tools),
        "domains": [d for d in domains.values() if d["count"]],
        "tools": tools,
    }


def write_outputs(md_path: Path, json_path: Path | None, *, md_only: bool) -> dict[str, Any]:
    tools = collect_tools()
    generated_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
    markdown = generate_markdown(tools, generated_at=generated_at)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(markdown, encoding="utf-8", newline="\n")
    if not md_only and json_path is not None:
        payload = generate_json(tools, generated_at=generated_at)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n",
                             encoding="utf-8", newline="\n")
    return {"tool_count": len(tools), "markdown": str(md_path),
            "json": None if (md_only or json_path is None) else str(json_path),
            "markdown_bytes": len(markdown.encode("utf-8"))}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the COMSOL MCP tool reference")
    parser.add_argument("--out", default=str(DEFAULT_MD), help="Markdown output path")
    parser.add_argument("--json-out", default=str(DEFAULT_JSON), help="JSON output path")
    parser.add_argument("--md-only", action="store_true", help="do not write the JSON file")
    parser.add_argument("--check", action="store_true",
                        help="only build the registry and print stats")
    args = parser.parse_args(argv)
    try:
        if args.check:
            tools = collect_tools()
            domains: dict[str, int] = {}
            for info in tools.values():
                domains[info["domain"]] = domains.get(info["domain"], 0) + 1
            print(json.dumps({"ok": True, "tool_count": len(tools), "domains": domains},
                             ensure_ascii=False, indent=2))
            return 0
        result = write_outputs(Path(args.out), Path(args.json_out), md_only=args.md_only)
        print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                         ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
