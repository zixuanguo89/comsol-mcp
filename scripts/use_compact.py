"""Switch just the Codex COMSOL entry, keeping unrelated settings and a backup."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = Path(os.environ.get("CODEX_HOME", Path.home()/".codex")) / "config.toml"


def rewrite(text):
    before = tomllib.loads(text)
    env = before["mcp_servers"]["comsol"]["env"]
    if env.get("COMSOL_MCP_TOOL_PROFILE") not in ("minimal", "full", "compact"):
        raise ValueError("Unexpected profile. Preserve the custom configuration.")
    folders = [str(ROOT/"src"), *env.get("PYTHONPATH", "").split(os.pathsep)]
    paths = os.pathsep.join(dict.fromkeys(p for p in folders if p))
    if "'" in paths:
        raise ValueError("Unexpected quote in source path")
    values = {"PYTHONPATH": paths, "COMSOL_MCP_TOOL_PROFILE": "compact",
              "COMSOL_MCP_SNAPSHOT_BEFORE_MUTATE": env.get("COMSOL_MCP_SNAPSHOT_BEFORE_MUTATE", "1")}
    pattern = r"(?ms)(^\[mcp_servers\.comsol\.env\][^\n]*\n)(.*?)(?=^\[|\Z)"
    def update(match):
        body = match[2]
        newline = "\r\n" if "\r\n" in text else "\n"
        for k,v in values.items():
            line = f"{k} = '{v}'"
            key = rf"(?m)^{k}[ \t]*=[^\r\n]*"
            if re.search(key, body):
                body = re.sub(key, lambda _: line, body)
            else:
                body = line + newline + body
        return match[1] + body
    out = re.sub(pattern, update, text, count=1)
    env.update(values)
    if tomllib.loads(out) != before:
        raise ValueError("Config verification failed")
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT)
    parser.add_argument("--restore", action="store_true")
    args = parser.parse_args()
    path = args.config
    backup = path.with_suffix(".before-comsol-compact.toml")
    old = path.read_bytes()
    if args.restore:
        new = backup.read_bytes()
        if rewrite(new.decode()).encode() != old:
            raise ValueError("Config changed since installation. Preserve newer edits.")
    else:
        new = rewrite(old.decode()).encode()
        server = tomllib.loads(new.decode())["mcp_servers"]["comsol"]
        env = dict(os.environ, **server["env"])
        cmd = [server["command"], "-c",
               "from comsol_mcp.server import build_server; "
               "assert 'run_steps' in build_server()._tool_manager._tools"]
        subprocess.run(cmd, env=env, check=True, cwd=ROOT, timeout=90)
    if old == new:
        print("Already configured.")
        return
    if not args.restore and not backup.exists():
        with backup.open("xb") as file:
            file.write(old)
    if not args.restore and backup.read_bytes() != old:
        raise ValueError("A different backup exists. Keeping it unchanged.")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(new)
    staged = Path(tmp.name)
    try:
        if path.read_bytes() != old:
            raise ValueError("Config changed. Retry.")
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)
    print("Restored." if args.restore else "Compact enabled. Reload the COMSOL MCP connection.")


if __name__ == "__main__":
    main()
