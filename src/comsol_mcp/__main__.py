"""CLI entry point: ``comsol-mcp`` / ``python -m comsol_mcp``."""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import __version__


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="comsol-mcp",
        description="Comprehensive MCP server for COMSOL Multiphysics.",
    )
    parser.add_argument("--transport", choices=["stdio", "http", "sse"], default="stdio",
                        help="MCP transport (default: stdio)")
    parser.add_argument("--host", default="127.0.0.1", help="HTTP host (default 127.0.0.1)")
    parser.add_argument("--http-port", type=int, default=8765, help="HTTP port (default 8765)")
    parser.add_argument("--settings", default=None, help="path to a JSON settings file")
    parser.add_argument("--workdir", default=None, help="workspace directory")
    parser.add_argument("--comsol-root", default=None, help="COMSOL installation root")
    parser.add_argument("--cores", type=int, default=None, help="solver cores (0 = all)")
    parser.add_argument("--server-port", type=int, default=None, help="COMSOL server port")
    parser.add_argument("--log-level", default=None, help="DEBUG | INFO | WARNING | ERROR")
    parser.add_argument("--check", action="store_true",
                        help="validate the environment, print a JSON report and exit")
    parser.add_argument("--version", action="version", version=f"comsol-mcp {__version__}")
    return parser


def _apply_overrides(args: argparse.Namespace) -> None:
    if args.comsol_root:
        os.environ["COMSOL_MCP_COMSOL_ROOT"] = args.comsol_root
    if args.workdir:
        os.environ["COMSOL_MCP_WORKDIR"] = args.workdir
    if args.cores is not None:
        os.environ["COMSOL_MCP_CORES"] = str(args.cores)
    if args.server_port is not None:
        os.environ["COMSOL_MCP_SERVER_PORT"] = str(args.server_port)
    if args.log_level:
        os.environ["COMSOL_MCP_LOG_LEVEL"] = args.log_level
    if args.settings:
        os.environ["COMSOL_MCP_CONFIG"] = args.settings


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    _apply_overrides(args)

    if args.check:
        from .config import load_settings
        from .server import build_server
        settings = load_settings()
        server = build_server(settings)
        try:

            from . import catalog
            report = {
                "ok": True,
                "version": __version__,
                "tool_count": len(server._tool_manager._tools),  # noqa: SLF001
                "tools": sorted(server._tool_manager._tools),  # noqa: SLF001
                "settings": {
                    "workdir": settings.workdir,
                    "artifact_root": settings.artifact_root,
                    "comsol_root": settings.comsol_root,
                    "log_file": settings.log_file,
                },
                "catalogs": catalog.summary(),
            }
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        except Exception as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            return 1

    if args.transport == "stdio":
        from .server import run_stdio
        run_stdio()
        return 0
    if args.transport == "http":
        from .server import run_http
        run_http(args.host, args.http_port)
        return 0
    parser.error(f"transport '{args.transport}' not implemented yet")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
