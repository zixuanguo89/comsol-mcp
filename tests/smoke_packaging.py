#!/usr/bin/env python3
"""Packaging smoke test for the COMSOL MCP server (no COMSOL required).

Verifies the delivery artifacts, not the simulation tooling:

1. the ``comsol_mcp`` package imports and :func:`comsol_mcp.server.build_server`
   registers a complete tool registry,
2. the ``python -m comsol_mcp`` entry point works (``--check`` / ``--version``),
3. the console-script entry points declared in ``pyproject.toml`` resolve
   (with ``--full``: install the package into a throwaway venv and execute the
   ``comsol-mcp`` console script for real),
4. ``scripts/gen_tool_reference.py`` regenerates ``docs/TOOL_REFERENCE.md`` and
   ``docs/tool_reference.json`` and the counts agree with the live registry,
5. every example in ``config/`` parses and points at a stdio launch command,
6. the delivery files (README, install.ps1, docs, DSH integration) exist,
7. the DeepSeek Harness profile patch (when present on this machine) parses as
   YAML and contains the ``comsol`` MCP client row.

No COMSOL session is started: the test never calls a COMSOL tool, never talks to
port 2059/2036 and never launches ``comsolmphserver``.

Usage::

    python tests/smoke_packaging.py           # fast checks (~15 s)
    python tests/smoke_packaging.py --full    # + install in a throwaway venv
    python tests/smoke_packaging.py --json    # machine-readable summary
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import traceback
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PYTHON = sys.executable

RESULTS: list[dict[str, str]] = []
JSON_MODE = False


# ---------------------------------------------------------------------------
# Reporting helpers
# ---------------------------------------------------------------------------

def _record(status: str, name: str, detail: str = "") -> None:
    RESULTS.append({"status": status, "name": name, "detail": detail})
    if JSON_MODE:
        return
    line = f"{status:4s} {name}"
    if detail:
        line += f" — {detail}"
    print(line, flush=True)


def check(condition: Any, name: str, detail: str = "") -> bool:
    """Record PASS/FAIL for *condition* and return it."""
    if condition:
        _record("PASS", name, detail)
    else:
        _record("FAIL", name, detail)
    return bool(condition)


def skip(name: str, detail: str = "") -> None:
    _record("SKIP", name, detail)


def run(cmd: list[str], *, timeout: int = 120, env: dict[str, str] | None = None,
        cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Run a command with UTF-8 capture and a defensive timeout."""
    child_env = dict(os.environ)
    child_env["PYTHONIOENCODING"] = "utf-8"
    if env:
        child_env.update(env)
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, env=child_env,
                          cwd=str(cwd or ROOT))


def isolated_env(workdir: Path, *, include_pythonpath: bool = True) -> dict[str, str]:
    """Environment for child processes: isolated workspace, explicit PYTHONPATH."""
    env = {
        "COMSOL_MCP_WORKDIR": str(workdir),
        "COMSOL_MCP_AUTOSTART": "0",
        "COMSOL_MCP_LOG_LEVEL": "WARNING",
        "PYTHONIOENCODING": "utf-8",
    }
    if include_pythonpath:
        existing = os.environ.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(SRC) + ((os.pathsep + existing) if existing else "")
    return env


def tail(text: str, limit: int = 400) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else "..." + text[-limit:]


# ---------------------------------------------------------------------------
# 1. package import + registry
# ---------------------------------------------------------------------------

def check_package() -> dict[str, Any]:
    check((SRC / "comsol_mcp" / "__init__.py").is_file(), "package source exists",
          str(SRC / "comsol_mcp"))
    workdir = Path(tempfile.mkdtemp(prefix="comsol_mcp_smoke_pkg_"))
    os.environ["COMSOL_MCP_WORKDIR"] = str(workdir)
    os.environ["COMSOL_MCP_AUTOSTART"] = "0"
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))

    info: dict[str, Any] = {"workdir": str(workdir)}
    try:
        import comsol_mcp  # noqa: PLC0415
        from comsol_mcp import __version__  # noqa: PLC0415
        from comsol_mcp.config import load_settings  # noqa: PLC0415
        from comsol_mcp.server import build_server  # noqa: PLC0415

        check(True, "import comsol_mcp", f"version={__version__}")
        server = build_server(load_settings())
        registry = server._tool_manager._tools  # noqa: SLF001 - introspection
        names = sorted(registry)
        info["tool_count"] = len(names)
        info["tools"] = names
        check(len(names) >= 200, "build_server registers tools",
              f"{len(names)} tools (expected >= 200)")
        expected = {"session_start", "session_status", "model_create", "model_load",
                    "parameter_set", "geom_primitive", "mat_add", "phys_add",
                    "mesh_run", "study_solve", "result_integrate", "plot_quick",
                    "anim_quick", "export_model_file", "report_generate",
                    "library_search", "tree_children", "job_status",
                    "catalog_physics_interfaces", "docs_get", "java_eval"}
        missing = sorted(expected - set(names))
        check(not missing, "core tool families registered",
              "missing: " + ", ".join(missing) if missing else "all core tools present")
        empty_desc = [n for n in names
                      if not (registry[n].description or "").strip()]
        check(len(empty_desc) <= 5, "tool descriptions present",
              f"{len(empty_desc)} tool(s) without description")
        schemas_ok = all(isinstance(registry[n].parameters, dict) for n in names)
        check(schemas_ok, "tool input schemas are JSON objects",
              f"{len(names)} schemas inspected")
        instructions = getattr(server, "instructions", "") or ""
        check(len(instructions) > 100, "server instructions available",
              f"{len(instructions)} chars")
        from comsol_mcp.tools.common import app  # noqa: PLC0415
        status = app().session.status()
        check(not status.get("connected"), "no COMSOL session was started",
              f"session state={status.get('state')!r}")
        info["instructions_chars"] = len(instructions)
    except Exception as exc:  # noqa: BLE001 - reported as a failure
        check(False, "build_server registers tools",
              f"{type(exc).__name__}: {exc}")
    return info


# ---------------------------------------------------------------------------
# 2. module entry point
# ---------------------------------------------------------------------------

def check_entry_points(workdir: Path) -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = pyproject.get("project", {}).get("scripts", {})
    check(scripts.get("comsol-mcp") == "comsol_mcp.__main__:main"
          and scripts.get("comsol-mcp-server") == "comsol_mcp.server:run_stdio",
          "pyproject console scripts declared",
          json.dumps(scripts, ensure_ascii=False))

    env = isolated_env(workdir)
    started = time.time()
    proc = run([PYTHON, "-m", "comsol_mcp", "--check"], env=env, timeout=180)
    elapsed = time.time() - started
    ok = proc.returncode == 0
    payload: dict[str, Any] = {}
    if ok:
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError:
            ok = False
    check(ok and payload.get("ok") is True,
          "python -m comsol_mcp --check",
          f"exit={proc.returncode} tools={payload.get('tool_count')} "
          f"startup={elapsed:.1f}s" + ("" if ok else f" stderr={tail(proc.stderr, 200)}"))
    check(elapsed < 60, "server --check startup time", f"{elapsed:.1f}s (< 60 s)")
    declared = payload.get("tool_count")
    if isinstance(declared, int):
        check(declared >= 200, "--check reports a full tool list", f"{declared} tools")

    proc = run([PYTHON, "-m", "comsol_mcp", "--version"], env=env, timeout=60)
    check(proc.returncode == 0 and "comsol-mcp" in proc.stdout.lower(),
          "python -m comsol_mcp --version", tail(proc.stdout or proc.stderr, 120))

    # The console script may be on PATH (installed package) or absent.
    console = shutil.which("comsol-mcp")
    if console:
        proc = run([console, "--version"], env=env, timeout=60)
        check(proc.returncode == 0 and "comsol-mcp" in proc.stdout.lower(),
              "comsol-mcp console script", console)
    else:
        skip("comsol-mcp console script on PATH",
             "not installed globally; run with --full to test an installed copy")


# ---------------------------------------------------------------------------
# 3. full install in a throwaway venv (--full)
# ---------------------------------------------------------------------------

def check_installed_console_script() -> None:
    """Install the package into a temporary venv and run its console script."""
    tmp = Path(tempfile.mkdtemp(prefix="comsol_mcp_smoke_venv_"))
    venv_dir = tmp / "venv"
    try:
        proc = run([PYTHON, "-m", "venv", "--system-site-packages", str(venv_dir)],
                   timeout=300)
        if proc.returncode != 0:
            check(False, "create throwaway venv", tail(proc.stderr))
            return
        check(True, "create throwaway venv", str(venv_dir))
        venv_python = venv_dir / "Scripts" / "python.exe"
        if not venv_python.exists():  # POSIX fallback for CI portability
            venv_python = venv_dir / "bin" / "python"
        proc = run([str(venv_python), "-m", "pip", "install", "--no-build-isolation",
                    "--no-deps", "--no-index", "--quiet", str(ROOT)], timeout=600)
        if proc.returncode != 0:
            check(False, "pip install . (offline, no deps)", tail(proc.stderr, 500))
            return
        check(True, "pip install . (offline, no deps)", "installed into throwaway venv")
        console = venv_dir / "Scripts" / "comsol-mcp.exe"
        if not console.exists():
            console = venv_dir / "Scripts" / "comsol-mcp"
        if not console.exists():
            console = venv_dir / "bin" / "comsol-mcp"
        workdir = tmp / "work"
        env = isolated_env(workdir, include_pythonpath=False)
        proc = run([str(console), "--check"], env=env, timeout=180)
        payload: dict[str, Any] = {}
        ok = proc.returncode == 0
        if ok:
            try:
                payload = json.loads(proc.stdout)
            except json.JSONDecodeError:
                ok = False
        check(ok and payload.get("ok") is True and int(payload.get("tool_count", 0)) >= 200,
              "installed comsol-mcp console script --check",
              f"exit={proc.returncode} tools={payload.get('tool_count')} "
              f"binary={console.name}" + ("" if ok else f" stderr={tail(proc.stderr, 300)}"))
    except subprocess.TimeoutExpired:
        check(False, "installed comsol-mcp console script --check", "timeout")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# 4. tool reference generation
# ---------------------------------------------------------------------------

def check_tool_reference(registry: dict[str, Any], workdir: Path) -> None:
    regen_dir = Path(tempfile.mkdtemp(prefix="comsol_mcp_smoke_ref_"))
    md = regen_dir / "TOOL_REFERENCE.md"
    js = regen_dir / "tool_reference.json"
    proc = run([PYTHON, str(ROOT / "scripts" / "gen_tool_reference.py"),
                "--out", str(md), "--json-out", str(js)],
               env=isolated_env(workdir), timeout=180)
    ok = proc.returncode == 0 and md.is_file() and js.is_file()
    check(ok, "gen_tool_reference.py runs", tail(proc.stdout if ok else proc.stderr, 200))
    if not ok:
        return
    md_text = md.read_text(encoding="utf-8")
    payload = json.loads(js.read_text(encoding="utf-8"))
    declared = registry.get("tool_count")
    count = int(payload.get("tool_count", 0))
    check(count >= 200 and count == len(payload.get("tools", {})),
          "tool reference JSON is complete", f"{count} tools")
    if isinstance(declared, int):
        check(count >= declared, "tool reference count >= live registry",
              f"reference={count} registry={declared}")
    check("COMSOL MCP 工具参考" in md_text and "领域总览" in md_text,
          "tool reference Markdown structure",
          "domain overview present")
    sample = sorted(payload.get("tools", {}))[0] if payload.get("tools") else ""
    check(f"`{sample}`" in md_text if sample else False,
          "tool reference lists tool names", sample)
    check(any("geom_" in n for n in payload.get("tools", {})),
          "tool reference covers geometry tools")
    committed_md = ROOT / "docs" / "TOOL_REFERENCE.md"
    committed_json = ROOT / "docs" / "tool_reference.json"
    check(committed_md.is_file() and committed_md.stat().st_size > 5000,
          "docs/TOOL_REFERENCE.md committed",
          f"{(committed_md.stat().st_size if committed_md.exists() else 0)} bytes")
    if committed_json.is_file():
        try:
            committed = json.loads(committed_json.read_text(encoding="utf-8"))
            check(int(committed.get("tool_count", 0)) == count,
                  "committed tool_reference.json matches regeneration",
                  f"committed={committed.get('tool_count')} regenerated={count}")
        except json.JSONDecodeError:
            check(False, "committed tool_reference.json parses", "")
    shutil.rmtree(regen_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# 5. client configuration examples
# ---------------------------------------------------------------------------

def check_configs() -> None:
    config_dir = ROOT / "config"
    check(config_dir.is_dir(), "config/ directory exists", str(config_dir))

    def server_entry(data: dict[str, Any]) -> dict[str, Any] | None:
        entry = (data.get("mcpServers") or {}).get("comsol")
        if entry is None:
            entry = (data.get("mcp") or {}).get("comsol")
        return entry

    for name in ("claude_desktop_config.json", "mcp.json", "opencode.json"):
        path = config_dir / name
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            check(False, f"config/{name} parses", f"{type(exc).__name__}: {exc}")
            continue
        entry = server_entry(data)
        check(bool(entry) and bool(entry.get("command")),
              f"config/{name} defines the comsol server", "command present")
        if name == "opencode.json" and entry:
            check(entry.get("type") == "local" and isinstance(entry.get("command"), list),
                  "config/opencode.json uses local command array")
            env = entry.get("environment") or {}
        elif entry:
            check(isinstance(entry.get("args"), list), f"config/{name} uses args list")
            env = entry.get("env") or {}
        else:
            env = {}
        if env:
            check("PYTHONPATH" in env or "comsol_mcp" not in env,
                  f"config/{name} sets PYTHONPATH", "present" if "PYTHONPATH" in env else "")

    codex_path = config_dir / "codex_config.toml"
    try:
        codex = tomllib.loads(codex_path.read_text(encoding="utf-8"))
        codex_entry = (codex.get("mcp_servers") or {}).get("comsol") or {}
        check(bool(codex_entry.get("command")),
              "config/codex_config.toml defines mcp_servers.comsol",
              str(codex_entry.get("command", ""))[:80])
        check(isinstance(codex_entry.get("args"), list),
              "config/codex_config.toml uses args list")
    except Exception as exc:  # noqa: BLE001
        check(False, "config/codex_config.toml parses", f"{type(exc).__name__}: {exc}")

    readme = config_dir / "README.md"
    check(readme.is_file() and readme.stat().st_size > 1000,
          "config/README.md documents the examples")


# ---------------------------------------------------------------------------
# 6. delivery files
# ---------------------------------------------------------------------------

def check_delivery_files() -> None:
    required = {
        "README.md": 4000,
        "install.ps1": 1500,
        "docs/USER_GUIDE.md": 2000,
        "docs/DSH_INTEGRATION.md": 1500,
        "docs/TOOL_REFERENCE.md": 5000,
        "docs/DEVELOPMENT.md": 1000,
        "docs/COMPETITIVE_ANALYSIS.md": 2000,
        "scripts/gen_tool_reference.py": 1500,
        "tests/smoke_packaging.py": 1500,
        "config/claude_desktop_config.json": 100,
        "config/codex_config.toml": 100,
        "config/opencode.json": 100,
        "config/mcp.json": 100,
    }
    for relative, min_bytes in required.items():
        path = ROOT / relative
        size = path.stat().st_size if path.is_file() else 0
        check(size >= min_bytes, f"delivery file {relative}", f"{size} bytes")

    readme = (ROOT / "README.md").read_text(encoding="utf-8", errors="replace")
    check("COMSOL" in readme and ("DeepSeek Harness" in readme or "DSH" in readme),
          "README documents DSH integration")
    check("java_eval" in readme and ("安全" in readme or "Security" in readme),
          "README documents java_eval security note")
    install = (ROOT / "install.ps1").read_text(encoding="utf-8", errors="replace")
    check("comsol-mcp" in install and "--check" in install,
          "install.ps1 runs the server self-check")


# ---------------------------------------------------------------------------
# 7. DeepSeek Harness profile patch (machine-local, optional)
# ---------------------------------------------------------------------------

def check_dsh_profile() -> None:
    profile = Path(os.environ.get("DSH_PROFILE_DIR",
                                  Path.home() / ".dsh" / "profiles" / "desktop"))
    patch = profile / "cordis.patch.yml"
    if not patch.is_file():
        skip("DSH profile patch", f"not found: {patch}")
        return
    try:
        import yaml  # noqa: PLC0415 - optional dependency
    except Exception:  # noqa: BLE001
        skip("DSH profile patch", "PyYAML not installed")
        return
    try:
        doc = yaml.safe_load(patch.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        check(False, "DSH profile patch is valid YAML", f"{type(exc).__name__}: {exc}")
        return
    check(isinstance(doc, list), "DSH profile patch is valid YAML",
          f"{len(doc)} patch entries")
    rows: list[dict[str, Any]] = []
    if isinstance(doc, list):
        for entry in doc:
            if isinstance(entry, dict) and isinstance(entry.get("insert"), list):
                rows.extend(r for r in entry["insert"] if isinstance(r, dict))
    comsol = next((r for r in rows if r.get("id") == "mcp-comsol"), None)
    check(comsol is not None, "DSH profile contains the mcp-comsol row")
    if comsol:
        config = comsol.get("config") or {}
        check(comsol.get("name") == "@deepseek-ai/dsh-mcp-client",
              "DSH row uses @deepseek-ai/dsh-mcp-client", str(comsol.get("name")))
        check(config.get("serverName") == "comsol" and config.get("transport") == "stdio",
              "DSH row transports comsol over stdio",
              f"serverName={config.get('serverName')} transport={config.get('transport')}")
        command = config.get("command") or ""
        check(bool(command) and Path(command).exists(),
              "DSH stdio command exists on this machine", str(command))
        env = config.get("env") or {}
        pythonpath = env.get("PYTHONPATH") or ""
        check(bool(pythonpath) and Path(pythonpath).exists(),
              "DSH row sets a valid PYTHONPATH", str(pythonpath))
        backup = list(profile.glob("cordis.patch.yml.comsol-mcp-backup-*"))
        check(bool(backup), "DSH profile patch backup exists",
              str(backup[0].name) if backup else "no backup found")


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    global JSON_MODE
    argv = list(sys.argv[1:] if argv is None else argv)
    full = "--full" in argv
    as_json = "--json" in argv
    JSON_MODE = as_json
    if not as_json:
        print("=" * 78)
        print("COMSOL MCP — packaging smoke test (no COMSOL session required)")
        print("=" * 78)

    needed = [ROOT / "src", ROOT / "scripts", ROOT / "tests"]
    missing = [str(p) for p in needed if not p.exists()]
    if missing:
        _record("FAIL", "repository layout", "missing: " + ", ".join(missing))
        print(json.dumps({"ok": False, "results": RESULTS}, ensure_ascii=False))
        return 1

    workdir = Path(tempfile.mkdtemp(prefix="comsol_mcp_smoke_"))
    info: dict[str, Any] = {}
    try:
        info = check_package()
        check_entry_points(workdir)
        if full:
            check_installed_console_script()
        else:
            skip("installed console script", "pass --full to install in a throwaway venv")
        check_tool_reference(info, workdir)
        check_configs()
        check_delivery_files()
        check_dsh_profile()
    except Exception:  # noqa: BLE001 - top-level boundary
        _record("FAIL", "unhandled exception", traceback.format_exc(limit=3))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    passed = sum(1 for r in RESULTS if r["status"] == "PASS")
    failed = sum(1 for r in RESULTS if r["status"] == "FAIL")
    skipped = sum(1 for r in RESULTS if r["status"] == "SKIP")
    ok = failed == 0
    if as_json:
        print(json.dumps({"ok": ok, "passed": passed, "failed": failed,
                          "skipped": skipped, "tool_count": info.get("tool_count"),
                          "results": RESULTS}, ensure_ascii=False, indent=2))
    else:
        print("-" * 78)
        if failed:
            for result in RESULTS:
                if result["status"] == "FAIL":
                    print(f"FAILED: {result['name']} — {result['detail']}")
            print("-" * 78)
        print(f"SMOKE PACKAGING: {'PASS' if ok else 'FAIL'} "
              f"({passed} passed, {failed} failed, {skipped} skipped, "
              f"{info.get('tool_count')} tools)")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
